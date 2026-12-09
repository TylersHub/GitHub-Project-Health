"""Verify and summarize Tyler's saved development cross-validation scores."""

import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import matplotlib
import numpy as np
import pandas as pd
from sklearn.metrics import auc, precision_recall_curve

from ml.train import (
    COHORT, DECISION_THRESHOLD, ENRICHMENT, FEATURES, FOLDS, ML_DIR, ORIGINAL,
    SEED, STUDY, TARGET, TARGET_VERSION, assign_folds, development_diagnostics, require,
)

RUN_ID = "483a22c11137"
SETTING = "Development cross-validation"
HANDOFF = ML_DIR / f"tasfia-handoff-{RUN_ID}-verified.zip"
MODEL_NAMES = {"dummy": "Dummy", "model_a": "Model A", "model_b": "Model B"}
COUNT_COLUMNS = ["true_negative", "false_positive", "false_negative", "true_positive"]
METRIC_COLUMNS = ["accuracy", "precision", "recall", "average_precision", "roc_auc"]


def load_handoff(path):
    with ZipFile(path) as archive:
        manifest = json.loads(archive.read("run_manifest.json"))
        study = {**STUDY, "target_definition": TARGET_VERSION}
        expected = {
            **study, "run_id": RUN_ID, "folds": FOLDS, "seed": SEED,
            "decision_threshold": DECISION_THRESHOLD, "target_threshold_percent": 70,
            "positive_class": 1, "minimum_outcome_requests": 5, "prediction_rows": 600,
        }
        for field, value in expected.items():
            require(manifest[field] == value, f"Unexpected manifest {field}: {manifest[field]!r}")
        require(set(manifest["models"]) == set(FEATURES), "Unexpected manifest models")
        for model_id, columns in FEATURES.items():
            require(manifest["models"][model_id]["features"] == list(columns),
                    f"Unexpected features for {model_id}")
        require(hashlib.sha256(archive.read("labels.csv")).hexdigest()
                == manifest["input_sha256"]["labels.csv"], "Label bytes disagree with manifest")
        tables = {}
        for name in ("labels", "splits", "predictions", "results"):
            with archive.open(f"{name}.csv") as csv_file:
                tables[name] = pd.read_csv(csv_file, float_precision="round_trip")
    return manifest, tables


def verify_predictions(manifest, labels, splits, predictions):
    for name, table in (("labels", labels), ("splits", splits), ("predictions", predictions)):
        ids = table["repo_id"]
        require(pd.api.types.is_integer_dtype(ids) and ids.gt(0).all(),
                f"{name}.csv requires positive integer repository IDs")
    require(labels["repo_id"].is_unique and splits["repo_id"].is_unique,
            "Labels and splits need one row per repo_id")
    require(labels[TARGET].isin([0, 1]).all(), "Labels must be binary and complete")
    require(set(labels["repo_id"]) == set(splits["repo_id"]), "Label and split IDs differ")
    development = labels.merge(splits, on="repo_id", validate="one_to_one").set_index("repo_id").sort_index()
    cohort = development[COHORT]
    require(cohort.isin([ORIGINAL, ENRICHMENT]).all(), "Every development repo needs a known cohort")
    counts = development.groupby(COHORT)[TARGET].agg(rows="size", positives="sum")
    require(counts.to_dict("index") == manifest["cohorts"] == {
        ORIGINAL: {"rows": 200, "positives": 4}, ENRICHMENT: {"rows": 50, "positives": 50},
    }, f"Unexpected development cohort counts:\n{counts}")

    assignments = assign_folds(development[TARGET], cohort)
    pd.testing.assert_series_equal(
        development["scoring_fold"].astype("Int64"), assignments["scoring_fold"]
    )
    pd.testing.assert_series_equal(development["development_role"], assignments["development_role"])

    require(len(predictions) == manifest["prediction_rows"], "Unexpected prediction count")
    require(set(predictions["model_id"]) == set(FEATURES), "Unexpected prediction models")
    require(not predictions.duplicated(["repo_id", "model_id"]).any(), "Duplicate repository-model scores")
    metadata = {
        **STUDY, "target_definition": TARGET_VERSION, "run_id": RUN_ID,
        "prediction_type": "development_oof", "decision_threshold": DECISION_THRESHOLD,
    }
    for field, value in metadata.items():
        require(predictions[field].eq(value).all(), f"Prediction {field} must be {value!r}")

    # Keep the prediction rows and attach the observed outcome and scoring fold by repo_id.
    joined = predictions.merge(development, on="repo_id", how="left", validate="many_to_one")
    original_ids = set(development.index[cohort.eq(ORIGINAL)])
    for model_id, rows in joined.groupby("model_id"):
        require(set(rows["repo_id"]) == original_ids and rows[TARGET].sum() == 4,
                f"{model_id} must score the same 200 original repos with four positives")
    require(joined["fold_id"].eq(joined["scoring_fold"]).all(), "Prediction and split folds differ")
    require(joined["score_class_1"].between(0, 1).all(), "Every score must be between zero and one")
    thresholded = joined["score_class_1"].ge(DECISION_THRESHOLD).astype(int)
    require(thresholded.eq(joined["predicted_class"]).all(), "Saved classes disagree with the 0.50 cutoff")
    joined["predicted_class"] = thresholded
    return joined, development


def verify_reference(metrics, reference, source):
    pd.testing.assert_index_equal(metrics.index, reference.index)
    pd.testing.assert_frame_equal(
        metrics[COUNT_COLUMNS], reference[COUNT_COLUMNS], check_dtype=False, check_exact=True,
        obj=f"confusion counts versus {source}",
    )
    numeric = METRIC_COLUMNS + ["score_min", "score_max"]
    pd.testing.assert_frame_equal(
        metrics[numeric], reference[numeric], check_dtype=False, check_exact=False,
        rtol=1e-12, atol=1e-15, obj=f"metrics versus {source}",
    )


def compare_models(joined):
    paired = joined.pivot(index="repo_id", columns="model_id", values=["score_class_1", "predicted_class"])
    scores = paired["score_class_1"].loc[:, ["model_a", "model_b"]].add_suffix("_score")
    classes = paired["predicted_class"].loc[:, ["model_a", "model_b"]].astype(int).add_suffix("_class")
    outcomes = joined.loc[joined["model_id"].eq("model_a")].set_index("repo_id")[[TARGET, "fold_id"]]
    disagreements = outcomes.join(scores).join(classes)
    disagreements = disagreements.loc[classes["model_a_class"].ne(classes["model_b_class"])].copy()
    disagreements["correct_model"] = np.where(
        disagreements["model_a_class"].eq(disagreements[TARGET]), "model_a", "model_b"
    )
    return disagreements.sort_index(), int(scores["model_a_score"].ne(scores["model_b_score"]).sum())


def plot_confusion_matrices(metrics, output):
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    fig, axes = plt.subplots(1, 3, figsize=(11, 4.1), layout="constrained")
    fig.suptitle(f"{SETTING}\n200 repositories · 4 positives · 0.50 score cutoff", fontsize=16)
    cell_names = [["True negative", "False positive"], ["False negative", "True positive"]]
    for ax, (model_id, name) in zip(axes, MODEL_NAMES.items()):
        counts = metrics.loc[model_id, COUNT_COLUMNS].to_numpy(dtype=int).reshape(2, 2)
        ax.imshow(counts, cmap="Blues", vmin=0, vmax=200)
        ax.set_title(name, fontweight="bold")
        ax.set_xticks([0, 1], ["Unflagged", "Flagged"])
        ax.set_yticks([0, 1], ["Negative", "Positive"])
        ax.set_xlabel("Predicted")
        ax.set_ylabel("Observed")
        for (row, column), count in np.ndenumerate(counts):
            color = "white" if count > 110 else "#172c46"
            ax.text(column, row - 0.08, str(count), ha="center", va="center",
                    color=color, fontsize=17, fontweight="bold")
            ax.text(column, row + 0.15, cell_names[row][column], ha="center", va="center",
                    color=color, fontsize=8)
    fig.savefig(output, dpi=220, facecolor="white")
    plt.close(fig)


def evaluate(handoff, output_dir):
    manifest, tables = load_handoff(handoff)
    joined, development = verify_predictions(manifest, tables["labels"], tables["splits"], tables["predictions"])
    metrics = pd.DataFrame.from_dict(
        development_diagnostics(joined, development[TARGET]), orient="index"
    ).rename_axis("model_id").loc[list(MODEL_NAMES)]
    verify_reference(metrics, tables["results"].set_index("model_id").sort_index(), "results.csv")
    manifest_results = pd.DataFrame.from_dict(
        manifest["development_diagnostics_at_threshold"], orient="index"
    ).rename_axis("model_id").sort_index()
    verify_reference(metrics, manifest_results, "run_manifest.json")
    disagreements, changed_scores = compare_models(joined)

    # The Colab notebook integrated the PR curve by trapezoids. Tyler reports average precision.
    notebook_pr_auc = {}
    for model_id, rows in joined.groupby("model_id"):
        precision, recall, _ = precision_recall_curve(rows[TARGET], rows["score_class_1"])
        notebook_pr_auc[model_id] = auc(recall, precision)

    output_dir.mkdir(parents=True, exist_ok=True)
    metrics.assign(
        setting=SETTING, run_id=RUN_ID, decision_threshold=DECISION_THRESHOLD,
        scored_repos=200, positive_labels=4,
    ).to_csv(output_dir / "evaluation_metrics.csv")
    disagreements.to_csv(output_dir / "ab_disagreements.csv")
    plot_confusion_matrices(metrics, output_dir / "confusion_matrices.png")

    original = development.loc[development[COHORT].eq(ORIGINAL)]
    print(f"{SETTING} | run {RUN_ID}")
    print(original.groupby("scoring_fold")[TARGET].agg(repos="size", positives="sum").to_string())
    print("\nVerified all metrics, confusion counts, and score ranges against results.csv and manifest.")
    print(metrics[METRIC_COLUMNS + COUNT_COLUMNS].round(6).to_string(na_rep="undefined"))
    print("\nModel B minus Model A")
    print((metrics.loc["model_b", METRIC_COLUMNS] - metrics.loc["model_a", METRIC_COLUMNS]).round(6))
    print(f"\nDifferent A/B scores: {changed_scores}; different classifications: {len(disagreements)}")
    print(disagreements["correct_model"].value_counts().to_string())
    print("\nNotebook trapezoidal PR AUC (for reconciliation):")
    print(pd.Series(notebook_pr_auc).round(6).to_string())
    print(f"\nSaved evaluation outputs to {output_dir}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--handoff", type=Path, default=HANDOFF, help="Tyler's verified ZIP")
    parser.add_argument("--output-dir", type=Path, default=ML_DIR / "outputs" / RUN_ID / "evaluation")
    args = parser.parse_args()
    evaluate(args.handoff, args.output_dir)


if __name__ == "__main__":
    main()
