"""Validate Supabase study data and persist an unimputed training snapshot."""

import argparse
from collections import Counter
import csv
from datetime import date, datetime, timezone
import math
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from github_collection import load_selection, read_json, replace_file, write_json
from supabase_loader import connect


PREDICTORS = sorted("""
active_contributors_90d active_reviewers aged_open_issue_fraction aged_open_issues
aged_open_pr_fraction aged_open_prs bf80 contributor_retention_90d
days_since_last_commit earlier_contributors_90d human_commits human_contributors
issue_backlog_growth issue_closure_fraction issue_closure_median_days
issue_no_response_30d_fraction issue_response_sample issues_closed issues_opened
issues_unanswered_30d issues_unresolved open_issue_age_median_days open_issues
open_prs pr_backlog_growth pr_merge_fraction pr_merge_median_days
pr_no_response_30d_fraction pr_no_review_30d_fraction pr_response_sample prs_merged
prs_opened prs_unanswered_30d prs_unresolved prs_unreviewed_30d repo_age_days
retained_contributors_90d reviewer_concentration_80 reviewer_pr_pairs
top_contributor_share top_reviewer_share
""".split())
RATIOS = {
    "contributor_retention_90d": ("retained_contributors_90d", "earlier_contributors_90d"),
    "issue_closure_fraction": ("issues_closed", "issues_opened"),
    "issue_no_response_30d_fraction": ("issues_unanswered_30d", "issue_response_sample"),
    "aged_open_issue_fraction": ("aged_open_issues", "open_issues"),
    "pr_merge_fraction": ("prs_merged", "prs_opened"),
    "pr_no_response_30d_fraction": ("prs_unanswered_30d", "pr_response_sample"),
    "pr_no_review_30d_fraction": ("prs_unreviewed_30d", "pr_response_sample"),
    "aged_open_pr_fraction": ("aged_open_prs", "open_prs"),
}
FRACTIONS = set(RATIOS) | {"top_contributor_share", "top_reviewer_share"}
DURATIONS = {
    "days_since_last_commit", "repo_age_days", "issue_closure_median_days",
    "pr_merge_median_days", "open_issue_age_median_days",
}
SIGNED = {"issue_backlog_growth", "pr_backlog_growth"}
COUNTS = set(PREDICTORS) - FRACTIONS - DURATIONS
METADATA = ["repo_id", "full_name", "t0", "feature_window_months", "label_window_months"]


def validate_metrics(metrics):
    if not isinstance(metrics, dict) or set(metrics) != set(PREDICTORS):
        raise ValueError("Unexpected predictor keys; refuse missing or extra/leaky columns")
    for key, value in metrics.items():
        if value is None:
            if key in COUNTS - {"bf80", "reviewer_concentration_80"} or key in {
                "repo_age_days", "days_since_last_commit",
            }:
                raise ValueError(f"Missing required count/duration: {key}")
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"Nonfinite or nonnumeric metric: {key}")
        if key not in SIGNED and value < 0:
            raise ValueError(f"Negative metric: {key}")
        if key in COUNTS and int(value) != value:
            raise ValueError(f"Noninteger count: {key}")
        if key in FRACTIONS and not 0 <= value <= 1:
            raise ValueError(f"Fraction outside [0,1]: {key}")
    for key, (numerator, denominator) in RATIOS.items():
        n, d = metrics[numerator], metrics[denominator]
        if n > d or (d == 0 and metrics[key] is not None):
            raise ValueError(f"Invalid numerator, denominator or undefined ratio: {key}")
        if d and (metrics[key] is None or not math.isclose(metrics[key], n / d, abs_tol=1e-6)):
            raise ValueError(f"Ratio does not match counts: {key}")
    for child, parent in (
        ("active_contributors_90d", "human_contributors"),
        ("earlier_contributors_90d", "human_contributors"),
        ("retained_contributors_90d", "active_contributors_90d"),
        ("human_contributors", "human_commits"),
        ("issue_response_sample", "issues_opened"),
        ("pr_response_sample", "prs_opened"),
        ("prs_unresolved", "prs_opened"),
        ("active_reviewers", "reviewer_pr_pairs"),
    ):
        if metrics[child] > metrics[parent]:
            raise ValueError(f"Inconsistent counts: {child} > {parent}")
    if metrics["issues_closed"] + metrics["issues_unresolved"] != metrics["issues_opened"]:
        raise ValueError("Issue closed/unresolved counts do not sum to opened")
    if metrics["human_commits"] < 30 or metrics["human_contributors"] < 1:
        raise ValueError("Feature activity below screening minimum")
    for concentration, population, share in (
        ("bf80", "human_contributors", "top_contributor_share"),
        ("reviewer_concentration_80", "active_reviewers", "top_reviewer_share"),
    ):
        n, k, fraction = metrics[population], metrics[concentration], metrics[share]
        if n == 0:
            if k is not None or fraction is not None:
                raise ValueError(f"Expected undefined concentration/share: {population}")
        elif k is None or not 1 <= k <= n or fraction is None or fraction <= 0:
            raise ValueError(f"Invalid concentration/share: {population}")


def clean_rows(rows, selection, threshold_percent=80):
    training, audit, seen = [], [], set()
    for row in sorted(rows, key=lambda r: r["repo_id"]):
        rid = row["repo_id"]
        if rid in seen or rid not in selection:
            raise ValueError(f"Duplicate or unexpected repository ID: {rid}")
        seen.add(rid)
        name, cohort = selection[rid]
        if row["full_name"] != name:
            raise ValueError(f"Repository name mismatch: {rid}")
        if row["feature_t0"] != date(2024, 11, 1) or row["outcome_t0"] != date(2024, 11, 1):
            raise ValueError(f"Unexpected or missing cutoff: {rid}")
        if row["feature_window_months"] != 12 or row["label_window_months"] != 8:
            raise ValueError(f"Unexpected study windows: {rid}")
        if row["feature_coverage"] is not True or row["outcome_coverage"] is not True:
            raise ValueError(f"Incomplete coverage: {rid}")
        if row["definition_version"] != "metrics-plan-v1" or row["target_definition"] != "maintenance-neglect-v1":
            raise ValueError(f"Unexpected measurement definition: {rid}")
        if row["feature_method"] != "latest_closure_approximation" or row["outcome_method"] != row["feature_method"]:
            raise ValueError(f"Unexpected or inconsistent historical status method: {rid}")
        metrics = row["metrics"]
        validate_metrics(metrics)
        ei, ni, ep, np = (row[k] for k in (
            "eligible_issues", "neglected_issues", "eligible_prs", "neglected_prs",
        ))
        if any(type(n) is not int or n < 0 for n in (ei, ni, ep, np)) or ni > ei or np > ep:
            raise ValueError(f"Invalid outcome counts: {rid}")
        total, neglected = ei + ep, ni + np
        if total < 5:
            raise ValueError(f"Insufficient outcome evidence: {rid}")
        if not isinstance(row["neglected_rate"], (int, float)) or not math.isclose(
            row["neglected_rate"], neglected / total, abs_tol=1e-6,
        ):
            raise ValueError(f"Outcome rate mismatch: {rid}")
        stored_label = neglected * 100 >= total * 80
        if row["maintenance_neglected"] is not stored_label:
            raise ValueError(f"Stored 80% label mismatch: {rid}")
        label = neglected * 100 >= total * threshold_percent
        if cohort == "outcome_selected_enrichment" and neglected * 100 < total * 70:
            raise ValueError(f"Enrichment threshold mismatch: {rid}")
        record = dict(zip(METADATA, (rid, name, "2024-11-01", 12, 8)))
        record.update(metrics)
        record["maintenance_neglected"] = int(label)
        training.append(record)
        audit.append({
            "repo_id": rid, "full_name": name, "sample_cohort": cohort,
            "eligible_issues": ei, "neglected_issues": ni,
            "eligible_prs": ep, "neglected_prs": np,
            "total_eligible_requests": total, "total_neglected_requests": neglected,
            "neglected_rate": neglected / total, "maintenance_neglected": int(label),
            "stored_maintenance_neglected_80": int(stored_label),
            "neglected_at_70_percent": int(neglected * 100 >= total * 70),
            "low_evidence_fewer_than_10": int(total < 10),
            "missing_feature_count": sum(v is None for v in metrics.values()),
            "historical_status_method": row["outcome_method"],
        })
    if seen != set(selection):
        raise ValueError("Selected repositories are missing from the database results")
    return training, audit


def write_csv(path, fields, rows):
    temporary = path.with_suffix(".csv.tmp")
    with temporary.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    replace_file(temporary, path)


def cleaning_manifest(rows, audit, threshold_percent=80):
    missing = {key: sum(row[key] is None for row in rows) for key in PREDICTORS}
    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "Supabase ghph; consistent read-only transaction",
        "database_writes": False, "rows": len(rows),
        "predictor_columns": PREDICTORS, "target_column": "maintenance_neglected",
        "non_predictor_columns": METADATA,
        "target_definition": (
            "maintenance-neglect-v1" if threshold_percent == 80
            else f"maintenance-neglect-{threshold_percent}-percent-export-v1"
        ),
        "source_target_definition": "maintenance-neglect-v1",
        "source_target_threshold_percent": 80,
        "target_threshold_percent": threshold_percent, "minimum_outcome_requests": 5,
        "cutoff": "2024-11-01", "feature_window_months": 12, "label_window_months": 8,
        "positive_labels": sum(row["maintenance_neglected"] for row in rows),
        "positive_at_70_percent": sum(row["neglected_at_70_percent"] for row in audit),
        "sample_cohorts": dict(Counter(row["sample_cohort"] for row in audit)),
        "rows_with_missing_features": sum(row["missing_feature_count"] > 0 for row in audit),
        "missing_feature_cells": sum(missing.values()), "missing_by_predictor": missing,
        "validation": [
            "Exact selected ID set, unique repo rows and matching names",
            "Complete feature/outcome coverage and matching dates/definition versions",
            "Fixed numeric predictor allowlist, finite values, count/ratio consistency",
            f"Stored 80% labels verified; export labels recalculated at >= {threshold_percent}%",
            "Enrichment membership and inclusive 70% selection verified",
        ],
        "cleaning": [
            "Flatten stored validated feature JSON to numeric columns",
            "Normalize binary target to 0/1 and sort by numeric repo_id",
            "Preserve undefined features as blank, never zero-impute or discard valid rows",
            "Exclude current snapshot metadata and future outcomes from predictor columns",
            "Keep outcome evidence and sample provenance in a separate audit",
        ],
        "upstream_cleaning": [
            "SQL human_identities excludes bots and unverified unknown identities",
            "Only explicit canonical identity links are combined; no guessed aliases",
            "Merge commits excluded; event timestamps filtered before t0 for predictors",
        ],
        "limitations": [
            "Historical closures/reopenings use latest_closure_approximation",
            "Outcome-selected enrichment is biased; not an unbiased evaluation set or prevalence estimate",
            "Fit imputers/scalers on training repositories only, after splitting",
            "No outlier trimming, database relabeling, guessed identity merges or model training",
            "Only listed predictor_columns are model inputs; repo_id is a join key, not a feature",
        ],
    }
    return manifest


def export_cleaned(output, rows, audit, threshold_percent=80):
    output.mkdir(parents=True, exist_ok=True)
    write_csv(output / "ghph_cleaned.csv", [*METADATA, *PREDICTORS, "maintenance_neglected"], rows)
    write_csv(output / "features.csv", ["repo_id", *PREDICTORS], rows)
    write_csv(output / "labels.csv", ["repo_id", "maintenance_neglected"], rows)
    write_csv(output / "ghph_outcome_audit.csv", list(audit[0]), audit)
    manifest = cleaning_manifest(rows, audit, threshold_percent)
    write_json(output / "cleaning_manifest.json", manifest)
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screening-dir", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, help="Optional offline CSV export directory")
    parser.add_argument("--csv-only", action="store_true", help="Export without persisting to Supabase")
    parser.add_argument("--dataset-output", type=Path, help="Write the persisted dataset ID as JSON")
    parser.add_argument(
        "--threshold-percent", type=int, choices=(70, 80), default=70,
        help="Export label threshold only; stored database labels remain at 80%%",
    )
    args = parser.parse_args(argv)
    if args.csv_only and (args.output is None or args.dataset_output is not None):
        parser.error("--csv-only requires --output and cannot use --dataset-output")
    selection = {}
    for folder in args.screening_dir:
        report = load_selection(folder)
        if (
            report["cutoff"][:10] != "2024-11-01"
            or report["feature_window_months"] != 12 or report["label_window_months"] != 8
        ):
            raise ValueError("Selections must use the November 2024, 12+8-month study")
        enrichment = report.get("sample_design") == "outcome_selected_enrichment"
        for row in report["results"]:
            metadata = read_json(folder / row["repository"].replace("/", "__") / "repo.json")
            rid = metadata["id"]
            if metadata["full_name"] != row["repository"] or row.get("repo_id", rid) != rid:
                raise ValueError("Selected repository identity differs from cached metadata")
            if rid in selection:
                raise ValueError("Overlapping selections; do not silently deduplicate cohorts")
            if enrichment and row.get("manual_type_review", {}).get("decision") != "approved":
                raise ValueError("Enrichment selections require completed type reviews")
            selection[rid] = (
                row["repository"], "outcome_selected_enrichment" if enrichment else "original",
            )
    if not selection:
        raise ValueError("Empty selection")
    try:
        with connect() as connection:
            connection.commit()
            connection.execute("begin transaction isolation level repeatable read read only")
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute("""
                    select r.repo_id,r.full_name,f.t0 as feature_t0,o.t0 as outcome_t0,
                           f.feature_window_months,o.label_window_months,
                           f.coverage_complete as feature_coverage,
                           o.coverage_complete as outcome_coverage,
                           f.definition_version,o.target_definition,
                           f.historical_status_method as feature_method,
                           o.historical_status_method as outcome_method,f.metrics,
                           o.eligible_issues,o.neglected_issues,o.eligible_prs,o.neglected_prs,
                           o.neglected_rate,o.maintenance_neglected
                    from ghph.repos r
                    left join ghph.study_features f on f.repo_id=r.repo_id
                        and f.t0='2024-11-01' and f.feature_window_months=12
                    left join ghph.maintenance_outcomes o on o.repo_id=r.repo_id
                        and o.t0='2024-11-01' and o.label_window_months=8
                    where r.repo_id=any(%s)
                """, (list(selection),))
                rows, audit = clean_rows(cursor.fetchall(), selection, args.threshold_percent)
    except psycopg.Error as error:
        raise RuntimeError(
            f"Database export failed: {type(error).__name__} SQLSTATE={error.sqlstate}",
        ) from None
    manifest = cleaning_manifest(rows, audit, args.threshold_percent)
    dataset_id = None
    if not args.csv_only:
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from ml.warehouse import publish_dataset
        dataset_id = publish_dataset(rows, audit, manifest)
    if args.output is not None:
        export_cleaned(args.output, rows, audit, args.threshold_percent)
    if args.dataset_output:
        write_json(args.dataset_output, {"dataset_id": dataset_id})
    print(
        f"Validated {manifest['rows']} rows, {len(PREDICTORS)} predictors, "
        f"{manifest['positive_labels']} positive {args.threshold_percent}% labels; "
        f"{manifest['rows_with_missing_features']} rows retain undefined features. "
        f"Dataset: {dataset_id or 'offline CSV export'}",
    )


if __name__ == "__main__":
    main()
