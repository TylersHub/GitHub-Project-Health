"""Exercise the one-repository command with fixed API responses and a local database."""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ml import health, train


CUTOFF = datetime(2025, 12, 1, tzinfo=timezone.utc)
SNAPSHOT = datetime(2025, 12, 15, tzinfo=timezone.utc)
REPO = {
    "id": 899999999002, "full_name": "example/library", "html_url": "https://github.com/example/library",
    "visibility": "public", "language": "Python", "stargazers_count": 700, "archived": False,
    "created_at": "2020-01-01T00:00:00Z", "default_branch": "main",
}
AUTHOR = {"id": 15, "login": "author", "type": "User"}
REVIEWER = {"id": 16, "login": "reviewer", "type": "User"}


def api_request(method, url, **kwargs):
    name = url.removeprefix(f"{health.BASE_URL}/repos/example/library")
    commit_time = "2025-08-01T00:00:00Z"
    commits = [
        {"sha": f"{index:040x}", "author": AUTHOR, "parents": [{}],
         "commit": {"author": {"date": commit_time}, "committer": {"date": commit_time}}}
        for index in range(35)
    ]
    pr = {"number": 1, "node_id": "pr1", "state": "open", "user": AUTHOR,
          "created_at": "2025-06-01T00:00:00Z", "pull_request": {"merged_at": None}}
    responses = {
        "": REPO,
        "/commits": commits,
        "/issues": [pr],
        "/issues/comments": [],
        "/pulls/1/reviews": [
            {"id": 5, "state": "APPROVED", "submitted_at": "2025-06-02T00:00:00Z", "user": REVIEWER},
            {"id": 6, "state": "APPROVED", "submitted_at": "2025-12-04T00:00:00Z", "user": AUTHOR},
        ],
    }
    return {"data": responses[name], "next": None}


class HealthTests(unittest.TestCase):
    def test_accepts_github_repo_urls_and_rejects_other_locations(self):
        self.assertEqual(health.repo_name("https://github.com/example/library/"), "example/library")
        for invalid in ("https://other.com/example/library", "example/..", "example/library/issues"):
            with self.subTest(invalid=invalid), self.assertRaises(argparse.ArgumentTypeError):
                health.repo_name(invalid)

    def test_recent_repo_reports_insufficient_history_without_downloading_activity(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            client = health.HealthGitHub("", directory)
            young_repo = dict(REPO, created_at="2025-11-01T00:00:00Z")
            with patch.object(client, "request", return_value={"data": young_repo}) as request:
                report = health.check_repository("example/library", CUTOFF, SNAPSHOT, client, directory)
            self.assertEqual(report["status"], "insufficient_history")
            self.assertEqual(report["metrics"], {})
            request.assert_called_once_with("GET", f"{health.BASE_URL}/repos/example/library")

    def test_reviews_with_token_use_the_existing_graphql_collector(self):
        with tempfile.TemporaryDirectory() as temp:
            client = health.HealthGitHub("fixture-token", Path(temp))
            items = [{"number": 1, "node_id": "pr1"}]
            with patch.object(health.CachedGitHub, "reviews", return_value=[{"pr_number": 1}]) as collect:
                self.assertEqual(client.reviews(items), [{"pr_number": 1}])
            collect.assert_called_once_with(items)

    def test_non_public_repos_require_an_explicit_opt_in(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            client = health.HealthGitHub("fixture-token", directory)
            repo = dict(REPO, private=True, visibility="private", created_at="2025-11-01T00:00:00Z")
            with patch.object(client, "request", return_value={"data": repo}):
                with self.assertRaisesRegex(ValueError, "--allow-private"):
                    health.check_repository("example/library", CUTOFF, SNAPSHOT, client, directory)
                report = health.check_repository("example/library", CUTOFF, SNAPSHOT, client, directory,
                                                 allow_private=True)
            self.assertEqual(report["visibility"], "private")

    def test_full_report_and_saved_model_scoring(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            run = train.run_training(train.DATA_DIR, directory / "outputs")
            client = health.HealthGitHub("", directory)
            with patch.object(client, "request", side_effect=api_request):
                report = health.check_repository("example/library", CUTOFF, SNAPSHOT, client, directory, run)
            self.assertEqual(report["status"], "measured")
            self.assertEqual(report["metrics"]["human_commits"], 35)
            self.assertEqual(report["metrics"]["active_reviewers"], 1)
            self.assertEqual(report["metrics"]["open_prs"], 1)
            self.assertEqual(report["model"]["status"], "exploratory")
            self.assertEqual(set(report["model"]["scores"]), {"model_a", "model_b"})
            for result in report["model"]["scores"].values():
                self.assertTrue(0 <= result["score"] <= 1)
                self.assertEqual(result["flagged"], result["score"] >= 0.5)


if __name__ == "__main__":
    unittest.main()
