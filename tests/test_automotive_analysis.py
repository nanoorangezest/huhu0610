from __future__ import annotations

import json
import unittest

from reddit_collector.analysis import AutomotiveAnalyzer


class AutomotiveAnalysisTests(unittest.TestCase):
    def setUp(self) -> None:
        self.threads = [
            {
                "id": "t1",
                "title": "Which European wagon works for a family?",
                "body": "Looking for owner experience.",
                "subreddit": "cars",
                "reported_comment_count": 12,
                "created_utc": 1_700_000_000,
            },
            {
                "id": "t2",
                "title": "Long-distance estate ownership",
                "body": "Maintenance and safety discussion.",
                "subreddit": "whatcarshouldIbuy",
                "reported_comment_count": 8,
                "created_utc": 1_700_100_000,
            },
        ]
        self.comments = [
            {
                "id": "c1",
                "thread_id": "t1",
                "body": "My Volvo V60 is great, comfortable and very practical for family trips.",
                "score": 21,
                "created_utc": 1_700_001_000,
            },
            {
                "id": "c2",
                "thread_id": "t1",
                "body": "Our Volvo V60 had a dangerous brake failure and nearly crashed.",
                "score": 12,
                "created_utc": 1_700_002_000,
            },
            {
                "id": "c3",
                "thread_id": "t2",
                "body": "The V60 is spacious, reliable and good on long journeys.",
                "score": 8,
                "created_utc": 1_700_101_000,
            },
            {
                "id": "c4",
                "thread_id": "t2",
                "body": "BMW 3 Series Touring steering failure was dangerous; I nearly crashed.",
                "score": 17,
                "created_utc": 1_700_102_000,
                "permalink": "https://reddit.test/c4",
            },
            {
                "id": "c5",
                "thread_id": "t1",
                "body": "The BMW 3 Series Touring is comfortable and excellent to drive.",
                "score": 6,
                "created_utc": 1_700_003_000,
            },
            {
                "id": "c6",
                "thread_id": "t2",
                "body": "A generic wagon or estate needs useful cargo space and low running costs.",
                "score": 4,
                "created_utc": 1_700_103_000,
            },
        ]
        self.collection_results = [
            {
                "thread_id": "t1",
                "collected_comments": 3,
                "unresolved_more_count": 2,
                "truncated": True,
                "warnings": ["Reached per-thread comment limit"],
            },
            {
                "thread_id": "t2",
                "collected_comments": 3,
                "unresolved_more_count": 0,
                "truncated": False,
                "warnings": [],
            },
        ]

    def test_products_aggregate_mentions_across_threads(self) -> None:
        result = AutomotiveAnalyzer(max_clusters=2).analyze(
            self.threads,
            self.comments,
            self.collection_results,
            keywords=["欧洲 wagon"],
        )
        products = {row["product"]: row for row in result["products"]}

        volvo = products["Volvo V60"]
        self.assertEqual(volvo["mention_count"], 3)
        self.assertEqual(volvo["comment_mention_count"], 3)
        self.assertEqual(volvo["thread_count"], 2)
        self.assertEqual(volvo["mentioning_comment_count"], 3)
        self.assertAlmostEqual(volvo["negative_ratio"], 1 / 3, places=3)
        self.assertEqual(volvo["high_severity_count"], 1)
        self.assertTrue(volvo["representative_quotes"][0]["high_severity"])

        bmw = products["BMW 3 Series Touring"]
        self.assertEqual(bmw["mention_count"], 2)
        self.assertEqual(bmw["thread_count"], 2)
        self.assertEqual(bmw["high_severity_count"], 1)

    def test_generic_body_style_words_are_not_products(self) -> None:
        result = AutomotiveAnalyzer().analyze(
            self.threads,
            [self.comments[-1]],
            keywords="European wagon",
        )
        self.assertEqual(result["products"], [])

    def test_sentiment_severity_clusters_keywords_and_coverage(self) -> None:
        result = AutomotiveAnalyzer(max_clusters=2).analyze(
            self.threads,
            self.comments,
            self.collection_results,
            keywords=["欧洲", "wagon", "wagon"],
        )

        distribution = result["sentiment"]["distribution"]
        self.assertEqual(sum(distribution.values()), len(self.comments))
        self.assertGreaterEqual(distribution["positive"], 2)
        self.assertGreaterEqual(distribution["negative"], 2)
        self.assertEqual(len(result["severity_cases"]), 2)
        self.assertIn("BMW 3 Series Touring", result["severity_cases"][0]["products"])
        self.assertTrue(result["conclusions"])

        clusters = result["clusters"]
        self.assertIn(clusters["engine"], {"sklearn-kmeans", "builtin-kmeans"})
        self.assertGreaterEqual(clusters["cluster_count"], 1)
        self.assertEqual(sum(item["size"] for item in clusters["items"]), len(self.comments))
        self.assertTrue(all(item["top_terms"] for item in clusters["items"]))
        self.assertTrue(result["keywords"])

        coverage = result["coverage"]
        self.assertEqual(coverage["thread_count"], 2)
        self.assertEqual(coverage["analyzed_comment_count"], 6)
        self.assertEqual(coverage["truncated_thread_count"], 1)
        self.assertEqual(coverage["unresolved_more_count"], 2)
        self.assertAlmostEqual(coverage["estimated_comment_coverage_ratio"], 0.3)
        self.assertEqual(result["query_keywords"], ["欧洲", "wagon"])
        json.dumps(result, ensure_ascii=False)

    def test_custom_alias_dictionary_is_extensible(self) -> None:
        analyzer = AutomotiveAnalyzer(
            product_aliases={
                "Renault Megane Estate": {
                    "brand": "Renault",
                    "aliases": ["renault megane estate", "megane sport tourer"],
                }
            }
        )
        result = analyzer.analyze(
            self.threads[:1],
            [
                {
                    "id": "custom",
                    "thread_id": "t1",
                    "body": "My Megane Sport Tourer is practical and reliable.",
                }
            ],
        )
        products = {row["product"] for row in result["products"]}
        self.assertIn("Renault Megane Estate", products)

    def test_language_scope_and_dedup_keep_original_evidence(self) -> None:
        originals = [
            "The Toyota RAV4 is reliable and excellent. The Model Y had brake failure.",
            "La Toyota RAV4 est agréable mais les coûts de réparation restent élevés.",
            "This roof rack is practical and was worth the price for our family.",
            "> The RAV4 caught fire.\n\nMy Model Y has never had brake failure while driving.",
        ]
        comments = [
            {"id": str(index), "thread_id": "t1", "body": body, "author_key": "anonymous"}
            for index, body in enumerate(originals)
        ]
        comments.append({**comments[0], "id": "copy"})
        result = AutomotiveAnalyzer().analyze(
            self.threads[:1], comments, keywords=["roof rack"],
        )
        product = {row["product"]: row for row in result["products"]}
        self.assertEqual(result["coverage"]["duplicate_comment_count"], 1)
        self.assertEqual(result["annotations"]["comments"]["1"], "fr")
        self.assertEqual(product["Toyota RAV4"]["sentiment_comment_count"], 1)
        self.assertEqual(product["Toyota RAV4"]["high_severity_count"], 0)
        self.assertEqual(product["Tesla Model Y"]["high_severity_count"], 1)
        self.assertEqual(product["Tesla Model Y"]["severity_cases"][0]["text"], originals[0])
        self.assertEqual(product["Roof rack"]["entity_type"], "accessory")
        self.assertIn("Toyota", {row["product"] for row in result["brands"]})
        self.assertEqual(result["targets"][0]["mention_count"], 1)


if __name__ == "__main__":
    unittest.main()
