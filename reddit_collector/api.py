from __future__ import annotations

import csv
import io
from collections import defaultdict
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from .collector import RedditCollector, build_praw_client
from .config import Settings
from .database import ANALYSIS_VERSION, Database
from .domain import CollectionSpec
from .jobs import JobManager
from .safari_collector import AUTOMOTIVE_COMMUNITIES, START_URL, SafariRedditCollector, safari_available


class JobRequest(BaseModel):
    source: Literal["reddit_oauth_praw", "reddit_safari"] = "reddit_oauth_praw"
    urls: list[str] = Field(default_factory=list)
    query: str | None = Field(default=None, max_length=512)
    research_keyword: str | None = Field(default=None, max_length=300)
    keywords: list[str] = Field(default_factory=list, max_length=3)
    keyword_operator: Literal["AND", "OR"] = "AND"
    subreddits: list[str] = Field(default_factory=lambda: ["all"])
    post_limit_per_subreddit: int = Field(default=25, ge=1, le=25)
    max_posts_total: int = Field(default=25, ge=1, le=25)
    comment_limit_per_post: int = Field(default=200, ge=1, le=200)
    more_limit_per_post: int = Field(default=10, ge=0, le=100)
    more_threshold: int = Field(default=0, ge=0, le=10_000)
    comment_sort: Literal["confidence", "top", "new", "controversial", "old", "q&a"] = (
        "confidence"
    )
    search_sort: Literal["relevance"] = "relevance"
    time_filter: Literal["all", "year", "month", "week", "day", "hour"] = "all"

    @model_validator(mode="after")
    def require_source(self) -> "JobRequest":
        self.keywords = list(
            dict.fromkeys(keyword.strip() for keyword in self.keywords if keyword.strip())
        )
        if any(len(keyword) > 100 for keyword in self.keywords):
            raise ValueError("每个研究关键词最多 100 个字符。")
        if not self.research_keyword and self.keywords:
            self.research_keyword = " / ".join(self.keywords)
        if not self.query and self.keywords:
            self.query = f" {self.keyword_operator} ".join(self.keywords)
        if not self.urls and not (self.query and self.query.strip()):
            raise ValueError("至少提供一个 URL 或 query。")
        return self

    def to_domain(self) -> CollectionSpec:
        return CollectionSpec(
            urls=tuple(self.urls),
            query=self.query,
            research_keyword=self.research_keyword,
            keywords=tuple(self.keywords),
            keyword_operator=self.keyword_operator,
            subreddits=tuple(self.subreddits),
            post_limit_per_subreddit=self.post_limit_per_subreddit,
            max_posts_total=self.max_posts_total,
            comment_limit_per_post=self.comment_limit_per_post,
            more_limit_per_post=self.more_limit_per_post,
            more_threshold=self.more_threshold,
            comment_sort=self.comment_sort,
            search_sort=self.search_sort,
            time_filter=self.time_filter,
        )


settings = Settings.from_env(require_reddit=False)
database = Database(settings.database_path)


def collector_factory() -> RedditCollector:
    runtime = Settings.from_env()
    reddit = build_praw_client(
        runtime.reddit_client_id, runtime.reddit_client_secret, runtime.reddit_user_agent
    )
    return RedditCollector(
        reddit,
        author_hash_salt=runtime.author_hash_salt,
    )


manager = JobManager(database, collector_factory, max_workers=settings.max_workers)


@asynccontextmanager
async def lifespan(_: FastAPI):
    database.initialize()
    database.recover_interrupted_jobs()
    yield
    manager.shutdown()


app = FastAPI(
    title="RoadSignal Reddit Vehicle Insights",
    version="0.2.0",
    description="收集 Reddit 帖子和评论，并生成车型、情感、严重度与主题洞察。",
    lifespan=lifespan,
)

STATIC_DIR = Path(__file__).with_name("static")
app.mount("/assets", StaticFiles(directory=STATIC_DIR), name="assets")


@app.get("/", include_in_schema=False)
def frontend() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/runtime")
def runtime_status() -> dict[str, object]:
    runtime = Settings.from_env(require_reddit=False)
    return {
        "reddit_configured": runtime.reddit_configured,
        "store_author_names": False,
        "max_workers": runtime.max_workers,
        "collection_source": "reddit_oauth_praw",
        "collection_available": runtime.reddit_configured,
        "safari_available": safari_available(),
        "safari_start_url": START_URL,
    }


@app.post("/jobs", status_code=202)
def create_job(request: JobRequest, connection: Request) -> dict[str, str]:
    runtime = Settings.from_env(require_reddit=False)
    try:
        if request.source == "reddit_safari":
            host = connection.headers.get("host")
            origin = connection.headers.get("origin")
            if (
                not connection.client or connection.client.host not in {"127.0.0.1", "::1"}
                or connection.url.hostname not in {"localhost", "127.0.0.1", "::1"}
                or (origin is not None and origin != f"{connection.url.scheme}://{host}")
            ):
                raise HTTPException(status_code=403, detail="Safari 采集需要从这台 Mac 的本地 RoadSignal 页面发起。")
            if not safari_available():
                raise HTTPException(status_code=503, detail="Safari 采集需要在 Mac 上运行 RoadSignal。")
            spec = request.to_domain()
            if spec.subreddits == ("all",):
                spec = replace(spec, subreddits=AUTOMOTIVE_COMMUNITIES)
            job_id = manager.submit(
                spec,
                collector_factory=lambda: SafariRedditCollector(author_hash_salt=runtime.author_hash_salt),
                source="reddit_safari",
            )
        else:
            if not runtime.reddit_configured:
                raise HTTPException(status_code=503, detail="Reddit OAuth 凭据尚未配置。")
            job_id = manager.submit(request.to_domain())
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"job_id": job_id, "status": "PENDING"}


@app.post("/jobs/demo", status_code=202)
def create_demo_job() -> dict[str, str]:
    from .demo import DemoCollector

    job_id = manager.submit(
        CollectionSpec(
            query="RAV4 OR Model Y OR roof rack",
            keywords=("RAV4", "Model Y", "roof rack"),
            keyword_operator="OR",
            max_posts_total=25,
            comment_limit_per_post=200,
        ),
        collector_factory=DemoCollector,
        source="synthetic_demo",
    )
    return {"job_id": job_id, "status": "PENDING"}


@app.get("/jobs")
def list_jobs(limit: int = Query(default=50, ge=1, le=200)):
    return {"items": database.list_jobs(limit)}


@app.get("/jobs/{job_id}")
def get_job(job_id: str):
    job = database.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在。")
    return job


@app.get("/jobs/{job_id}/analysis")
def get_job_analysis(job_id: str):
    job = database.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在。")
    analysis = database.get_analysis(job_id)
    if analysis:
        return analysis
    return {
        "job_id": job_id,
        "status": (
            "PENDING"
            if job["status"] in {"PENDING", "RUNNING", "ANALYZING"}
            else "NOT_AVAILABLE"
        ),
        "result": None,
        "error": None,
        "analysis_version": ANALYSIS_VERSION,
    }


@app.get("/threads")
def list_threads(
    job_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    return {
        "items": database.list_threads(limit, offset, job_id=job_id),
        "total": database.count_threads(job_id=job_id),
    }


@app.get("/jobs/{job_id}/threads/{thread_id}")
def get_collected_thread(job_id: str, thread_id: str):
    dataset = database.get_analysis_dataset(job_id, thread_id=thread_id)
    if not dataset["threads"]:
        raise HTTPException(status_code=404, detail="该任务中没有此帖子的快照。")
    comments = sorted(
        dataset["comments"], key=lambda row: (row.get("created_utc") or 0, row["id"])
    )
    grouped = defaultdict(list)
    for comment in comments:
        if comment.get("author_key"):
            grouped[comment["author_key"]].append(comment)
    authors = []
    for key, rows in grouped.items():
        scores = [row["score"] for row in rows if row.get("score") is not None]
        authors.append({
            "author_key": key,
            "comment_count": len(rows),
            "thread_count": 1,
            "average_score": round(sum(scores) / len(scores), 2) if scores else None,
        })
    authors.sort(key=lambda row: (-row["comment_count"], row["author_key"]))
    return {"thread": dataset["threads"][0], "comments": comments, "authors": authors}


@app.get("/comments")
def list_comments(
    thread_id: str | None = None,
    author_key: str | None = None,
    limit: int = Query(default=100, ge=1, le=10_000),
    offset: int = Query(default=0, ge=0),
):
    return {
        "items": database.list_comments(
            thread_id=thread_id,
            author_key=author_key,
            limit=limit,
            offset=offset,
        ),
        "total": database.count_comments(
            thread_id=thread_id,
            author_key=author_key,
        ),
    }


@app.get("/authors")
def list_authors(
    thread_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    return {
        "items": database.list_authors(
            thread_id=thread_id,
            limit=limit,
            offset=offset,
        ),
        "total": database.count_authors(thread_id=thread_id),
    }


def _spreadsheet_safe(value: object) -> object:
    if not isinstance(value, str):
        return value
    if value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return f"'{value}"
    return value


@app.get("/export/comments.csv")
def export_comments_csv(thread_id: str):
    thread = database.get_thread(thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="帖子不存在。")
    comments = database.list_comments(thread_id=thread_id, limit=10_000)
    columns = [
        "id",
        "thread_id",
        "parent_id",
        "depth",
        "author_key",
        "author_name",
        "body",
        "score",
        "created_utc",
        "permalink",
        "is_deleted",
        "collected_at",
    ]
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for comment in comments:
        writer.writerow(
            {column: _spreadsheet_safe(comment.get(column)) for column in columns}
        )
    payload = "\ufeff" + output.getvalue()
    headers = {
        "Content-Disposition": f'attachment; filename="reddit-{thread_id}-comments.csv"'
    }
    return StreamingResponse(
        iter([payload]),
        media_type="text/csv; charset=utf-8",
        headers=headers,
    )


@app.get("/export/thread/{thread_id}.json")
def export_thread_json(thread_id: str, job_id: str | None = None):
    if job_id:
        return get_collected_thread(job_id, thread_id)
    thread = database.get_thread(thread_id, job_id=job_id)
    if not thread:
        raise HTTPException(status_code=404, detail="帖子不存在。")
    comments = database.list_comments(thread_id=thread_id, limit=10_000)
    authors = database.list_authors(thread_id=thread_id, limit=500)
    return {
        "thread": thread,
        "comments": comments,
        "authors": authors,
        "raw_snapshot": database.get_raw_snapshot(thread_id, job_id=job_id),
        "export_note": "规范化 comments 表保存该评论的最新采集版本。",
    }


@app.get("/export/jobs/{job_id}.json")
def export_job_json(job_id: str):
    job = database.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在。")
    return {
        "job": job,
        "analysis": database.get_analysis(job_id),
        "data": database.get_analysis_dataset(job_id),
        "export_note": (
            "data 来自该任务保存的原始快照；分析指标必须结合完整性警告解释。"
        ),
    }


@app.get("/export/jobs/{job_id}/products.csv")
def export_products_csv(job_id: str):
    job = database.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在。")
    analysis = database.get_analysis(job_id)
    result = (analysis or {}).get("result") or {}
    products = [row for key in ("products", "brands", "targets") for row in result.get(key, [])]
    columns = [
        "product",
        "entity_type",
        "brand",
        "mention_count",
        "comment_mention_count",
        "post_mention_count",
        "thread_count",
        "average_sentiment",
        "negative_ratio",
        "sentiment_comment_count",
        "high_severity_count",
        "representative_quote",
        "representative_permalink",
        "coverage",
    ]
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=columns)
    writer.writeheader()
    for product in products:
        quote = (product.get("representative_quotes") or [{}])[0]
        coverage = product.get("coverage") or {}
        writer.writerow(
            {
                "product": _spreadsheet_safe(product.get("product")),
                "entity_type": product.get("entity_type", "model"),
                "brand": _spreadsheet_safe(product.get("brand")),
                "mention_count": product.get("mention_count"),
                "comment_mention_count": product.get("comment_mention_count"),
                "post_mention_count": product.get("post_mention_count"),
                "thread_count": product.get("thread_count"),
                "average_sentiment": product.get("average_sentiment"),
                "negative_ratio": product.get("negative_ratio"),
                "sentiment_comment_count": product.get("sentiment_comment_count"),
                "high_severity_count": product.get("high_severity_count"),
                "representative_quote": _spreadsheet_safe(quote.get("text", "")),
                "representative_permalink": quote.get("permalink", ""),
                "coverage": (
                    f"{coverage.get('comment_count', 0)} comments / "
                    f"{coverage.get('thread_count', 0)} threads"
                ),
            }
        )
    payload = "\ufeff" + output.getvalue()
    headers = {
        "Content-Disposition": f'attachment; filename="reddit-{job_id[:8]}-products.csv"'
    }
    return StreamingResponse(
        iter([payload]),
        media_type="text/csv; charset=utf-8",
        headers=headers,
    )
