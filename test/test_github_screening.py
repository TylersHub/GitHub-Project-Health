import contextlib
from datetime import datetime, timedelta
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests

from github_screening import (
    DEFAULT_CUTOFF, GitHub, UTC, add_months, discover, github_token, is_human, main,
    feature_activity, metadata_reasons, outcome_bounds, screen,
)


def repository(**changes):
    repo = {
        "full_name": "example/project", "html_url": "https://github.com/example/project",
        "visibility": "public", "private": False, "fork": False,
        "language": "Python", "stargazers_count": 200,
        "created_at": "2021-12-31T23:59:59Z", "archived": False,
        "default_branch": "main",
    }
    return dict(repo, **changes)


def item(number, created="2024-11-01T00:00:00Z", user=None, pr=False):
    value = {
        "number": number, "created_at": created,
        "user": user if user is not None else {
            "id": number, "login": f"human{number}", "type": "User",
        },
    }
    if pr:
        value["pull_request"] = {}
    return value


def commit(number, authored_at="2023-11-01T00:00:00Z", **changes):
    value = {
        "sha": f"sha-{number}",
        "commit": {"author": {"date": authored_at}},
        "author": {"id": 1, "login": "maintainer", "type": "User"},
        "parents": [{"sha": "parent"}],
    }
    return dict(value, **changes)


def feature_commits(count=30):
    return [commit(n) for n in range(count)]


SNAPSHOT = datetime(2025, 7, 1, tzinfo=UTC)


class ScreeningTests(unittest.TestCase):
    def test_calendar_windows(self):
        self.assertEqual(add_months(DEFAULT_CUTOFF, -12).isoformat(),
                         "2023-11-01T00:00:00+00:00")
        cohort_end, outcome_end = outcome_bounds(DEFAULT_CUTOFF, 8)
        self.assertEqual(cohort_end.isoformat(), "2025-04-01T00:00:00+00:00")
        self.assertEqual(outcome_end.isoformat(), "2025-07-01T00:00:00+00:00")
        self.assertEqual(add_months(datetime(2024, 2, 29, tzinfo=UTC), 12).day, 28)

    def test_six_month_horizon_reserves_a_full_ninety_days(self):
        cohort_end, outcome_end = outcome_bounds(DEFAULT_CUTOFF, 6)
        self.assertEqual(outcome_end.isoformat(), "2025-05-01T00:00:00+00:00")
        self.assertEqual(cohort_end.isoformat(), "2025-01-31T00:00:00+00:00")
        self.assertLessEqual(cohort_end + timedelta(days=90), outcome_end)
        client = Mock()
        client.get.side_effect = [
            (repository(), None),
            (feature_commits(), None),
            ([item(10, "2025-01-31T00:00:00Z"),
              *[item(n, "2025-01-30T23:59:59Z") for n in range(1, 6)]], None),
        ]
        result = screen(client, "example/project", DEFAULT_CUTOFF, outcome_end, 6)
        self.assertEqual(result["status"], "eligible")
        self.assertEqual(result["eligible_requests"], 5)

    def test_sample_threshold_boundaries(self):
        for stars in (200, 20_000):
            self.assertEqual(metadata_reasons(repository(stargazers_count=stars),
                                              DEFAULT_CUTOFF), [])
        for changes in (
            {"stargazers_count": 199}, {"stargazers_count": 20_001},
            {"created_at": "2023-11-02T00:00:00Z"}, {"fork": True},
            {"private": True}, {"language": "JavaScript"},
        ):
            self.assertTrue(metadata_reasons(repository(**changes), DEFAULT_CUTOFF))

    def test_creation_date_accepts_new_cutoff_and_preserves_feature_coverage(self):
        for date in ("2022-01-01T00:00:00Z", "2023-11-01T00:00:00Z"):
            self.assertEqual(metadata_reasons(repository(created_at=date), DEFAULT_CUTOFF), [])
        self.assertTrue(metadata_reasons(
            repository(created_at="2023-11-01T00:00:01Z"), DEFAULT_CUTOFF,
        ))

    def test_tutorial_and_coursework_metadata_excluded(self):
        for changes in (
            {"full_name": "example/python-tutorial"},
            {"description": "My coursework for university"},
            {"topics": ["python", "homework"]},
            {"full_name": "example/course_project"},
            {"description": "Student projects for programming"},
        ):
            reasons = metadata_reasons(repository(**changes), DEFAULT_CUTOFF)
            self.assertTrue(any("Tutorial/coursework" in reason for reason in reasons))
        self.assertEqual(metadata_reasons(
            repository(description="Production task scheduler"), DEFAULT_CUTOFF,
        ), [])

    def test_commit_and_contributor_thresholds(self):
        for count, expected in ((29, "ineligible"), (30, "eligible"), (0, "ineligible")):
            with self.subTest(count=count):
                client = Mock()
                client.get.side_effect = [
                    (repository(), None), (feature_commits(count), None),
                    ([item(n) for n in range(1, 6)], None),
                ]
                result = screen(client, "example/project", DEFAULT_CUTOFF, SNAPSHOT)
                self.assertEqual(result["status"], expected)
                self.assertEqual(result["feature_human_commits"], count)
                self.assertEqual(result["feature_human_contributors"], int(count > 0))
                self.assertTrue(result["feature_commit_history_complete"])
                if count < 30:
                    self.assertIsNone(result["eligible_requests"])
                    self.assertEqual(client.get.call_count, 2)

    def test_feature_commits_paginate_deduplicate_and_filter(self):
        client = Mock()
        client.get.side_effect = [
            ([commit(1), commit(2, "2024-10-31T23:59:59Z"),
              commit(3, "2024-11-01T00:00:00Z"),
              commit(4, "2023-10-31T23:59:59Z"),
              commit(5, parents=[{}, {}])], "next-commits"),
            ([commit(1), commit(6, author=None),
              commit(7, author={"id": 2, "type": "Bot", "login": "bot"}),
              commit(8, author={"id": 3, "type": "User", "login": "web-flow"}),
              commit(9, author={"id": 4, "type": "User", "login": "another"})], None),
        ]
        result = feature_activity(client, repository(), DEFAULT_CUTOFF, "example__project")
        self.assertEqual(result["feature_human_commits"], 3)
        self.assertEqual(result["feature_human_contributors"], 2)
        self.assertEqual(result["unknown_commit_authors"], 1)
        self.assertEqual(client.get.call_args_list[0].args[1]["sha"], "main")
        self.assertEqual(client.get.call_args_list[0].args[1]["since"],
                         "2023-11-01T00:00:00+00:00")
        self.assertEqual(client.get.call_args_list[1].args[:2], ("next-commits", None))

    def test_failed_commit_page_does_not_pass_even_after_thirty_commits(self):
        client = Mock()
        client.get.side_effect = [
            (repository(), None), (feature_commits(), "next-commits"),
            requests.HTTPError("commit page failed"),
        ]
        with self.assertRaises(requests.HTTPError):
            screen(client, "example/project", DEFAULT_CUTOFF, SNAPSHOT)

    def test_preferred_outcome_evidence_is_not_a_hard_minimum(self):
        for count in (5, 9, 10, 11):
            with self.subTest(count=count):
                client = Mock()
                client.get.side_effect = [
                    (repository(), None), (feature_commits(), None),
                    ([item(n) for n in range(1, count + 1)], None),
                ]
                result = screen(client, "example/project", DEFAULT_CUTOFF, SNAPSHOT)
                self.assertEqual(result["status"], "eligible")
                self.assertEqual(result["preferred_outcome_evidence"], count >= 10)

    def test_unknowns_and_bots_are_not_humans(self):
        for user in (None, {}, {"login": "person", "type": "User"},
                     {"id": 1, "login": "service", "type": "Bot"},
                     {"id": 1, "login": "service[bot]", "type": "User"},
                     {"id": 1, "login": "web-flow", "type": "User"},
                     {"id": 1, "login": "renovate", "type": "User"}):
            self.assertFalse(is_human(user))

    def test_cohort_pagination_boundaries_and_separate_counts(self):
        client = Mock()
        client.get.side_effect = [
            (repository(archived=True), None),
            (feature_commits(), None),
            ([item(10, "2025-04-01T00:00:00Z"),
              item(1, "2025-03-31T23:59:59Z", pr=True), item(2)], "next-page"),
            ([item(2), item(3), item(4), item(5),
              item(6, user={"id": 6, "login": "bot", "type": "Bot"}),
              item(7, user={}), item(8, "2024-10-31T23:59:59Z")], "older-page"),
        ]
        result = screen(client, "example/project", DEFAULT_CUTOFF, SNAPSHOT)
        self.assertEqual(result["status"], "eligible")
        self.assertEqual(result["human_issues"], 4)
        self.assertEqual(result["human_prs"], 1)
        self.assertEqual(result["unknown_openers"], 1)
        self.assertTrue(result["request_cohort_complete"])
        self.assertFalse(result["dataset_ready"])
        self.assertEqual(client.get.call_args_list[3].args[:2], ("next-page", None))
        self.assertNotIn("since", client.get.call_args_list[2].args[1])

    def test_below_five_is_insufficient_not_healthy(self):
        client = Mock()
        client.get.side_effect = [
            (repository(), None), (feature_commits(), None),
            ([item(n) for n in range(1, 5)], None),
        ]
        result = screen(client, "example/project", DEFAULT_CUTOFF, SNAPSHOT)
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertEqual(result["eligible_requests"], 4)

    def test_future_followup_does_not_query_requests(self):
        client = Mock()
        client.get.return_value = (repository(), None)
        result = screen(client, "example/project", DEFAULT_CUTOFF,
                        SNAPSHOT - timedelta(seconds=1))
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertIsNone(result["eligible_requests"])
        client.get.assert_called_once()

    def test_metadata_rejection_avoids_expensive_requests(self):
        client = Mock()
        client.get.return_value = (repository(fork=True), None)
        result = screen(client, "example/project", DEFAULT_CUTOFF, SNAPSHOT)
        self.assertEqual(result["status"], "ineligible")
        client.get.assert_called_once()

    def test_failed_page_never_becomes_insufficient_evidence(self):
        client = Mock()
        client.get.side_effect = [
            (repository(), None), (feature_commits(), None),
            ([item(n) for n in range(1, 6)], "next"),
            requests.HTTPError("failed page"),
        ]
        with self.assertRaises(requests.HTTPError):
            screen(client, "example/project", DEFAULT_CUTOFF, SNAPSHOT)

    def test_search_paginates_and_rejects_incomplete_results(self):
        client = Mock()
        client.get.side_effect = [
            ({"items": [{"full_name": "a/one"}]}, "next"),
            ({"items": [{"full_name": "b/two"}]}, None),
        ]
        self.assertEqual(list(discover(client, 2)), ["a/one", "b/two"])
        self.assertIn("created:<=2023-11-01", client.get.call_args_list[0].args[1]["q"])
        client.get.return_value = ({"incomplete_results": True}, None)
        client.get.side_effect = None
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            list(discover(client, 2))

    def test_discovery_does_not_fetch_unused_pages(self):
        client = Mock()
        client.get.return_value = (
            {"items": [{"full_name": "a/one"}, {"full_name": "b/two"}]}, "next",
        )
        candidates = discover(client, 1000)
        self.assertEqual(next(candidates), "a/one")
        client.get.assert_called_once()

    def run_discovery_batch(self, names, screening, arguments=()):
        with tempfile.TemporaryDirectory() as directory, \
                patch("github_screening.github_token", return_value="test-token"), \
                patch("github_screening.GitHub") as github, \
                patch("github_screening.discover", return_value=iter(names)) as discovery, \
                patch("github_screening.screen", side_effect=screening) as screening_mock, \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            github.return_value.calls = 12
            status = main(["--output", directory, *arguments])
            report = json.loads((Path(directory) / "report.json").read_text())
            selected = json.loads((Path(directory) / "eligible_repos.json").read_text())
            text = (Path(directory) / "eligible_repos.txt").read_text().splitlines()
            return status, report, selected, text, discovery.call_args, screening_mock.call_count

    @staticmethod
    def screening_result(name, status="eligible"):
        return {
            "repository": name, "status": status, "reasons": [],
            "dataset_ready": False, "request_cohort_complete": status == "eligible",
        }

    def test_default_collects_two_hundred_eligible_not_two_hundred_candidates(self):
        names = [f"example/repo{n}" for n in range(210)]
        results = [
            self.screening_result(name, "insufficient_evidence" if n < 5 else "eligible")
            for n, name in enumerate(names)
        ]
        status, report, selected, text, discovery, calls = self.run_discovery_batch(
            names, results,
        )
        self.assertEqual(status, 0)
        self.assertEqual(discovery.args[1], 1000)
        self.assertEqual(calls, 205)
        self.assertEqual(report["eligible_count"], 200)
        self.assertTrue(report["target_reached"])
        self.assertEqual(len(selected["results"]), 200)
        self.assertTrue(all(r["status"] == "eligible" for r in selected["results"]))
        self.assertEqual(text, names[5:205])
        self.assertEqual(selected["label_window_months"], 8)
        self.assertFalse(any(r["dataset_ready"] for r in selected["results"]))

    def test_candidate_exhaustion_saves_partial_list_and_reports_shortfall(self):
        status, report, selected, text, _, _ = self.run_discovery_batch(
            ["example/one", "example/two"],
            [self.screening_result("example/one"),
             self.screening_result("example/two", "insufficient_evidence")],
            ["--target", "2", "--limit", "3"],
        )
        self.assertEqual(status, 2)
        self.assertEqual(report["shortfall"], 1)
        self.assertFalse(report["target_reached"])
        self.assertEqual(text, ["example/one"])
        self.assertEqual(len(selected["results"]), 1)

    def test_canonical_duplicates_do_not_count_toward_target(self):
        status, report, _, text, _, calls = self.run_discovery_batch(
            ["old/name", "new/name", "other/name"],
            [self.screening_result("new/name"), self.screening_result("New/Name"),
             self.screening_result("other/name")],
            ["--target", "2"],
        )
        self.assertEqual(status, 0)
        self.assertEqual(calls, 3)
        self.assertEqual(report["eligible_count"], 2)
        self.assertEqual(text, ["new/name", "other/name"])

    def test_interruption_preserves_completed_eligible_repositories(self):
        status, report, selected, text, _, _ = self.run_discovery_batch(
            ["example/one", "example/two"],
            [self.screening_result("example/one"), KeyboardInterrupt()],
            ["--target", "2"],
        )
        self.assertEqual(status, 130)
        self.assertFalse(report["run_complete"])
        self.assertFalse(selected["run_complete"])
        self.assertEqual(text, ["example/one"])

    def test_api_errors_never_enter_eligible_exports_or_stop_later_candidates(self):
        status, report, selected, text, _, calls = self.run_discovery_batch(
            ["example/broken", "example/good"],
            [requests.HTTPError("failed page"), self.screening_result("example/good")],
            ["--target", "1"],
        )
        self.assertEqual(status, 1)
        self.assertEqual(calls, 2)
        self.assertTrue(report["target_reached"])
        self.assertFalse(report["run_complete"])
        self.assertEqual(report["results"][0]["status"], "error")
        self.assertEqual(text, ["example/good"])
        self.assertEqual(len(selected["results"]), 1)

    def test_later_search_page_failure_preserves_eligible_export(self):
        def candidates():
            yield "example/good"
            raise requests.HTTPError("search page failed")

        status, report, selected, text, _, _ = self.run_discovery_batch(
            candidates(), [self.screening_result("example/good")],
            ["--target", "2"],
        )
        self.assertEqual(status, 1)
        self.assertFalse(report["run_complete"])
        self.assertIn("discovery_error", report)
        self.assertEqual(text, ["example/good"])
        self.assertEqual(selected["shortfall"], 1)

    def test_invalid_target_or_candidate_budget_fails_before_network(self):
        with patch("github_screening.GitHub") as github, \
                contextlib.redirect_stderr(io.StringIO()):
            for args in (["--target", "0"], ["--target", "201", "--limit", "200"]):
                with self.assertRaises(SystemExit) as result:
                    main(args)
                self.assertEqual(result.exception.code, 2)
            github.assert_not_called()

    def test_raw_pages_saved_and_rate_limit_retried(self):
        limited = Mock(status_code=429, headers={"Retry-After": "1"})
        success = Mock(status_code=200, links={"next": {"url": "next"}})
        success.json.return_value = {"items": []}
        session = Mock()
        session.get.side_effect = [limited, success]
        with tempfile.TemporaryDirectory() as directory, patch("github_screening.time.sleep") as sleep:
            client = GitHub("test-token", directory, session)
            self.assertEqual(client.get("url", {}, "repo/page.json"),
                             ({"items": []}, "next"))
            self.assertEqual(json.loads((Path(directory) / "repo" / "page.json").read_text()),
                             {"items": []})
            sleep.assert_called_once()
            self.assertEqual(client.calls, 2)

    def test_cli_persists_errors_and_continues_batch(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.dict("os.environ", {"GITHUB_TOKEN": "test-token"}), \
                patch("github_screening.GitHub") as github, \
                contextlib.redirect_stdout(io.StringIO()):
            github.return_value.calls = 3
            github.return_value.get.side_effect = [
                requests.HTTPError("unavailable"), (repository(), None),
                (feature_commits(), None), ([], None),
            ]
            status = main(["--repo", "bad/repo", "--repo", "example/project",
                           "--output", directory, "--transport", "rest"])
            report = json.loads((Path(directory) / "report.json").read_text())
            self.assertEqual(status, 1)
            self.assertFalse(report["run_complete"])
            self.assertEqual([r["status"] for r in report["results"]],
                             ["error", "insufficient_evidence"])
            self.assertNotIn("test-token", json.dumps(report))

    def test_cli_persists_eligible_report_without_health_label(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.dict("os.environ", {"GITHUB_TOKEN": "test-token"}), \
                patch("github_screening.GitHub") as github, \
                contextlib.redirect_stdout(io.StringIO()):
            github.return_value.calls = 2
            github.return_value.get.side_effect = [
                (repository(), None), (feature_commits(), None),
                ([item(n) for n in range(1, 6)], None),
            ]
            self.assertEqual(main(["--repo", "example/project", "--output", directory,
                                   "--transport", "rest"]), 0)
            report = json.loads((Path(directory) / "report.json").read_text())
            self.assertTrue(report["run_complete"])
            self.assertEqual(report["feature_window_months"], 12)
            self.assertEqual(report["label_window_months"], 8)
            self.assertEqual(report["outcome_end"], "2025-07-01T00:00:00+00:00")
            self.assertEqual(report["outcome_arrivals_end_exclusive"],
                             "2025-04-01T00:00:00+00:00")
            result = report["results"][0]
            self.assertEqual(result["status"], "eligible")
            self.assertEqual(result["eligible_requests"], 5)
            self.assertNotIn("maintenance_neglected", result)

    def test_cli_records_six_month_horizon(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.dict("os.environ", {"GITHUB_TOKEN": "test-token"}), \
                patch("github_screening.GitHub") as github, \
                contextlib.redirect_stdout(io.StringIO()):
            github.return_value.calls = 2
            github.return_value.get.side_effect = [
                (repository(), None), (feature_commits(), None),
                ([item(n) for n in range(1, 6)], None),
            ]
            self.assertEqual(main(["--repo", "example/project", "--outcome-months", "6",
                                   "--output", directory, "--transport", "rest"]), 0)
            report = json.loads((Path(directory) / "report.json").read_text())
            self.assertEqual(report["label_window_months"], 6)
            self.assertEqual(report["outcome_end"], "2025-05-01T00:00:00+00:00")

    def test_cli_prefers_graphql_and_saves_pages_for_the_collector(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.dict("os.environ", {"GITHUB_TOKEN": "test-token"}), \
                patch("github_screening.GitHub") as rest, \
                patch("github_graphql_screening.GraphQLScreeningClient") as graphql, \
                contextlib.redirect_stdout(io.StringIO()):
            output = Path(directory)
            rest.return_value.raw_dir = output
            rest.return_value.calls = 0
            client = graphql.return_value
            client.calls = 4
            client.graphql_points = 5
            client.repository.return_value = repository()
            client.feature_activity.return_value = {
                "feature_human_commits": 31, "feature_human_contributors": 2,
                "feature_commit_history_complete": True,
            }
            client.outcome_requests.return_value = {n: item(n) for n in range(1, 6)}
            self.assertEqual(main(["--repo", "example/project", "--output", directory]), 0)
            rest.return_value.get.assert_not_called()
            report = json.loads((output / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["eligibility_transport"], "graphql")
            self.assertEqual(report["rest_calls"], 0)
            self.assertEqual(report["graphql_points"], 5)
            self.assertEqual(report["api_calls"], 4)
            self.assertEqual(report["results"][0]["eligible_requests"], 5)
            cached = output / "example__project"
            self.assertTrue((cached / "repo.json").is_file())
            self.assertEqual(len(json.loads((cached / "issues_1.json").read_text(encoding="utf-8"))), 5)

    def test_cli_rejects_reusing_output_with_existing_report(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.dict("os.environ", {"GITHUB_TOKEN": "test-token"}), \
                patch("github_screening.GitHub") as github, \
                contextlib.redirect_stderr(io.StringIO()):
            (Path(directory) / "report.json").write_text("{}", encoding="utf-8")
            with self.assertRaises(SystemExit) as result:
                main(["--repo", "example/project", "--output", directory])
            self.assertEqual(result.exception.code, 2)
            github.assert_not_called()

    def test_cli_rejects_mixed_plan_horizon_or_midmonth_cutoff_before_network(self):
        with patch("github_screening.GitHub") as github, \
                contextlib.redirect_stderr(io.StringIO()):
            for arguments in (["--outcome-months", "7"], ["--cutoff", "2024-11-02"]):
                with self.assertRaises(SystemExit) as result:
                    main(arguments)
                self.assertEqual(result.exception.code, 2)
            github.assert_not_called()

    def test_missing_token_exits_without_network(self):
        with patch.dict("os.environ", {}, clear=True), \
                patch("github_screening.dotenv_values", return_value={}), \
                patch("github_screening.GitHub") as github, \
                contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as exit_context:
                main([])
            self.assertEqual(exit_context.exception.code, 2)
            github.assert_not_called()

    def test_environment_token_takes_precedence_without_reading_files(self):
        with patch.dict("os.environ", {"GITHUB_TOKEN": " environment-token "}), \
                patch("github_screening.dotenv_values") as values:
            self.assertEqual(github_token(), "environment-token")
            values.assert_not_called()

    def test_dotenv_lookup_precedence_and_no_environment_mutation(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.dict("os.environ", {}, clear=True):
            root = Path(directory)
            script_dir = root / "test"
            script_dir.mkdir()
            (root / ".env").write_text(
                'GITHUB_TOKEN="root-token"\nUNRELATED_SETTING=unused\n',
                encoding="utf-8-sig",
            )
            (script_dir / ".env").write_text("GITHUB_TOKEN=test-token\n", encoding="utf-8")
            with patch("github_screening.__file__", str(script_dir / "github_screening.py")):
                self.assertEqual(github_token(), "root-token")
                (root / ".env").write_text("GITHUB_TOKEN=\n", encoding="utf-8")
                self.assertEqual(github_token(), "test-token")
                self.assertNotIn("GITHUB_TOKEN", os.environ)
                self.assertNotIn("UNRELATED_SETTING", os.environ)


if __name__ == "__main__":
    unittest.main()
