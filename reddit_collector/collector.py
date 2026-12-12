from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, datetime
from typing import Any, Iterable

from .domain import CollectedComment, CollectedThread, CollectionSpec, ThreadResult


def _bare_id(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text.split("_", 1)[1] if "_" in text else text


def _author_name(item: Any) -> str | None:
    author = getattr(item, "author", None)
    if author is None:
        return None
    name = getattr(author, "name", None)
    return str(name or author) if (name or str(author)) else None


def anonymize_author(name: str | None, salt: str) -> str | None:
    if not name or name.casefold() in {"[deleted]", "[removed]"}:
        return None
    return hmac.new(
        salt.encode(), f"reddit:{name.casefold()}".encode(), hashlib.sha256
    ).hexdigest()[:32]


class RedditCollector:
    """Collect Reddit submissions and comments through an injected PRAW client."""

    def __init__(
        self,
        reddit: Any,
        *,
        author_hash_salt: str,
        store_author_names: bool = False,
    ) -> None:
        self.reddit = reddit
        self.author_hash_salt = author_hash_salt
        self.store_author_names = store_author_names

    def author_identity(self, item: Any) -> tuple[str | None, str | None]:
        name = _author_name(item)
        if not name:
            return None, None
        digest = anonymize_author(name, self.author_hash_salt)
        return digest, name if self.store_author_names else None

    def discover(self, spec: CollectionSpec) -> list[Any]:
        spec.validate()
        submissions: dict[str, Any] = {}
        for url in spec.urls:
            submission = self.reddit.submission(url=url)
            submissions[str(submission.id)] = submission
        if spec.query:
            for subreddit_name in spec.subreddits:
                if len(submissions) >= spec.max_posts_total:
                    break
                normalized_name = subreddit_name.strip().removeprefix("r/") or "all"
                listing = self.reddit.subreddit(normalized_name).search(
                    spec.query,
                    sort=spec.search_sort,
                    time_filter=spec.time_filter,
                    limit=spec.post_limit_per_subreddit,
                )
                for submission in listing:
                    submissions.setdefault(str(submission.id), submission)
                    if len(submissions) >= spec.max_posts_total:
                        break
        return list(submissions.values())

    def collect_submission(self, discovered_submission: Any, spec: CollectionSpec) -> ThreadResult:
        # PRAW 8 requires sort/limit to be assigned before a Submission is fetched.
        # Search results are already hydrated, so create a fresh lazy object by ID.
        submission = self.reddit.submission(id=str(discovered_submission.id))
        submission.comment_sort = spec.comment_sort
        submission.comment_limit = spec.comment_limit_per_post
        forest = submission.comments
        initial_count = len({str(item.id) for item in forest.list() if hasattr(item, "body")})
        expansion_limit = spec.more_limit_per_post if initial_count < spec.comment_limit_per_post else 0
        unresolved = forest.replace_more(
            limit=expansion_limit,
            threshold=spec.more_threshold,
        )
        comments = list({
            str(item.id): item for item in forest.list() if hasattr(item, "body")
        }.values())
        selected = comments[: spec.comment_limit_per_post]
        reported_comment_count = getattr(submission, "num_comments", None)
        truncated = len(comments) > spec.comment_limit_per_post or bool(
            reported_comment_count is not None
            and len(selected) >= spec.comment_limit_per_post
            and reported_comment_count > len(selected)
        )
        depth_by_id = self._depths(selected, str(submission.id))
        collected_at = datetime.now(UTC).isoformat()

        thread_author_key, thread_author_name = self.author_identity(submission)
        thread = CollectedThread(
            id=str(submission.id),
            subreddit=str(getattr(submission, "subreddit", "")) or None,
            title=str(getattr(submission, "title", "") or ""),
            body=str(getattr(submission, "selftext", "") or ""),
            author_key=thread_author_key,
            author_name=thread_author_name,
            url=self._submission_url(submission),
            score=getattr(submission, "score", None),
            created_utc=getattr(submission, "created_utc", None),
            reported_comment_count=reported_comment_count,
            collected_at=collected_at,
        )

        normalized: list[CollectedComment] = []
        raw_comments: list[dict[str, Any]] = []
        for comment in selected:
            body = str(getattr(comment, "body", "") or "")
            author_key, author_name = self.author_identity(comment)
            parent_id = _bare_id(getattr(comment, "parent_id", None))
            comment_id = str(comment.id)
            normalized.append(
                CollectedComment(
                    id=comment_id,
                    thread_id=thread.id,
                    parent_id=parent_id,
                    author_key=author_key,
                    author_name=author_name,
                    body=body,
                    score=getattr(comment, "score", None),
                    created_utc=getattr(comment, "created_utc", None),
                    permalink=self._permalink(comment),
                    depth=depth_by_id.get(comment_id, 0),
                    is_deleted=body in {"", "[deleted]", "[removed]"},
                    collected_at=collected_at,
                )
            )
            raw_comments.append(
                {
                    "id": comment_id,
                    "parent_id": getattr(comment, "parent_id", None),
                    "author_key": author_key,
                    "author": author_name,
                    "body": body,
                    "score": getattr(comment, "score", None),
                    "created_utc": getattr(comment, "created_utc", None),
                    "permalink": getattr(comment, "permalink", None),
                    "depth": depth_by_id.get(comment_id, 0),
                    "is_deleted": body in {"", "[deleted]", "[removed]"},
                }
            )

        warnings: list[str] = []
        if unresolved:
            warnings.append(
                f"还有 {len(unresolved)} 个 MoreComments 节点未展开，本次结果不完整。"
            )
        if truncated:
            warnings.append(
                f"已达每帖 {spec.comment_limit_per_post} 条评论上限，后续评论未保存。"
            )

        return ThreadResult(
            thread=thread,
            comments=normalized,
            unresolved_more_count=len(unresolved),
            truncated=truncated,
            warnings=warnings,
            raw_snapshot={
                "source": "reddit_oauth_praw",
                "submission": {
                    "id": thread.id,
                    "subreddit": thread.subreddit,
                    "title": thread.title,
                    "selftext": thread.body,
                    "author_key": thread_author_key,
                    "author": thread_author_name,
                    "url": thread.url,
                    "score": thread.score,
                    "created_utc": thread.created_utc,
                    "num_comments": thread.reported_comment_count,
                    "upvote_ratio": getattr(submission, "upvote_ratio", None),
                },
                "comments": raw_comments,
                "collection": {
                    "comment_sort": spec.comment_sort,
                    "more_limit_per_post": spec.more_limit_per_post,
                    "more_expansion_limit_used": expansion_limit,
                    "more_threshold": spec.more_threshold,
                    "comment_limit_per_post": spec.comment_limit_per_post,
                },
            },
        )

    @staticmethod
    def _permalink(comment: Any) -> str | None:
        value = getattr(comment, "permalink", None)
        if not value:
            return None
        text = str(value)
        return text if text.startswith("http") else f"https://www.reddit.com{text}"

    @staticmethod
    def _submission_url(submission: Any) -> str:
        permalink = getattr(submission, "permalink", None)
        if permalink:
            text = str(permalink)
            return text if text.startswith("http") else f"https://www.reddit.com{text}"
        return str(getattr(submission, "url", "") or "")

    @staticmethod
    def _depths(comments: Iterable[Any], thread_id: str) -> dict[str, int]:
        items = {str(comment.id): comment for comment in comments}
        cache: dict[str, int] = {}

        def depth(comment_id: str, trail: frozenset[str] = frozenset()) -> int:
            if comment_id in cache:
                return cache[comment_id]
            if comment_id in trail:
                return 0
            parent_id = _bare_id(getattr(items[comment_id], "parent_id", None))
            if parent_id is None or parent_id == thread_id or parent_id not in items:
                value = 0
            else:
                value = 1 + depth(parent_id, trail | {comment_id})
            cache[comment_id] = value
            return value

        for item_id in items:
            depth(item_id)
        return cache


def build_praw_client(client_id: str, client_secret: str, user_agent: str) -> Any:
    try:
        import praw
    except ImportError as exc:
        raise RuntimeError("未安装 PRAW，请先执行 python -m pip install -e .") from exc
    return praw.Reddit(
        client_id=client_id,
        client_secret=client_secret,
        user_agent=user_agent,
        check_for_async=False,
    )
