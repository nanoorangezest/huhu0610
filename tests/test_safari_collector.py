from __future__ import annotations

import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup

from reddit_collector.api import JobRequest
from reddit_collector.domain import CollectionSpec, CollectionStopped
from reddit_collector.safari_collector import (
    SafariRedditCollector, _blocked, _parse_thread, _post, _search_is_empty, _search_posts,
)


SEARCH = """
<aside><a href="/r/cars/comments/aaaa/ignored/">Recommendation</a></aside>
<main>
  <header><a href="/r/cars/comments/abcd/rav4/">RAV4 review</a></header>
  <a href="/r/cars/comments/abcd/rav4/?sort=top">Same post</a>
  <a href="https://evil.example/r/cars/comments/abab/injected/">External link</a>
  <a href="/r/cars/comments/abcd/rav4/c02/">Link to reply</a>
  <a href="/r/cars/comments/bcde/ownership/">Ownership</a>
</main>
"""
THREAD = """
<shreddit-post id="t3_abcd" post-title="Toyota RAV4 review"
  author="driver" score="21" comment-count="7" created-timestamp="2026-03-05T00:00:00Z">
  <div slot="text-body"><p>Comparing winter use.</p></div>
</shreddit-post>
<shreddit-comment thingId="t1_c01" parentId="t3_abcd" depth="0"
    author="driver" score="3" created-timestamp="2026-03-05T01:00:00Z">
  <div slot="comment">I love the RAV4.</div>
  <shreddit-comment thingId="t1_c02" parentId="t1_c01" depth="1"
      author="another_driver">
    <div slot="comment">The RAV4 had brake failure.</div>
  </shreddit-comment>
  <a class="more-comments-link" href="/r/cars/comment/c03/">More replies</a>
</shreddit-comment>
"""


class SafariCollectorTests(unittest.TestCase):
    def test_extracts_unique_post_links_in_page_order(self):
        actual = _search_posts(BeautifulSoup(SEARCH, "html.parser"))
        self.assertEqual([post.id for post in actual], ["abcd", "bcde"])
        self.assertIsNone(_post("http://www.reddit.com/r/cars/comments/abcd/rav4/"))
        self.assertIsNone(_post("https://www.reddit.com@evil.example/r/cars/comments/abcd/rav4/"))

    def test_retains_comment_structure_and_reports_page_gaps(self):
        post = _post("/r/cars/comments/abcd/rav4/")
        page = BeautifulSoup(THREAD, "html.parser")
        result = _parse_thread(page, post, 200, "test")
        self.assertEqual(result.thread.reported_comment_count, 7)
        self.assertEqual(result.thread.score, 21)
        self.assertEqual(result.thread.created_utc, 1772668800)
        self.assertEqual(result.thread.author_key, result.comments[0].author_key)
        self.assertIsNone(result.comments[0].author_name)
        self.assertIsNone(result.comments[1].score)
        self.assertEqual(result.comments[1].depth, 1)
        self.assertEqual(result.comments[1].parent_id, "c01")
        self.assertEqual(result.unresolved_more_count, 1)
        self.assertEqual(result.raw_snapshot["source"], "reddit_safari")
        self.assertEqual(result.comments[0].body, "I love the RAV4.")
        capped = _parse_thread(page, post, 1, "test")
        self.assertEqual(len(capped.comments), 1)
        self.assertTrue(capped.truncated)

    def test_reads_comments_with_text_in_reddit_templates(self):
        source = THREAD.replace(
            '<shreddit-comment thingId="t1_c01"', '<template for="r_1"><shreddit-comment thingId="t1_c01"'
        ) + "</template>"
        source = source.replace("created-timestamp=\"2026-03-05T01:00:00Z\"", "created=\"2026-03-05T01:00:00+0000\"")
        post = _post("/r/cars/comments/abcd/rav4/")
        result = _parse_thread(BeautifulSoup(source, "html.parser"), post, 200, "test")
        self.assertEqual([comment.body for comment in result.comments], [
            "I love the RAV4.", "The RAV4 had brake failure.",
        ])
        self.assertEqual(result.comments[0].created_utc, 1772672400)
        self.assertEqual(result.comments[1].parent_id, "c01")

    def test_detects_access_block_without_navigation_retry(self):
        collector = SafariRedditCollector(author_hash_salt="test")
        blocked = "https://www.reddit.com/r/cars/search/#roadsignal\n<title>Too Many Requests</title>"
        with patch("reddit_collector.safari_collector._run_safari", side_effect=["", blocked]) as control:
            with patch("reddit_collector.safari_collector.time.sleep"):
                with self.assertRaises(CollectionStopped):
                    collector._load("https://www.reddit.com/r/cars/search/")
        self.assertEqual(control.call_count, 2)
        with self.assertRaises(CollectionStopped):
            _blocked(BeautifulSoup("<title>Login</title>", "html.parser"), "https://www.reddit.com/login/#roadsignal")

    def test_only_confirmed_empty_search_is_returned_as_no_results(self):
        collector = SafariRedditCollector(author_hash_salt="test")
        url = "https://www.reddit.com/r/cars/search/?q=model+y"
        empty_page = "<main><h1>Hm…we couldn’t find any results for model y</h1></main>"
        incomplete_page = "<main><h1>Posts</h1></main>"
        self.assertTrue(_search_is_empty(BeautifulSoup(empty_page, "html.parser")))
        self.assertFalse(_search_is_empty(BeautifulSoup(incomplete_page, "html.parser")))
        with patch("reddit_collector.safari_collector.time.sleep"):
            with patch("reddit_collector.safari_collector._run_safari", side_effect=["", f"{url}#roadsignal\n{empty_page}"]):
                self.assertFalse(_search_posts(collector._load(url)))
            with patch("reddit_collector.safari_collector._run_safari", side_effect=["", f"{url}#roadsignal\n{incomplete_page}"]):
                with patch("reddit_collector.safari_collector.time.monotonic", side_effect=[0, 0, 16]):
                    with self.assertRaisesRegex(CollectionStopped, "未能识别帖子"):
                        collector._load(url)

    def test_default_search_preserves_plain_words_and_explicit_queries(self):
        self.assertEqual(JobRequest(source="reddit_safari", keywords=["model y"]).query, "model y")
        request = JobRequest(keywords=["model y", "winter range"], keyword_operator="OR")
        self.assertEqual(request.query, "model y OR winter range")
        exact = JobRequest(keywords=["model y"], query='title:"model y"')
        self.assertEqual(exact.query, 'title:"model y"')

    def test_community_scope_encodes_query_and_filters_unrelated_links(self):
        collector = SafariRedditCollector(author_hash_salt="test")
        page = BeautifulSoup(SEARCH, "html.parser")
        try:
            with patch.object(collector, "_load", return_value=page) as load:
                spec = CollectionSpec(query='RAV4 "winter range"', subreddits=("r/cars",), max_posts_total=1)
                self.assertEqual([post.id for post in collector.discover(spec)], ["abcd"])
            search_url, = load.call_args.args
            self.assertIn("/r/cars/search/?q=RAV4+%22winter+range%22", search_url)
        finally:
            collector.close()
