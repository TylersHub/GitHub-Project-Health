from datetime import datetime, timezone
import unittest
from unittest.mock import Mock

from github_activity import activity_category, collect_activity


class ActivityTests(unittest.TestCase):
    def test_exact_thresholds_and_whole_period_normalization(self):
        for count, days, category in (
            (0, 90, "very_low"), (4, 90, "very_low"), (5, 90, "moderate"),
            (89, 90, "moderate"), (90, 90, "high"),
            (13, 242, "very_low"), (14, 242, "moderate"),
            (241, 242, "moderate"), (242, 242, "high"),
        ):
            with self.subTest(count=count, days=days):
                self.assertEqual(activity_category(count, days), category)
        with self.assertRaises(ValueError):
            activity_category(1, 0)

    def test_pages_deduplication_identity_merges_and_exclusive_bounds(self):
        start = datetime(2024, 11, 1, tzinfo=timezone.utc)
        end = datetime(2025, 7, 1, tzinfo=timezone.utc)
        human = {"id": 1, "login": "person", "type": "User"}

        def commit(sha, date, author=human, parents=1):
            return {
                "sha": sha, "author": author, "parents": [{}] * parents,
                "commit": {
                    "author": {"date": "2020-01-01T00:00:00Z"},
                    "committer": {"date": date},
                },
            }

        first = commit("a", "2024-11-01T00:00:00Z")
        client = Mock()
        client.rest_pages.return_value = iter([
            [first, commit("bot", "2025-01-01T00:00:00Z",
                           {"id": 2, "login": "robot[bot]", "type": "Bot"})],
            [first, commit("unknown", "2025-02-01T00:00:00Z", None),
             commit("merge", "2025-03-01T00:00:00Z", parents=2),
             commit("end", "2025-07-01T00:00:00Z"),
             commit("before", "2024-10-31T23:59:59Z"),
             commit("b", "2025-06-30T23:59:59Z")],
        ])
        result = collect_activity(client, {
            "id": 1, "full_name": "a/b", "default_branch": "main", "archived": True,
        }, start, end)
        self.assertTrue(result["coverage_complete"])
        self.assertEqual(result["human_nonmerge_commits"], 2)
        self.assertEqual(result["human_contributors"], 1)
        self.assertEqual(result["excluded_merge_commits"], 1)
        self.assertEqual(result["excluded_bot_or_unknown_commits"], 2)
        self.assertEqual(result["pages"], 2)
        self.assertEqual(len(result["monthly_human_commits"]), 8)
        self.assertEqual(sum(result["monthly_human_commits"].values()), 2)
        self.assertEqual(result["monthly_human_commits"]["2025-06"], 1)
        self.assertEqual(result["last_human_commit_in_period"], "2025-06-30T23:59:59+00:00")
        self.assertTrue(result["archived_at_screening_snapshot"])
        self.assertEqual(result["activity_category"], "very_low")
        self.assertEqual(client.rest_pages.call_args.args[1]["sha"], "main")

    def test_empty_success_is_zero_but_failed_pagination_is_not(self):
        start = datetime(2024, 11, 1, tzinfo=timezone.utc)
        end = datetime(2025, 7, 1, tzinfo=timezone.utc)
        repo = {"id": 1, "full_name": "a/b", "default_branch": "main"}
        client = Mock()
        client.rest_pages.return_value = iter([[]])
        self.assertEqual(collect_activity(client, repo, start, end)["human_nonmerge_commits"], 0)

        def failed_pages():
            yield []
            raise RuntimeError("Unavailable page")

        client.rest_pages.return_value = failed_pages()
        with self.assertRaisesRegex(RuntimeError, "Unavailable"):
            collect_activity(client, repo, start, end)


if __name__ == "__main__":
    unittest.main()
