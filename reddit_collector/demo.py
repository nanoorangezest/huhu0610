from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from .domain import CollectedComment, CollectedThread, CollectionSpec, ThreadResult


@dataclass(frozen=True)
class DemoThread:
    id: str
    title: str
    body: str
    comments: tuple[tuple[int | None, str], ...]


THREADS = (
    DemoThread(
        "demo-rav4",
        "Toyota RAV4 ownership cost after two winters",
        "I am comparing the Toyota RAV4 hybrid with other family vehicles for winter trips.",
        (
            (None, "My Toyota RAV4 has been reliable. The fuel savings are excellent on my commute."),
            (0, "I agree about fuel savings. The Toyota RAV4 is practical for our family."),
            (None, "My RAV4 had brake failure while driving downhill. I pulled over and called for a tow."),
            (2, "What did the repair shop find after they inspected it?"),
            (None, "La Toyota RAV4 est agréable mais les coûts de réparation restent élevés."),
        ),
    ),
    DemoThread(
        "demo-model-y",
        "Tesla Model Y winter range and charging",
        "How do you value the Tesla Model Y on long drives when the weather gets cold?",
        (
            (None, "The Model Y is comfortable and I love the charging network on long trips."),
            (0, "My Tesla Model Y winter range was disappointing on highway trips."),
            (None, "The Model Y was great in town. My RAV4 was more reliable on winter road trips."),
            (None, "我的特斯拉Model Y冬天续航一般，不过充电方便，空间也很实用。"),
        ),
    ),
    DemoThread(
        "demo-roof-rack",
        "Is a roof rack worth it for a RAV4?",
        "I need an affordable roof rack that can carry two bikes on the weekend.",
        (
            (None, "The roof rack is practical and easy to install. It was worth the price for two bikes."),
            (0, "I hated the wind noise from my roof rack at highway speed."),
            (None, "The roof rack was expensive, but I love how secure it feels with two bikes."),
        ),
    ),
)


class DemoCollector:
    """Run the same processing pipeline on fictional, local examples."""

    def discover(self, spec: CollectionSpec) -> list[DemoThread]:
        return list(THREADS)

    def collect_submission(self, sample: DemoThread, spec: CollectionSpec) -> ThreadResult:
        collected_at = datetime.now(timezone.utc).isoformat()
        created = 1_767_225_600 + THREADS.index(sample) * 86_400
        comments: list[CollectedComment] = []
        for index, (parent, body) in enumerate(sample.comments):
            comments.append(CollectedComment(
                id=f"{sample.id}-{index}", thread_id=sample.id,
                parent_id=sample.id if parent is None else comments[parent].id,
                author_key=f"demo-reader-{index + 1}", author_name=None,
                body=body, score=12 - index, created_utc=created + (index + 1) * 120,
                permalink=None, depth=0 if parent is None else comments[parent].depth + 1,
                is_deleted=False, collected_at=collected_at,
            ))
        thread = CollectedThread(
            id=sample.id, subreddit="RoadSignalDemo", title=sample.title, body=sample.body,
            author_key="demo-researcher", author_name=None, url="",
            score=24, created_utc=created, reported_comment_count=len(comments),
            collected_at=collected_at,
        )
        return ThreadResult(
            thread=thread, comments=comments, unresolved_more_count=0, truncated=False,
            raw_snapshot={
                "source": "synthetic_demo",
                "submission": asdict(thread),
                "comments": [asdict(comment) for comment in comments],
            },
        )
