"""Offline tests for the pipeline runner. No network, database or GitHub token."""

import argparse
import json
import tempfile
import os
import unittest
from unittest import mock
from pathlib import Path

from pipeline import run


class ParseStagesTest(unittest.TestCase):
    def test_orders_stages_by_pipeline_order(self):
        self.assertEqual(run.parse_stages("abtest, train"), ["train", "abtest"])

    def test_all_skips_screening(self):
        stages = run.parse_stages("all")
        self.assertNotIn("screen", stages)
        self.assertEqual(stages[:2], ["tests", "collect"])

    def test_rejects_unknown_and_repeated(self):
        with self.assertRaises(argparse.ArgumentTypeError):
            run.parse_stages("train,deploy")
        with self.assertRaises(argparse.ArgumentTypeError):
            run.parse_stages("train,train")


class WatchlistTest(unittest.TestCase):
    def test_ignores_comments_and_blank_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "w.txt"
            path.write_text("# header\n\npallets/click  # inline\npsf/requests\n", encoding="utf-8")
            self.assertEqual(run.read_watchlist(path), ["pallets/click", "psf/requests"])

    def test_empty_watchlist_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "w.txt"
            path.write_text("# nothing\n", encoding="utf-8")
            with self.assertRaises(run.StageError):
                run.read_watchlist(path)


class SummarizeHealthTest(unittest.TestCase):
    def test_reads_scores_when_model_ran(self):
        report = {"repository": "o/r", "status": "measured",
                  "health": {"status": "below_neglect_threshold", "label": "Below"},
                  "model": {"status": "exploratory",
                            "scores": {"model_a": {"score": 0.2, "flagged": False},
                                       "model_b": {"score": 0.6, "flagged": True}}}}
        row = run.summarize_health(report)
        self.assertEqual(row["model_a_score"], 0.2)
        self.assertTrue(row["model_b_flagged"])

    def test_blank_scores_when_model_unavailable(self):
        row = run.summarize_health({"repository": "o/r", "health": {}, "model": {"status": "outside_model_scope"}})
        self.assertIsNone(row["model_a_score"])
        self.assertEqual(row["model_status"], "outside_model_scope")


@mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": ""})
class TableauOutputTest(unittest.TestCase):
    def test_database_health_publishes_reports_without_csv(self):
        report = {"repo_id": 99, "repository": "o/new", "cutoff": "2026-12-01",
                  "health": {"status": "below_neglect_threshold", "label": "Below"},
                  "model": {"status": "not_requested"}, "metrics": {"bf80": 1}}
        with tempfile.TemporaryDirectory() as folder:
            args = run.build_parser().parse_args(["--repo", "o/new"])
            runner = run.Runner(args, Path(folder))

            def call(command, *, stdout_path, attempts=1):
                stdout_path.write_text(json.dumps(report), encoding="utf-8")
                return "health"

            with mock.patch.object(runner, "call", side_effect=call), mock.patch(
                "ml.warehouse.publish_health"
            ) as publish, mock.patch.object(
                run, "comparison_rows", side_effect=AssertionError("CSV comparison used")
            ):
                _, outputs = runner.stage_health()
            publish.assert_called_once_with(Path(folder).name, [report])
            self.assertTrue(Path(outputs["summary"]).name == "summary.json")
            self.assertEqual(list(Path(folder).rglob("*.csv")), [])

    def test_new_repo_sits_next_to_study_repos(self):
        report = {"repository": "o/new", "status": "measured",
                  "health": {"status": "neglect_observed", "label": "Neglect", "eligible_requests": 9},
                  "metrics": {"bf80": 1, "issue_no_response_30d_fraction": 0.8},
                  "model": {"status": "exploratory", "scores": {"model_a": {"score": 0.7, "flagged": True}}}}
        flat = run.flatten_metrics(report)
        self.assertEqual(flat["health_eligible_requests"], 9)
        self.assertEqual(flat["bf80"], 1)
        rows = run.comparison_rows([flat], run.DEFAULT_DATA_DIR, None)
        self.assertEqual(sum(r["group"] == "Study repositories (250)" for r in rows), 250)
        new = rows[-1]
        self.assertEqual((new["group"], new["neglect"], new["model_a_score"]), ("New repository", "Neglected", 0.7))
        self.assertEqual(new["issue_no_response_30d_fraction"], 0.8)


@mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": ""})
class DryRunTest(unittest.TestCase):
    def test_dry_run_writes_manifest_without_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = run.main(["--stages", "train,abtest,health", "--runs-dir", tmp, "--dry-run"])
            self.assertEqual(code, 0)
            manifest = json.loads(next(Path(tmp).glob("*/manifest.json")).read_text(encoding="utf-8"))
            self.assertEqual(manifest["status"], "ok")
            self.assertEqual([s["stage"] for s in manifest["stages"]], ["train", "abtest", "health"])

    def test_repo_flag_overrides_watchlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            run.main(["--stages", "health", "--repo", "o/one", "--repo", "o/two", "--runs-dir", tmp, "--dry-run"])
            manifest = json.loads(next(Path(tmp).glob("*/manifest.json")).read_text(encoding="utf-8"))
            commands = manifest["stages"][0]["commands"]
            self.assertEqual(len(commands), 2)
            self.assertIn("o/one", commands[0])

    def test_stage_needing_screening_dir_fails_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = run.main(["--stages", "clean,train", "--runs-dir", tmp, "--dry-run"])
            self.assertEqual(code, 1)
            manifest = json.loads(next(Path(tmp).glob("*/manifest.json")).read_text(encoding="utf-8"))
            self.assertEqual(manifest["failed_stage"], "clean")
            self.assertEqual(len(manifest["stages"]), 1)


if __name__ == "__main__":
    unittest.main()
