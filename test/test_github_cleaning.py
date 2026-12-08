from copy import deepcopy
from datetime import date
import csv
from pathlib import Path
import tempfile
import unittest

from github_cleaning import (
    COUNTS, PREDICTORS, clean_rows, export_cleaned,
)


def source_row():
    metrics = {key: 0 if key in COUNTS else None for key in PREDICTORS}
    metrics.update(
        human_commits=30, human_contributors=1, bf80=1,
        top_contributor_share=1, days_since_last_commit=2, repo_age_days=400,
        reviewer_concentration_80=None,
    )
    return {
        "repo_id": 1, "full_name": "owner/project",
        "feature_t0": date(2024, 11, 1), "outcome_t0": date(2024, 11, 1),
        "feature_window_months": 12, "label_window_months": 8,
        "feature_coverage": True, "outcome_coverage": True,
        "definition_version": "metrics-plan-v1", "target_definition": "maintenance-neglect-v1",
        "feature_method": "latest_closure_approximation",
        "outcome_method": "latest_closure_approximation", "metrics": metrics,
        "eligible_issues": 5, "neglected_issues": 4,
        "eligible_prs": 0, "neglected_prs": 0,
        "neglected_rate": 0.8, "maintenance_neglected": True,
    }


SELECTION = {1: ("owner/project", "original")}


class CleaningTests(unittest.TestCase):
    def test_70_percent_export_recalculates_target_without_changing_stored_label(self):
        for neglected, expected in ((69, 0), (70, 1), (79, 1), (80, 1)):
            with self.subTest(neglected=neglected):
                row = source_row()
                row.update(eligible_issues=100, neglected_issues=neglected,
                           neglected_rate=neglected / 100, maintenance_neglected=neglected >= 80)
                rows, audit = clean_rows([row], SELECTION, threshold_percent=70)
                self.assertEqual(rows[0]["maintenance_neglected"], expected)
                self.assertEqual(audit[0]["maintenance_neglected"], expected)
                self.assertEqual(audit[0]["stored_maintenance_neglected_80"], int(neglected >= 80))
                with tempfile.TemporaryDirectory() as folder:
                    manifest = export_cleaned(Path(folder), rows, audit, threshold_percent=70)
                    self.assertEqual(manifest["target_threshold_percent"], 70)
                    self.assertEqual(manifest["source_target_threshold_percent"], 80)
                    self.assertEqual(manifest["positive_labels"], expected)
                row["maintenance_neglected"] = not row["maintenance_neglected"]
                with self.assertRaisesRegex(ValueError, "Stored 80%"):
                    clean_rows([row], SELECTION, threshold_percent=70)

    def test_exact_thresholds_and_separate_audit(self):
        for neglected, label in ((7, False), (8, True)):
            row = source_row()
            row.update(eligible_issues=10, neglected_issues=neglected,
                       neglected_rate=neglected / 10, maintenance_neglected=label)
            rows, audit = clean_rows([row], {1: ("owner/project", "outcome_selected_enrichment")})
            self.assertEqual(rows[0]["maintenance_neglected"], int(label))
            self.assertEqual(audit[0]["neglected_at_70_percent"], 1)
            self.assertNotIn("neglected_rate", rows[0])
            self.assertNotIn("sample_cohort", rows[0])

    def test_preserves_nulls_zero_counts_and_signed_growth_in_csv(self):
        row = source_row()
        row["metrics"]["issue_backlog_growth"] = -3
        rows, audit = clean_rows([row], SELECTION)
        with tempfile.TemporaryDirectory() as folder:
            manifest = export_cleaned(Path(folder), rows, audit)
            with (Path(folder) / "ghph_cleaned.csv").open(newline="", encoding="utf-8") as stream:
                saved = list(csv.DictReader(stream))[0]
            self.assertEqual(saved["issue_closure_fraction"], "")
            self.assertEqual(saved["issues_opened"], "0")
            self.assertEqual(saved["issue_backlog_growth"], "-3")
            self.assertEqual(saved["maintenance_neglected"], "1")
            self.assertEqual(manifest["rows_with_missing_features"], 1)

    def test_rejects_duplicate_missing_and_unmatched_repositories(self):
        for rows, selection in (
            ([source_row(), source_row()], SELECTION),
            ([], SELECTION),
            ([source_row()], {2: ("other/project", "original")}),
        ):
            with self.subTest(rows=len(rows), selection=selection):
                with self.assertRaises(ValueError):
                    clean_rows(rows, selection)

    def test_rejects_invalid_labels_coverage_and_measurement_metadata(self):
        for key, value in (
            ("maintenance_neglected", False), ("feature_coverage", False),
            ("outcome_coverage", False), ("neglected_issues", 6),
            ("neglected_rate", 0.9), ("feature_t0", date(2025, 1, 1)),
            ("label_window_months", 6), ("target_definition", "other"),
            ("feature_method", "exact"), ("full_name", "other/name"),
        ):
            with self.subTest(key=key):
                row = source_row()
                row[key] = value
                with self.assertRaises(ValueError):
                    clean_rows([row], SELECTION)

    def test_rejects_corrupt_or_leaky_metrics(self):
        for key, value in (
            ("neglected_rate", 1), ("human_commits", float("nan")),
            ("human_commits", float("inf")), ("human_commits", "30"),
            ("human_commits", True), ("human_commits", 30.5),
            ("human_commits", None), ("top_contributor_share", 1.1),
            ("issue_closure_fraction", 0), ("issues_unresolved", 1),
            ("active_contributors_90d", 2), ("reviewer_concentration_80", 1),
        ):
            with self.subTest(key=key, value=value):
                row = source_row()
                row["metrics"][key] = value
                with self.assertRaises(ValueError):
                    clean_rows([row], SELECTION)
        row = source_row()
        del row["metrics"]["human_commits"]
        with self.assertRaises(ValueError):
            clean_rows([row], SELECTION)

    def test_checks_defined_ratio_against_counts(self):
        row = source_row()
        row["metrics"].update(
            issues_opened=2, issues_closed=1, issues_unresolved=1,
            issue_closure_fraction=0.5,
        )
        clean_rows([row], SELECTION)
        bad = deepcopy(row)
        bad["metrics"]["issue_closure_fraction"] = 0.7
        with self.assertRaises(ValueError):
            clean_rows([bad], SELECTION)


if __name__ == "__main__":
    unittest.main()
