"""Versioned cleaned datasets and model results in the private ghph warehouse."""

import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sys

import pandas as pd
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "test"))
from github_cleaning import PREDICTORS, clean_rows
from supabase_loader import connect

COUNTS = ("eligible_issues", "neglected_issues", "eligible_prs", "neglected_prs")


@contextmanager
def database(connection=None):
    try:
        if connection is not None:
            yield connection
        else:
            with connect() as opened:
                yield opened
    except psycopg.Error as error:
        raise RuntimeError(
            f"Warehouse operation failed: {type(error).__name__} SQLSTATE={error.sqlstate}"
        ) from None


def require_schema(connection):
    if connection.execute(
        "select to_regclass('ghph.cleaned_datasets') is not null"
    ).fetchone()[0] is not True:
        raise RuntimeError("Apply db migrations 007 and 008 using an administrator first")


def snapshot_payload(rows, audit, manifest):
    rows = [{key: float(value) if key in PREDICTORS and value is not None else value
             for key, value in row.items()} for row in rows]
    stable_manifest = {k: v for k, v in manifest.items()
                       if k not in ("generated_at", "source", "database_writes")}
    return {"manifest": stable_manifest, "rows": rows, "audit": audit}


def dataset_hash(rows, audit, manifest):
    payload = json.dumps(snapshot_payload(rows, audit, manifest), sort_keys=True,
                         separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def publish_dataset(rows, audit, manifest, connection=None):
    rows = sorted(rows, key=lambda row: row["repo_id"])
    audit = sorted(audit, key=lambda row: row["repo_id"])
    require_ids = [r["repo_id"] for r in rows]
    if not rows or len(set(require_ids)) != len(rows) or require_ids != [r["repo_id"] for r in audit]:
        raise ValueError("Cleaned rows and audit need identical, unique repository IDs")
    dataset_id = dataset_hash(rows, audit, manifest)
    manifest = {**manifest, "source": "Supabase ghph; validated immutable snapshot",
                "database_writes": True}
    with database(connection) as db, db.transaction():
        require_schema(db)
        inserted = db.execute("""
            insert into ghph.cleaned_datasets
                (dataset_id,t0,feature_window_months,label_window_months,
                 target_definition,target_threshold_percent,manifest)
            values (%s,%s,%s,%s,%s,%s,%s)
            on conflict do nothing returning dataset_id
        """, (dataset_id, manifest["cutoff"], manifest["feature_window_months"],
              manifest["label_window_months"], manifest["target_definition"],
              manifest["target_threshold_percent"], Jsonb(manifest))).fetchone()
        if inserted:
            with db.cursor() as cursor:
                cursor.executemany("""
                    insert into ghph.cleaned_repositories
                        (dataset_id,repo_id,full_name,sample_cohort,metrics,
                         eligible_issues,neglected_issues,eligible_prs,neglected_prs,
                         historical_status_method)
                    values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """, [
                    (dataset_id, row["repo_id"], row["full_name"], evidence["sample_cohort"],
                     Jsonb({key: row[key] for key in PREDICTORS}),
                     *(evidence[key] for key in COUNTS), evidence["historical_status_method"])
                    for row, evidence in zip(rows, audit)
                ])
            if manifest["target_threshold_percent"] == 70:
                # Reject unusable imports before the snapshot becomes the default for training.
                load_dataset(dataset_id, db)
    return dataset_id


def load_dataset(dataset_id=None, connection=None):
    from ml.train import validate_tables
    with database(connection) as db, db.transaction():
        require_schema(db)
        with db.cursor(row_factory=dict_row) as cursor:
            cursor.execute("""
                select * from ghph.cleaned_datasets
                where (%s::text is null or dataset_id=%s)
                  and target_threshold_percent=70
                order by created_at desc,dataset_id desc limit 1
            """, (dataset_id, dataset_id))
            dataset = cursor.fetchone()
            if dataset is None:
                raise ValueError("No matching 70% cleaned dataset; run the clean stage first")
            if dataset["target_definition"] != dataset["manifest"]["target_definition"]:
                raise ValueError("Warehouse target definition differs from its manifest")
            cursor.execute("""
                select repo_id,full_name,metrics,sample_cohort,eligible_issues,
                       neglected_issues,eligible_prs,neglected_prs,historical_status_method
                from ghph.cleaned_repositories where dataset_id=%s order by repo_id
            """, (dataset["dataset_id"],))
            stored = cursor.fetchall()
    source = []
    selection = {}
    for row in stored:
        selection[row["repo_id"]] = (row["full_name"], row["sample_cohort"])
        total = row["eligible_issues"] + row["eligible_prs"]
        neglected = row["neglected_issues"] + row["neglected_prs"]
        source.append({
            **row, "feature_t0": dataset["t0"], "outcome_t0": dataset["t0"],
            "feature_window_months": dataset["feature_window_months"],
            "label_window_months": dataset["label_window_months"],
            "feature_coverage": True, "outcome_coverage": True,
            "definition_version": "metrics-plan-v1", "target_definition": "maintenance-neglect-v1",
            "feature_method": row["historical_status_method"],
            "outcome_method": row["historical_status_method"],
            "neglected_rate": neglected / total,
            "maintenance_neglected": neglected * 100 >= total * 80,
        })
    rows, audit = clean_rows(source, selection, 70)
    if dataset_hash(rows, audit, dataset["manifest"]) != dataset["dataset_id"]:
        raise ValueError("Stored cleaned dataset does not match its content hash")
    combined = pd.DataFrame(rows).set_index("repo_id").sort_index()
    evidence = pd.DataFrame(audit).set_index("repo_id").sort_index()
    features = combined[PREDICTORS]
    labels = combined[["maintenance_neglected"]]
    validated = validate_tables(features, labels, combined, evidence, dataset["manifest"])
    return (*validated, dataset["dataset_id"])


def publish_run(manifest, assignments, predictions, connection=None):
    dataset_id = manifest["dataset_id"]
    with database(connection) as db, db.transaction():
        require_schema(db)
        db.execute("""
            insert into ghph.model_dev_runs
                (run_id,t0,feature_window_months,label_window_months,target_definition,
                 prediction_type,dataset_id,manifest)
            values (%s,%s,%s,%s,%s,'development_oof',%s,%s)
        """, (manifest["run_id"], manifest["t0"], manifest["feature_window_months"],
              manifest["label_window_months"], manifest["target_definition"], dataset_id, Jsonb(manifest)))
        with db.cursor() as cursor:
            cursor.executemany("""
                insert into ghph.model_dev_folds(run_id,repo_id,fold_id) values (%s,%s,%s)
            """, [(manifest["run_id"], int(rid), int(row["scoring_fold"]))
                  for rid, row in assignments.dropna(subset=["scoring_fold"]).iterrows()])
            cursor.executemany("""
                insert into ghph.model_dev_results
                    (run_id,model_id,decision_threshold,accuracy,precision_pos,recall_pos,
                     average_precision,roc_auc,true_negative,false_positive,false_negative,true_positive)
                values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """, [(manifest["run_id"], model, manifest["decision_threshold"],
                   *(metrics[key] for key in (
                       "accuracy", "precision", "recall", "average_precision", "roc_auc",
                       "true_negative", "false_positive", "false_negative", "true_positive")))
                  for model, metrics in manifest["development_diagnostics_at_threshold"].items()])
            cursor.executemany("""
                insert into ghph.model_dev_scores(run_id,model_id,repo_id,score) values (%s,%s,%s,%s)
            """, [(row.run_id, row.model_id, int(row.repo_id), float(row.score_class_1))
                  for row in predictions.itertuples()])


def load_run(run_id=None, connection=None):
    with database(connection) as db, db.transaction():
        require_schema(db)
        result = db.execute("""
            select run_id,dataset_id from ghph.model_dev_runs
            where dataset_id is not null and (%s::text is null or run_id=%s)
            order by created_at desc,run_id desc limit 1
        """, (run_id, run_id)).fetchone()
        if result is None:
            raise ValueError("No matching warehouse model run; train first")
        with db.cursor(row_factory=dict_row) as cursor:
            cursor.execute("""
                select s.repo_id,s.model_id,s.score as score_class_1
                from ghph.model_dev_scores s where s.run_id=%s order by s.repo_id,s.model_id
            """, (result[0],))
            predictions = pd.DataFrame(cursor.fetchall())
    _, labels, _, dataset_id = load_dataset(result[1], connection)
    return predictions, labels, result[0], dataset_id


def publish_health(run_id, reports, connection=None):
    with database(connection) as db, db.transaction():
        require_schema(db)
        with db.cursor() as cursor:
            cursor.executemany("""
                insert into ghph.health_reports(check_id,repo_id,full_name,cutoff,model_run_id,report)
                values (%s,%s,%s,%s,%s,%s)
            """, [(f"{run_id}:{r['repo_id']}", r["repo_id"], r["repository"], r["cutoff"],
                   r.get("model", {}).get("run_id"), Jsonb(r)) for r in reports])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--import-export", type=Path,
                        help="One-time import of a validated legacy 70%% export")
    parser.add_argument("--migrate", action="store_true", help="Apply missing 007/008 with the admin login")
    args = parser.parse_args()
    if args.migrate:
        try:
            with connect(admin=True) as db:
                for number, table in (("007", "model_dev_runs"), ("008", "cleaned_datasets")):
                    if db.execute("select to_regclass(%s) is null", (f"ghph.{table}",)).fetchone()[0]:
                        db.commit()
                        file = next((ROOT / "db" / "migrations").glob(f"{number}_*.sql"))
                        db.execute(file.read_text(encoding="utf-8"))
                        db.commit()
                        print(f"Applied migration {number}")
        except psycopg.Error as error:
            raise RuntimeError(f"Migration failed: {type(error).__name__} SQLSTATE={error.sqlstate}") from None
        if args.import_export is None:
            return
    if args.import_export is None:
        parser.error("--import-export or --migrate is required")
    from ml.train import INPUT_FILES, load_export, read_table
    load_export(args.import_export)
    rows = read_table(args.import_export / "ghph_cleaned.csv").reset_index().astype(object)
    audit = read_table(args.import_export / "ghph_outcome_audit.csv").reset_index().astype(object)
    rows = rows.where(pd.notna(rows), None).to_dict("records")
    audit = audit.where(pd.notna(audit), None).to_dict("records")
    manifest = json.loads((args.import_export / INPUT_FILES[-1]).read_text(encoding="utf-8"))
    print(f"Stored cleaned dataset {publish_dataset(rows, audit, manifest)}")


if __name__ == "__main__":
    main()
