"""Fit repository health models from a versioned Supabase dataset."""

import argparse
import hashlib
import json
import platform
import sys
import tempfile
import warnings
from importlib.metadata import version
from pathlib import Path
from uuid import uuid4

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.dummy import DummyClassifier
from sklearn.exceptions import ConvergenceWarning
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, confusion_matrix, roc_auc_score
from sklearn.model_selection import StratifiedKFold
from sklearn.pipeline import Pipeline, make_pipeline
from sklearn.preprocessing import StandardScaler


ML_DIR = Path(__file__).resolve().parent
DATA_DIR = ML_DIR.parent / "analyst_cleaned_250"
TARGET = "maintenance_neglected"
COHORT = "sample_cohort"
ORIGINAL = "original"
ENRICHMENT = "outcome_selected_enrichment"
TARGET_VERSION = "maintenance-neglect-70-percent-export-v1"
STUDY = {"t0": "2024-11-01", "feature_window_months": 12, "label_window_months": 8}
SEED = 42
FOLDS = 4
DECISION_THRESHOLD = 0.5
INPUT_FILES = (
    "features.csv", "labels.csv", "ghph_cleaned.csv", "ghph_outcome_audit.csv",
    "cleaning_manifest.json",
)
BASELINE = (
    "repo_age_days", "human_commits", "human_contributors", "days_since_last_commit",
    "open_issues", "issue_no_response_30d_fraction",
)
ENHANCED = BASELINE + (
    "bf80", "top_contributor_share", "contributor_retention_90d",
    "reviewer_concentration_80", "top_reviewer_share",
)
FEATURES = {"dummy": (), "model_a": BASELINE, "model_b": ENHANCED}
LOGISTIC_SETTINGS = {"penalty": "l2", "C": 1.0, "solver": "lbfgs", "max_iter": 1000}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_table(path):
    table = pd.read_csv(path, dtype={"repo_id": "int64"}, keep_default_na=False,
                        na_values=[""], float_precision="round_trip")
    require(table["repo_id"].is_unique and table["repo_id"].gt(0).all(),
            f"{path.name} needs unique positive repo_id values")
    return table.set_index("repo_id").sort_index()


def load_export(data_dir):
    features, labels, combined, audit = (read_table(data_dir / name) for name in INPUT_FILES[:4])
    manifest = json.loads((data_dir / INPUT_FILES[-1]).read_text(encoding="utf-8"))
    return validate_tables(features, labels, combined, audit, manifest)


def validate_tables(features, labels, combined, audit, manifest):
    require(all(features.index.equals(table.index) for table in (labels, combined, audit)),
            "Repository IDs must match across all four CSVs")
    require(manifest["target_definition"] == TARGET_VERSION
            and manifest["target_column"] == TARGET
            and manifest["target_threshold_percent"] == 70
            and manifest["source_target_threshold_percent"] == 80
            and manifest["minimum_outcome_requests"] == 5,
            "Unexpected target definition in cleaning_manifest.json")
    require(manifest["cutoff"] == STUDY["t0"] and all(
        manifest[key] == value for key, value in STUDY.items() if key != "t0"
    ), "Unexpected study window in cleaning_manifest.json")
    require(list(features.columns) == manifest["predictor_columns"]
            and set(ENHANCED).issubset(features.columns), "Unexpected predictor columns")
    require(list(labels.columns) == [TARGET] and labels[TARGET].isin([0, 1]).all(),
            "labels.csv must contain only the binary maintenance_neglected target and repo_id")
    require(all(combined[key].eq(value).all() for key, value in STUDY.items()),
            "Unexpected cutoff or window in ghph_cleaned.csv")
    require(combined["full_name"].equals(audit["full_name"]), "Repository names disagree")

    features = features.apply(pd.to_numeric).astype(float)
    require(not np.isinf(features.to_numpy()).any(), "Predictors must be finite or blank")
    fractions = [name for name in features if name.endswith(("_fraction", "_share"))]
    fractions.append("contributor_retention_90d")
    # Blank rates are allowed. pandas 3 keeps blanks when stacking, so check cells directly.
    rates = features[fractions]
    require((rates.isna() | (rates.ge(0) & rates.le(1))).all().all(),
            "Predictor shares and fractions must be between zero and one")
    require(features.equals(combined[features.columns].astype(float)), "Feature CSV values disagree")
    require(features.isna().sum(axis=1).eq(audit["missing_feature_count"]).all(),
            "Feature blanks disagree with the outcome audit")

    count_fields = ["eligible_issues", "eligible_prs", "neglected_issues", "neglected_prs"]
    counts = audit[count_fields].apply(pd.to_numeric)
    require(all(pd.api.types.is_integer_dtype(counts[name]) for name in counts)
            and counts.ge(0).all().all()
            and counts["neglected_issues"].le(counts["eligible_issues"]).all()
            and counts["neglected_prs"].le(counts["eligible_prs"]).all(), "Invalid audit request counts")
    eligible = counts["eligible_issues"] + counts["eligible_prs"]
    neglected = counts["neglected_issues"] + counts["neglected_prs"]
    require(eligible.ge(5).all() and eligible.eq(audit["total_eligible_requests"]).all()
            and neglected.eq(audit["total_neglected_requests"]).all(), "Invalid audit request totals")
    target_70 = (100 * neglected >= 70 * eligible).astype(int)
    target_80 = (100 * neglected >= 80 * eligible).astype(int)
    require(all(table[column].eq(target_70).all() for table, column in (
        (labels, TARGET), (combined, TARGET), (audit, TARGET), (audit, "neglected_at_70_percent")
    )) and audit["stored_maintenance_neglected_80"].eq(target_80).all(), "Outcome labels disagree")

    cohort = audit[COHORT]
    require(set(cohort) == {ORIGINAL, ENRICHMENT} and target_70[cohort.eq(ENRICHMENT)].eq(1).all(),
            "Expected original repositories and positive-only enrichment")
    require(len(labels) == manifest["rows"] and target_70.sum() == manifest["positive_labels"]
            and cohort.value_counts().to_dict() == manifest["sample_cohorts"]
            and features.isna().sum().to_dict() == manifest["missing_by_predictor"],
            "CSV counts disagree with the cleaning manifest")
    return features, labels[TARGET].astype(int), cohort


def assign_folds(target, cohort):
    original = target[cohort.eq(ORIGINAL)]
    counts = original.value_counts()
    require(len(counts) == 2 and counts.min() >= FOLDS,
            f"Need at least {FOLDS} original repositories of each class for development folds")
    split = StratifiedKFold(n_splits=FOLDS, shuffle=True, random_state=SEED)
    assignments = pd.DataFrame({COHORT: cohort, "scoring_fold": pd.NA})
    assignments["scoring_fold"] = assignments["scoring_fold"].astype("Int64")
    for fold_id, (_, held_out) in enumerate(split.split(original, original), start=1):
        assignments.loc[original.index[held_out], "scoring_fold"] = fold_id
    assignments["development_role"] = np.where(
        cohort.eq(ORIGINAL), "out_of_fold", "training_only"
    )
    return assignments


def fit_model(model_id, features, target):
    columns = list(FEATURES[model_id])
    if model_id == "dummy":
        model = Pipeline([("classifier", DummyClassifier(strategy="prior"))])
    else:
        require(features[columns].notna().any().all(), f"{model_id} has an all-missing training column")
        prepare = make_pipeline(SimpleImputer(strategy="median"), StandardScaler())
        model = Pipeline([
            ("preprocess", ColumnTransformer([("selected", prepare, columns)])),
            ("classifier", LogisticRegression(**LOGISTIC_SETTINGS)),
        ])
    with warnings.catch_warnings():
        warnings.simplefilter("error", ConvergenceWarning)
        model.fit(features, target)
    if model_id != "dummy":
        require(np.isfinite(model.named_steps["classifier"].coef_).all(), f"{model_id} has nonfinite coefficients")
    return model


def positive_scores(model, features):
    require(list(model.classes_) == [0, 1], "Expected class 1 in the second probability column")
    scores = model.predict_proba(features)[:, 1]
    require(np.isfinite(scores).all() and ((0 <= scores) & (scores <= 1)).all(), "Invalid model scores")
    return scores


def development_predictions(features, target, assignments, run_id):
    batches = []
    for fold_id in range(1, FOLDS + 1):
        held_out = assignments["scoring_fold"].eq(fold_id).fillna(False)
        train_x, train_y = features.loc[~held_out], target.loc[~held_out]
        test_x = features.loc[held_out]
        for model_id in FEATURES:
            model = fit_model(model_id, train_x, train_y)
            scores = positive_scores(model, test_x)
            if model_id == "dummy":
                np.testing.assert_allclose(scores, train_y.mean())
            batches.append(pd.DataFrame({
                "repo_id": test_x.index, **STUDY, "target_definition": TARGET_VERSION,
                "run_id": run_id, "model_id": model_id, "prediction_type": "development_oof",
                "fold_id": fold_id, "score_class_1": scores, "decision_threshold": DECISION_THRESHOLD,
                "predicted_class": (scores >= DECISION_THRESHOLD).astype(int),
            }))
    predictions = pd.concat(batches, ignore_index=True).sort_values(["repo_id", "model_id"])
    original_ids = assignments.index[assignments[COHORT].eq(ORIGINAL)]
    require(all(pd.Index(rows["repo_id"]).equals(original_ids)
                for _, rows in predictions.groupby("model_id")),
            "Expected one development score per original repository per model")
    return predictions


def development_diagnostics(predictions, target):
    diagnostics = {}
    for model_id, rows in predictions.groupby("model_id"):
        observed = target.loc[rows["repo_id"]]
        scores = rows["score_class_1"]
        tn, fp, fn, tp = confusion_matrix(observed, rows["predicted_class"], labels=[0, 1]).ravel()
        diagnostics[model_id] = {
            "accuracy": float((tn + tp) / len(rows)),
            "precision": float(tp / (tp + fp)) if tp + fp else None,
            "recall": float(tp / (tp + fn)),
            "average_precision": float(average_precision_score(observed, scores)),
            "roc_auc": float(roc_auc_score(observed, scores)),
            "true_negative": int(tn), "false_positive": int(fp),
            "false_negative": int(fn), "true_positive": int(tp),
            "score_min": float(scores.min()), "score_max": float(scores.max()),
        }
    return diagnostics


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def development_ids(run_dir):
    path = run_dir / "splits.json"
    if path.exists():
        return pd.Index([row["repo_id"] for row in json.loads(path.read_text(encoding="utf-8"))],
                        name="repo_id")
    return read_table(run_dir / "splits.csv").index


def run_training(data_dir, output_dir, *, dataset_id=None, connection=None):
    require(data_dir is None or dataset_id is None, "A CSV export cannot be paired with a warehouse dataset ID")
    if data_dir is None:
        from ml.warehouse import load_dataset
        features, target, cohort, dataset_id = load_dataset(dataset_id, connection)
        input_hashes = {"warehouse_dataset": dataset_id}
    else:
        input_hashes = {name: sha256(data_dir / name) for name in INPUT_FILES}
        features, target, cohort = load_export(data_dir)
    assignments = assign_folds(target, cohort)
    run_id = uuid4().hex[:12]
    predictions = development_predictions(features, target, assignments, run_id)
    manifest = {
        "run_id": run_id, **STUDY, "target_definition": TARGET_VERSION,
        "target_threshold_percent": 70, "minimum_outcome_requests": 5,
        "positive_class": 1, "decision_threshold": DECISION_THRESHOLD,
        "input_sha256": input_hashes, "trainer_sha256": sha256(Path(__file__)),
        "environment": {"python": platform.python_version(), **{
            name: version(name) for name in ("joblib", "numpy", "pandas", "scikit-learn", "scipy", "threadpoolctl")
        }},
        "models": {model_id: {"features": columns, "artifact": f"{model_id}.joblib"}
                   for model_id, columns in FEATURES.items()},
        "logistic_regression": LOGISTIC_SETTINGS, "dummy_strategy": "prior",
        "preprocessing": ["median imputation", "standard scaling"],
        "seed": SEED, "folds": FOLDS,
        "split_design": "Stratify original repositories; include enrichment in training only.",
        "cohorts": {
            name: {"rows": len(rows), "positives": int(rows.sum())}
            for name, rows in target.groupby(cohort)
        },
        "prediction_rows": len(predictions),
        "development_diagnostics_at_threshold": development_diagnostics(predictions, target),
        "artifact_fit": "Refit on all development repositories after generating out-of-fold scores.",
        "evaluation_status": "Development only. Independent evaluation pending.",
        "score_interpretation": "Class-1 score from training with enrichment; population calibration unverified.",
    }
    manifest["input_source"] = "supabase" if data_dir is None else "csv"
    if dataset_id is not None:
        manifest["dataset_id"] = dataset_id

    output_dir.mkdir(parents=True, exist_ok=True)
    destination = output_dir / run_id
    with tempfile.TemporaryDirectory(dir=output_dir) as temporary:
        run_dir = Path(temporary) / run_id
        run_dir.mkdir()
        for model_id in FEATURES:
            model = fit_model(model_id, features, target)
            artifact = run_dir / f"{model_id}.joblib"
            joblib.dump(model, artifact)
            check_rows = features.head(10)
            np.testing.assert_allclose(positive_scores(model, check_rows),
                                       positive_scores(joblib.load(artifact), check_rows))
        assignments.reset_index().to_json(run_dir / "splits.json", orient="records", indent=2)
        if data_dir is not None:
            assignments.to_csv(run_dir / "splits.csv")
            predictions.to_csv(run_dir / "predictions.csv", index=False)
            pd.DataFrame.from_dict(manifest["development_diagnostics_at_threshold"], orient="index").to_csv(
                run_dir / "results.csv", index_label="model_id"
            )
        (run_dir / "run_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        if data_dir is None:
            from ml.warehouse import publish_run
            publish_run(manifest, assignments, predictions, connection)
        run_dir.rename(destination)
    return destination


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, help="Cleaned export directory (requires --source csv)")
    parser.add_argument("--source", choices=("supabase", "csv"), default="supabase")
    parser.add_argument("--dataset-id", help="Pinned Supabase dataset; default: latest 70%% dataset")
    parser.add_argument("--output-dir", type=Path, default=ML_DIR / "outputs", help="Parent of generated run folders")
    args = parser.parse_args(argv)
    if args.source == "supabase" and args.data_dir is not None:
        parser.error("--data-dir requires --source csv")
    if args.source == "csv" and args.dataset_id:
        parser.error("--dataset-id cannot be used with --source csv")
    result = run_training((args.data_dir or DATA_DIR) if args.source == "csv" else None,
                          args.output_dir, dataset_id=args.dataset_id)
    print(f"Saved ML run to {result}")


if __name__ == "__main__":
    if not __package__:  # Also support the original `python ml/train.py` entry point.
        sys.path.insert(0, str(ML_DIR.parent))
    main()
