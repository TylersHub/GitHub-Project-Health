import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from github_collection import (
    CachedGitHub, collect_repository, compact_commit, replace_file, write_json,
)
from supabase_loader import author_record


USER = {"id": 1, "login": "human", "type": "User"}


def issue(number, created, pr=False):
    item = {
        "number": number, "node_id": f"node-{number}", "state": "open",
        "created_at": created, "closed_at": None, "user": USER, "comments": 0,
    }
    if pr:
        item["pull_request"] = {}
    return item


class CollectionTests(unittest.TestCase):
    @patch("github_collection.time.sleep")
    @patch("github_collection.Path.replace")
    def test_atomic_replace_retries_transient_windows_file_locks(self, replace, sleep):
        replace.side_effect = [PermissionError("locked"), None]
        replace_file(Path("source.tmp"), Path("destination.json"))
        self.assertEqual(replace.call_count, 2)
        sleep.assert_called_once()
        replace.reset_mock()
        replace.side_effect = PermissionError("locked")
        with self.assertRaises(PermissionError):
            replace_file(Path("source.tmp"), Path("destination.json"))
        self.assertEqual(replace.call_count, 8)

    def test_graphql_paginates_each_nested_review_connection(self):
        client = CachedGitHub("fake-token", "unused")
        items = [issue(1, "2024-01-01Z", True), issue(2, "2024-01-01Z", True)]

        def node(number, more):
            return {
                "__typename": "PullRequest", "id": f"node-{number}", "number": number,
                "mergedAt": "2024-02-01Z",
                "reviews": {
                    "nodes": [{"databaseId": 10 + number, "state": "COMMENTED"}],
                    "pageInfo": {"hasNextPage": more, "endCursor": "cursor" if more else None},
                },
            }
        client.request = Mock(side_effect=[
            {"data": {"data": {"nodes": [node(1, True), node(2, False)]}}},
            {"data": {"data": {"nodes": [node(1, False)]}}},
        ])
        reviews = client.reviews(items)
        self.assertEqual(len(reviews), 3)
        self.assertEqual(client.request.call_args.kwargs["body"]["variables"],
                         {"ids": ["node-1"], "after": "cursor"})
        self.assertEqual(items[0]["pull_request"]["merged_at"], "2024-02-01Z")

    def test_partial_graphql_data_is_not_cached(self):
        with tempfile.TemporaryDirectory() as directory:
            response = Mock(status_code=200, headers={}, links={})
            response.json.return_value = {"data": {"nodes": []}, "errors": [{"message": "failed"}]}
            session = Mock()
            session.request.return_value = response
            client = CachedGitHub("fake-token", directory, session)
            with self.assertRaisesRegex(RuntimeError, "partial"):
                client.request("POST", "https://api.github.com/graphql", body={"query": "q"})
            self.assertEqual(list(Path(directory).glob("*.json")), [])

    def test_saved_request_is_reused_and_no_credentials_are_cached(self):
        with tempfile.TemporaryDirectory() as directory:
            response = Mock(status_code=200, headers={}, links={})
            response.json.return_value = []
            session = Mock()
            session.request.return_value = response
            client = CachedGitHub("private-test-token", directory, session)
            for _ in range(2):
                client.request("GET", "https://api.github.com/repos/a/b/issues", params={"state": "all"})
            session.request.assert_called_once()
            self.assertEqual(client.cache_hits, 1)
            self.assertNotIn("private-test-token", next(Path(directory).glob("*.json")).read_text())

    def test_search_budget_is_separate_and_live_rate_limits_are_not_cached(self):
        with tempfile.TemporaryDirectory() as directory:
            response = Mock(status_code=200, headers={
                "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "123",
            }, links={})
            response.json.return_value = {"items": []}
            session = Mock()
            session.request.return_value = response
            client = CachedGitHub("fake-token", directory, session)
            client.request("GET", "https://api.github.com/search/repositories", params={"q": "q"})
            self.assertEqual(client.wait_until["core"], 0)
            self.assertEqual(client.wait_until["search"], 124)
            client.request("GET", "https://api.github.com/rate_limit")
            client.wait_until["core"] = 0
            client.request("GET", "https://api.github.com/rate_limit")
            self.assertEqual(session.request.call_count, 3)
            self.assertEqual(client.requests_by_resource["search"], 1)
            self.assertEqual(client.requests_by_resource["core"], 2)

    def test_collection_reuses_screening_and_filters_out_of_window_events(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "a__b"
            write_json(folder / "repo.json", {"id": 1, "full_name": "a/b"})
            raw_commit = {
                "sha": "abc", "author": USER, "parents": [],
                "commit": {
                    "author": {"date": "2024-01-01T00:00:00Z", "email": "unused@example.invalid"},
                    "committer": {"date": "2024-01-01T00:00:00Z"}, "message": "not stored",
                },
            }
            write_json(folder / "commits_1.json", [raw_commit])
            write_json(folder / "issues_1.json", [
                issue(3, "2024-11-02T00:00:00Z"), issue(4, "2026-01-01T00:00:00Z"),
            ])
            old = issue(1, "2020-01-01T00:00:00Z")
            feature = issue(2, "2024-01-01T00:00:00Z", True)
            closed = issue(5, "2020-01-01T00:00:00Z", True)
            closed.update(state="closed", closed_at="2021-01-01T00:00:00Z")
            client = Mock()
            client.rest_pages.side_effect = [
                iter([[closed, feature, issue(3, "2024-11-02T00:00:00Z")]]),
                iter([[old]]),
                iter([[
                    {"id": 1, "issue_url": "https://api.github.com/repos/a/b/issues/2",
                     "user": USER, "created_at": "2024-02-01T00:00:00Z", "body": "omit"},
                    {"id": 2, "issue_url": "https://api.github.com/repos/a/b/issues/2",
                     "user": USER, "created_at": "2025-07-01T00:00:00Z"},
                ]]),
            ]
            client.reviews.return_value = [
                {"databaseId": 1, "submittedAt": "2024-02-01T00:00:00Z", "state": "APPROVED"},
                {"databaseId": 2, "submittedAt": None, "state": "PENDING"},
                {"databaseId": 3, "submittedAt": "2025-07-01T00:00:00Z", "state": "COMMENTED"},
            ]
            report = {
                "feature_start": "2023-11-01T00:00:00+00:00",
                "cutoff": "2024-11-01T00:00:00+00:00",
                "outcome_end": "2025-07-01T00:00:00+00:00",
                "snapshot_at": "2026-12-01T00:00:00+00:00",
            }
            selected = {
                "repository": "a/b", "feature_commit_history_complete": True,
                "request_cohort_complete": True,
            }
            bundle = collect_repository(client, root, report, selected)
            self.assertEqual({i["number"] for i in bundle["issues"]}, {1, 2, 3, 5})
            self.assertEqual(
                {i["number"] for i in client.reviews.call_args.args[0]}, {2, 5},
            )
            self.assertEqual(len(bundle["comments"]), 1)
            self.assertNotIn("body", bundle["comments"][0])
            self.assertNotIn("message", bundle["commits"][0]["commit"])
            self.assertEqual(len(bundle["reviews"]), 1)
            self.assertNotIn("since", client.rest_pages.call_args_list[1].args[1])
            self.assertEqual(collect_repository(client, root, report, selected), bundle)
            self.assertEqual(client.rest_pages.call_count, 3)
            self.assertEqual(bundle["coverage"]["commits_features"][1], report["cutoff"])

            bundle["specification"]["version"] = 1
            bundle["issues"] = [i for i in bundle["issues"] if i["number"] != 5]
            previous_pr = next(i for i in bundle["issues"] if i["number"] == 2)
            previous_pr["pull_request"]["merged_at"] = "2024-03-01T00:00:00Z"
            write_json(root / "collection" / "a__b" / "dataset.json", bundle)
            client.rest_pages.side_effect = [
                iter([[closed, feature]]), iter([[old]]), iter([[]]),
            ]
            client.reviews.return_value = [{
                "databaseId": 4, "pr_number": 5, "submittedAt": "2024-03-01T00:00:00Z",
                "state": "COMMENTED",
            }]
            upgraded = collect_repository(client, root, report, selected)
            self.assertEqual(upgraded["specification"]["version"], 2)
            self.assertEqual(
                {i["number"] for i in client.reviews.call_args.args[0]}, {5},
            )
            self.assertEqual({r["databaseId"] for r in upgraded["reviews"]}, {1, 4})
            retained_pr = next(i for i in upgraded["issues"] if i["number"] == 2)
            self.assertEqual(retained_pr["pull_request"]["merged_at"], "2024-03-01T00:00:00Z")

    def test_author_records_never_invent_humans_from_git_email(self):
        self.assertTrue(author_record(USER)[4])
        self.assertIsNone(author_record(None))
        value = {"sha": "abc", "commit": {"author": {"email": "Unknown@Example.invalid"}}}
        record = author_record(None, value)
        self.assertTrue(record[0].startswith("email:"))
        self.assertNotIn("example", record[0])
        self.assertFalse(record[4])
        self.assertFalse(author_record({"id": 3, "login": "robot", "type": "Bot"})[4])

    def test_missing_graphql_pr_fails_completeness(self):
        client = CachedGitHub("fake-token", "unused")
        client.request = Mock(return_value={"data": {"data": {"nodes": [None]}}})
        with self.assertRaisesRegex(RuntimeError, "unavailable"):
            client.reviews([issue(1, "2024-01-01Z", True)])


if __name__ == "__main__":
    unittest.main()
