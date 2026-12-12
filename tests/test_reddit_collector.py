from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from reddit_collector.collector import RedditCollector
from reddit_collector.database import Database
from reddit_collector.domain import CollectionSpec


class FakeAuthor:
    def __init__(self, name: str) -> None:
        self.name = name

    def __str__(self) -> str:
        return self.name


class FakeComment:
    def __init__(
        self,
        comment_id: str,
        parent_id: str,
        body: str,
        author: str | None,
    ) -> None:
        self.id = comment_id
        self.parent_id = parent_id
        self.body = body
        self.author = FakeAuthor(author) if author else None
        self.score = 3
        self.created_utc = 1_700_000_000.0
        self.permalink = f"/r/cars/comments/post/{comment_id}/"


class FakeForest:
    def __init__(self, comments, unresolved=()) -> None:
        self.comments = comments
        self.unresolved = list(unresolved)
        self.replace_args = None

    def replace_more(self, *, limit: int, threshold: int):
        self.replace_args = (limit, threshold)
        return self.unresolved

    def list(self):
        return self.comments


class FakeSubmission:
    def __init__(self, post_id: str = "post") -> None:
        self.id = post_id
        self.subreddit = "cars"
        self.title = "Test vehicle"
        self.selftext = "Body"
        self.author = FakeAuthor("OriginalPoster")
        self.url = f"https://reddit.com/r/cars/comments/{post_id}/test"
        self.permalink = f"/r/cars/comments/{post_id}/test/"
        self.score = 10
        self.created_utc = 1_700_000_000.0
        self.num_comments = 4
        self.comments = FakeForest(
            [
                FakeComment("c1", "t3_post", "root", "same-user"),
                FakeComment("c2", "t1_c1", "reply", "other-user"),
                FakeComment("c3", "t1_c2", "deep reply", "same-user"),
                FakeComment("c4", "t3_post", "[deleted]", None),
            ],
            unresolved=[object(), object()],
        )
        self.comment_sort = None


class FakeSubreddit:
    def __init__(self, submissions) -> None:
        self.submissions = submissions
        self.call = None

    def search(self, query, **kwargs):
        self.call = (query, kwargs)
        return self.submissions


class FakeReddit:
    def __init__(self, submissions) -> None:
        self.submissions = submissions
        self.by_id = {submission.id: submission for submission in submissions}
        self.fake_subreddit = FakeSubreddit(submissions)

    def submission(self, *, url=None, id=None):
        if id is not None:
            return self.by_id[id]
        return self.submissions[0]

    def subreddit(self, name):
        return self.fake_subreddit


class RedditCollectorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.submission = FakeSubmission()
        self.collector = RedditCollector(
            FakeReddit([self.submission]), author_hash_salt="test-salt"
        )
        self.spec = CollectionSpec(
            urls=(self.submission.url,),
            comment_limit_per_post=10,
            more_limit_per_post=10,
        )

    def test_preserves_depth_and_anonymized_author_identity(self) -> None:
        result = self.collector.collect_submission(self.submission, self.spec)
        self.assertEqual([comment.depth for comment in result.comments], [0, 1, 2, 0])
        self.assertEqual(result.comments[0].author_key, result.comments[2].author_key)
        self.assertIsNone(result.comments[0].author_name)
        self.assertIsNone(result.raw_snapshot["comments"][0]["author"])
        self.assertIsNotNone(result.raw_snapshot["comments"][0]["author_key"])
        self.assertTrue(result.comments[3].is_deleted)

    def test_applies_more_budget_and_reports_partial_result(self) -> None:
        result = self.collector.collect_submission(self.submission, self.spec)
        self.assertEqual(self.submission.comments.replace_args, (10, 0))
        self.assertEqual(self.submission.comment_limit, 10)
        self.assertEqual(result.unresolved_more_count, 2)
        self.assertTrue(result.warnings)

    def test_comment_limit_marks_truncated(self) -> None:
        spec = CollectionSpec(urls=(self.submission.url,), comment_limit_per_post=2)
        result = self.collector.collect_submission(self.submission, spec)
        self.assertEqual(len(result.comments), 2)
        self.assertTrue(result.truncated)
        self.assertEqual(self.submission.comments.replace_args, (0, 0))

    def test_search_deduplicates_posts(self) -> None:
        spec = CollectionSpec(query="family SUV", subreddits=("cars", "whatcarshouldIbuy"))
        submissions = self.collector.discover(spec)
        self.assertEqual(len(submissions), 1)

    def test_search_honors_global_post_limit(self) -> None:
        submissions = [FakeSubmission(f"post-{index}") for index in range(5)]
        collector = RedditCollector(FakeReddit(submissions), author_hash_salt="test-salt")
        spec = CollectionSpec(query="SUV", subreddits=("cars",), max_posts_total=2)
        self.assertEqual(len(collector.discover(spec)), 2)

    def test_database_upserts_comments(self) -> None:
        result = self.collector.collect_submission(self.submission, self.spec)
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "collector.db")
            database.initialize()
            database.create_job("job", self.spec.to_dict())
            database.save_thread_result("job", result)
            database.save_thread_result("job", result)
            comments = database.list_comments(thread_id="post")
            self.assertEqual(len(comments), 4)
            by_id = {comment["id"]: comment for comment in comments}
            self.assertEqual(by_id["c3"]["depth"], 2)
            self.assertIsNone(by_id["c1"]["author_name"])

    def test_database_exposes_job_coverage_authors_and_analysis_dataset(self) -> None:
        result = self.collector.collect_submission(self.submission, self.spec)
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "collector.db")
            database.initialize()
            database.create_job("job", self.spec.to_dict())
            database.save_thread_result("job", result)

            threads = database.list_threads(job_id="job")
            self.assertEqual(len(threads), 1)
            self.assertEqual(threads[0]["unresolved_more_count"], 2)
            self.assertTrue(threads[0]["warnings"])
            self.assertEqual(database.count_threads(job_id="job"), 1)

            authors = database.list_authors(thread_id="post")
            by_key = {author["author_key"]: author for author in authors}
            same_key = result.comments[0].author_key
            self.assertEqual(by_key[same_key]["comment_count"], 2)
            self.assertEqual(database.count_authors(thread_id="post"), 2)

            dataset = database.get_analysis_dataset("job")
            self.assertEqual(len(dataset["threads"]), 1)
            self.assertEqual(len(dataset["comments"]), 4)
            self.assertEqual(dataset["collection_results"][0]["thread_id"], "post")

            database.start_analysis("job")
            database.save_analysis("job", {"products": [], "coverage": {}})
            analysis = database.get_analysis("job")
            self.assertEqual(analysis["status"], "SUCCEEDED")
            self.assertEqual(analysis["result"]["products"], [])

    def test_requires_url_or_query(self) -> None:
        with self.assertRaises(ValueError):
            CollectionSpec().validate()

    def test_job_snapshots_are_isolated_across_recollections(self) -> None:
        original = self.collector.collect_submission(self.submission, self.spec)
        # Older snapshots lack the normalized depth field.
        original.raw_snapshot["comments"][2].pop("depth")
        self.submission.title = "Updated headline"
        self.submission.comments.comments[0].body = "Updated root"
        newer = self.collector.collect_submission(
            self.submission,
            CollectionSpec(urls=self.spec.urls, comment_limit_per_post=1),
        )
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "collector.db")
            database.initialize()
            database.save_thread_result("first", original)
            database.save_thread_result("second", newer)

            first = database.get_analysis_dataset("first", thread_id="post")
            second = database.get_analysis_dataset("second", thread_id="post")
            self.assertEqual(database.list_threads(job_id="first")[0]["title"], "Test vehicle")
            self.assertEqual(second["threads"][0]["title"], "Updated headline")
            self.assertEqual(second["comments"][0]["body"], "Updated root")
            self.assertEqual(len(second["comments"]), 1)
            self.assertEqual(first["comments"][0]["body"], "root")
            self.assertEqual(first["comments"][2]["parent_id"], "c2")
            self.assertEqual(first["comments"][2]["depth"], 2)


if __name__ == "__main__":
    unittest.main()
