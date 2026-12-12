from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal


SortName = Literal["confidence", "top", "new", "controversial", "old", "q&a"]
SearchSort = Literal["relevance", "hot", "top", "new", "comments"]
TimeFilter = Literal["all", "year", "month", "week", "day", "hour"]


class CollectionStopped(RuntimeError):
    """The data source requires the task to stop before the next request."""


@dataclass(frozen=True, slots=True)
class CollectionSpec:
    urls: tuple[str, ...] = ()
    query: str | None = None
    research_keyword: str | None = None
    keywords: tuple[str, ...] = ()
    keyword_operator: Literal["AND", "OR"] = "AND"
    subreddits: tuple[str, ...] = ("all",)
    post_limit_per_subreddit: int = 5
    max_posts_total: int = 25
    comment_limit_per_post: int = 500
    more_limit_per_post: int = 10
    more_threshold: int = 0
    comment_sort: SortName = "confidence"
    search_sort: SearchSort = "relevance"
    time_filter: TimeFilter = "all"

    def validate(self) -> None:
        if not self.urls and not (self.query and self.query.strip()):
            raise ValueError("至少提供一个 Reddit 帖子 URL 或搜索词。")
        if self.query and not self.subreddits:
            raise ValueError("搜索任务至少需要一个 Subreddit。")
        if len(self.keywords) > 3:
            raise ValueError("单任务最多允许 3 个研究关键词。")
        if not 1 <= self.post_limit_per_subreddit <= 100:
            raise ValueError("post_limit_per_subreddit 必须在 1..100 之间。")
        if not 1 <= self.max_posts_total <= 500:
            raise ValueError("max_posts_total 必须在 1..500 之间。")
        if len(self.urls) > self.max_posts_total:
            raise ValueError("URL 数量不能超过 max_posts_total。")
        if len(self.subreddits) > 20:
            raise ValueError("单任务最多允许 20 个 Subreddit。")
        if not 1 <= self.comment_limit_per_post <= 10_000:
            raise ValueError("comment_limit_per_post 必须在 1..10000 之间。")
        if not 0 <= self.more_limit_per_post <= 100:
            raise ValueError("more_limit_per_post 必须在 0..100 之间。")
        if not 0 <= self.more_threshold <= 10_000:
            raise ValueError("more_threshold 不能为负数。")
        if self.comment_sort not in {"confidence", "top", "new", "controversial", "old", "q&a"}:
            raise ValueError("comment_sort 值不受支持。")
        if self.search_sort not in {"relevance", "hot", "top", "new", "comments"}:
            raise ValueError("search_sort 值不受支持。")
        if self.time_filter not in {"all", "year", "month", "week", "day", "hour"}:
            raise ValueError("time_filter 值不受支持。")

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["urls"] = list(self.urls)
        result["subreddits"] = list(self.subreddits)
        return result


@dataclass(slots=True)
class CollectedThread:
    id: str
    subreddit: str | None
    title: str
    body: str
    author_key: str | None
    author_name: str | None
    url: str
    score: int | None
    created_utc: float | None
    reported_comment_count: int | None
    collected_at: str


@dataclass(slots=True)
class CollectedComment:
    id: str
    thread_id: str
    parent_id: str | None
    author_key: str | None
    author_name: str | None
    body: str
    score: int | None
    created_utc: float | None
    permalink: str | None
    depth: int
    is_deleted: bool
    collected_at: str


@dataclass(slots=True)
class ThreadResult:
    thread: CollectedThread
    comments: list[CollectedComment]
    unresolved_more_count: int
    truncated: bool
    warnings: list[str] = field(default_factory=list)
    raw_snapshot: dict[str, Any] = field(default_factory=dict)
