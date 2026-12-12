from __future__ import annotations

import argparse
import json
import sys
import time

from .collector import RedditCollector, build_praw_client
from .config import ConfigurationError, Settings
from .database import Database
from .domain import CollectionSpec
from .jobs import JobManager


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="reddit-collector")
    subparsers = parser.add_subparsers(dest="command", required=True)

    serve = subparsers.add_parser("serve", help="启动 HTTP API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)

    init_db = subparsers.add_parser("init-db", help="初始化 SQLite 数据库")
    init_db.set_defaults(command="init-db")

    collect = subparsers.add_parser("collect", help="创建一个 Reddit 采集任务并等待完成")
    collect.add_argument("--url", action="append", default=[])
    collect.add_argument("--query")
    collect.add_argument("--subreddit", action="append", default=[])
    collect.add_argument("--post-limit", type=int, default=5)
    collect.add_argument("--max-posts", type=int, default=25)
    collect.add_argument("--comment-limit", type=int, default=500)
    collect.add_argument("--more-limit", type=int, default=10)
    collect.add_argument("--more-threshold", type=int, default=0)
    collect.add_argument(
        "--comment-sort",
        choices=("confidence", "top", "new", "controversial", "old", "q&a"),
        default="confidence",
    )
    collect.add_argument(
        "--search-sort",
        choices=("relevance", "hot", "top", "new", "comments"),
        default="relevance",
    )
    collect.add_argument(
        "--time-filter",
        choices=("all", "year", "month", "week", "day", "hour"),
        default="all",
    )
    return parser


def _manager(settings: Settings, database: Database) -> JobManager:
    def factory() -> RedditCollector:
        return RedditCollector(
            build_praw_client(
                settings.reddit_client_id,
                settings.reddit_client_secret,
                settings.reddit_user_agent,
            ),
            author_hash_salt=settings.author_hash_salt,
            store_author_names=settings.store_author_names,
        )

    return JobManager(database, factory, max_workers=settings.max_workers)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        # The API may start without credentials so health/docs stay available;
        # POST /jobs will return a clear configuration error until they are set.
        settings = Settings.from_env(require_reddit=args.command == "collect")
    except ConfigurationError as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
        return 2

    database = Database(settings.database_path)
    database.initialize()

    if args.command == "init-db":
        print(settings.database_path.resolve())
        return 0
    if args.command == "serve":
        import uvicorn

        uvicorn.run("reddit_collector.api:app", host=args.host, port=args.port)
        return 0

    spec = CollectionSpec(
        urls=tuple(args.url),
        query=args.query,
        subreddits=tuple(args.subreddit or ["all"]),
        post_limit_per_subreddit=args.post_limit,
        max_posts_total=args.max_posts,
        comment_limit_per_post=args.comment_limit,
        more_limit_per_post=args.more_limit,
        more_threshold=args.more_threshold,
        comment_sort=args.comment_sort,
        search_sort=args.search_sort,
        time_filter=args.time_filter,
    )
    try:
        manager = _manager(settings, database)
        job_id = manager.submit(spec)
    except (ValueError, RuntimeError) as exc:
        print(f"无法启动任务：{exc}", file=sys.stderr)
        return 2
    print(f"job_id={job_id}")
    while True:
        job = database.get_job(job_id)
        assert job is not None
        print(
            json.dumps(
                {
                    "status": job["status"],
                    "processed_threads": job["processed_threads"],
                    "discovered_threads": job["discovered_threads"],
                    "collected_comments": job["collected_comments"],
                },
                ensure_ascii=False,
            )
        )
        if job["status"] in {"SUCCEEDED", "PARTIAL", "FAILED"}:
            manager.shutdown()
            return 0 if job["status"] in {"SUCCEEDED", "PARTIAL"} else 1
        time.sleep(1)
