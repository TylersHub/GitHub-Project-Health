"""Verify and summarize a published development cross-validation run from Supabase."""

import argparse
from pathlib import Path
from tempfile import mkdtemp

import matplotlib
import numpy as np
import pandas as pd
from psycopg.rows import dict_row
from sklearn.metrics import auc, precision_recall_curve

from ml.train import (
    COHORT, ENRICHMENT, FOLDS, ML_DIR, ORIGINAL, SEED, TARGET,
    TARGET_VERSION, assign_folds, development_diagnostics, require,
)
from ml.warehouse import database, require_schema

SETTING = "Development cross-validation"
MODEL_NAMES = {"dummy": "Dummy", "model_a": "Model A", "model_b": "Model B"}
COUNT_COLUMNS = ["true_negative", "false_positive", "false_negative", "true_positive"]
METRIC_COLUMNS = ["accuracy", "precision", "recall", "average_precision", "roc_auc"]


def load_supabase_run(run_id):
    with database() as db:
        db.execute("set transaction isolation level repeatable read, read only")
        require_schema(db)
        with db.cursor(row_factory=dict_row) as cursor:
            run = cursor.execute("""
                select r.run_id, r.dataset_id, r.prediction_type, r.target_definition,
                       r.manifest, d.target_threshold_percent,
                       d.manifest->>'minimum_outcome_requests' as minimum_outcome_requests,
                       (r.t0, r.feature_window_months, r.label_window_months, r.target_definition)
                       = (d.t0, d.feature_window_months, d.label_window_months, d.target_definition)
                           as dataset_matches_run
                from ghph.model_dev_runs r
                left join ghph.cleaned_datasets d using (dataset_id)
                where r.run_id = %s
            """, (run_id,)).fetchone()
            require(run is not None, f"No published development run {run_id}")
            require(run["dataset_id"] is not None and isinstance(run["manifest"], dict),
                    f"Run {run_id} needs a linked cleaned dataset and a published manifest")
            require(run["prediction_type"] == "development_oof" and run["dataset_matches_run"],
                    "Expected out-of-fold scores and a dataset matching the run window and target")
            require(run["target_definition"] == TARGET_VERSION
                    and run["target_threshold_percent"] == 70
                    and run["minimum_outcome_requests"] == "5",
                    "Expected the 70% maintenance-neglect target with at least five requests")
            manifest = run["manifest"]
            require(manifest["run_id"] == run_id and manifest["dataset_id"] == run["dataset_id"],
                    "Run and dataset IDs disagree with the manifest")

            labels = cursor.execute("""
                select repo_id, full_name, sample_cohort, maintenance_neglected
                from ghph.v_cleaned_training where dataset_id = %s
            """, (run["dataset_id"],)).fetchall()
            splits = cursor.execute("""
                select repo_id, fold_id from ghph.model_dev_folds where run_id = %s
            """, (run_id,)).fetchall()
            predictions = cursor.execute("""
                select repo_id, model_id, score as score_class_1
                from ghph.model_dev_scores where run_id = %s
            """, (run_id,)).fetchall()
            results = cursor.execute("""
                select model_id, decision_threshold, accuracy, precision_pos as precision,
                       recall_pos as recall, average_precision, roc_auc,
                       true_negative, false_positive, false_negative, true_positive
                from ghph.model_dev_results where run_id = %s
            """, (run_id,)).fetchall()
    tables = {"labels": labels, "splits": splits, "predictions": predictions, "results": results}
    require(all(tables.values()), "Run is missing labels, folds, scores, or results")
    return manifest, {name: pd.DataFrame(rows) for name, rows in tables.items()}


def verify_predictions(manifest, labels, splits, predictions):
    for name, table in (("labels", labels), ("splits", splits), ("predictions", predictions)):
        ids = table["repo_id"]
        require(pd.api.types.is_integer_dtype(ids) and ids.gt(0).all(),
                f"{name} require positive integer repository IDs")
    require(labels["repo_id"].is_unique and splits["repo_id"].is_unique,
            "Labels and splits need one row per repo_id")
    require(labels[TARGET].isin([0, 1]).all(), "Labels must be binary and complete")
    development = labels.set_index("repo_id").sort_index()
    cohort = development[COHORT]
    require(cohort.isin([ORIGINAL, ENRICHMENT]).all(), "Every development repo needs a known cohort")
    counts = development.groupby(COHORT)[TARGET].agg(rows="size", positives="sum")
    require(counts.to_dict("index") == manifest["cohorts"],
            f"Dataset counts disagree with the run manifest:\n{counts}")
    require(manifest["folds"] == FOLDS and manifest["seed"] == SEED,
            "Run uses unsupported fold assignment settings")

    assignments = assign_folds(development[TARGET], cohort)
    scoring_folds = splits.set_index("repo_id")["fold_id"].astype("Int64").sort_index()
    pd.testing.assert_series_equal(
        scoring_folds, assignments["scoring_fold"].dropna().rename("fold_id"),
        obj="published folds versus reconstructed assignments",
    )
    development["fold_id"] = scoring_folds

    require(len(predictions) == manifest["prediction_rows"], "Unexpected prediction count")
    require(set(predictions["model_id"]) == set(MODEL_NAMES), "Unexpected prediction models")
    require(not predictions.duplicated(["repo_id", "model_id"]).any(), "Duplicate repository-model scores")
    original_ids = set(development.index[cohort.eq(ORIGINAL)])
    for model_id, rows in predictions.groupby("model_id"):
        require(set(rows["repo_id"]) == original_ids,
                f"{model_id} must score exactly the original repositories assigned a fold")
    require(predictions["score_class_1"].between(0, 1).all(), "Every score must be between zero and one")

    # Keep the prediction rows and attach the observed outcome and scoring fold by repo_id.
    joined = predictions.merge(development, on="repo_id", how="left", validate="many_to_one")
    joined["predicted_class"] = joined["score_class_1"].ge(manifest["decision_threshold"]).astype(int)
    return joined, development


def verify_reference(metrics, reference, source, *, include_score_range=False):
    pd.testing.assert_index_equal(metrics.index, reference.index)
    pd.testing.assert_frame_equal(
        metrics[COUNT_COLUMNS], reference[COUNT_COLUMNS], check_dtype=False, check_exact=True,
        obj=f"confusion counts versus {source}",
    )
    numeric = METRIC_COLUMNS + (["score_min", "score_max"] if include_score_range else [])
    pd.testing.assert_frame_equal(
        metrics[numeric].astype(float), reference[numeric].astype(float), check_dtype=False,
        check_exact=False, rtol=1e-12, atol=1e-15, obj=f"metrics versus {source}",
    )


def compare_models(joined):
    paired = joined.pivot(index="repo_id", columns="model_id", values=["score_class_1", "predicted_class"])
    scores = paired["score_class_1"].loc[:, ["model_a", "model_b"]].add_suffix("_score")
    classes = paired["predicted_class"].loc[:, ["model_a", "model_b"]].astype(int).add_suffix("_class")
    outcomes = joined.loc[joined["model_id"].eq("model_a")].set_index("repo_id")[[TARGET, "fold_id", "full_name"]]
    disagreements = outcomes.join(scores).join(classes)
    disagreements = disagreements.loc[classes["model_a_class"].ne(classes["model_b_class"])].copy()
    disagreements["correct_model"] = np.where(
        disagreements["model_a_class"].eq(disagreements[TARGET]), "model_a", "model_b"
    )
    return disagreements.sort_index(), int(scores["model_a_score"].ne(scores["model_b_score"]).sum())


def plot_confusion_matrices(metrics, output, scored_repos, positive_labels, threshold):
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    fig, axes = plt.subplots(1, 3, figsize=(11, 4.1), layout="constrained")
    fig.suptitle(
        f"{SETTING}\n{scored_repos} repositories · {positive_labels} positives · {threshold:g} score cutoff",
        fontsize=16,
    )
    cell_names = [["True negative", "False positive"], ["False negative", "True positive"]]
    for ax, (model_id, name) in zip(axes, MODEL_NAMES.items()):
        counts = metrics.loc[model_id, COUNT_COLUMNS].to_numpy(dtype=int).reshape(2, 2)
        ax.imshow(counts, cmap="Blues", vmin=0, vmax=scored_repos)
        ax.set_title(name, fontweight="bold")
        ax.set_xticks([0, 1], ["Unflagged", "Flagged"])
        ax.set_yticks([0, 1], ["Negative", "Positive"])
        ax.set_xlabel("Predicted")
        ax.set_ylabel("Observed")
        for (row, column), count in np.ndenumerate(counts):
            color = "white" if count > 0.55 * scored_repos else "#172c46"
            ax.text(column, row - 0.08, str(count), ha="center", va="center",
                    color=color, fontsize=17, fontweight="bold")
            ax.text(column, row + 0.15, cell_names[row][column], ha="center", va="center",
                    color=color, fontsize=8)
    fig.savefig(output, dpi=220, facecolor="white")
    plt.close(fig)


def evaluate(run_id, output_dir=None):
    manifest, tables = load_supabase_run(run_id)
    threshold = manifest["decision_threshold"]
    results = tables["results"].set_index("model_id").sort_index()
    require(0 <= threshold <= 1 and results["decision_threshold"].eq(threshold).all(),
            "Every model must use the score threshold recorded in the run manifest")
    joined, development = verify_predictions(manifest, tables["labels"], tables["splits"], tables["predictions"])
    metrics = pd.DataFrame.from_dict(
        development_diagnostics(joined, development[TARGET]), orient="index"
    ).rename_axis("model_id").loc[list(MODEL_NAMES)]
    verify_reference(metrics, results, "Supabase model results")
    manifest_results = pd.DataFrame.from_dict(
        manifest["development_diagnostics_at_threshold"], orient="index"
    ).rename_axis("model_id").sort_index()
    verify_reference(metrics, manifest_results, "Supabase run manifest", include_score_range=True)
    disagreements, changed_scores = compare_models(joined)

    # The Colab notebook integrated the PR curve by trapezoids. Tyler reports average precision.
    notebook_pr_auc = {}
    for model_id, rows in joined.groupby("model_id"):
        precision, recall, _ = precision_recall_curve(rows[TARGET], rows["score_class_1"])
        notebook_pr_auc[model_id] = auc(recall, precision)

    original = development.loc[development[COHORT].eq(ORIGINAL)]
    scored_repos = len(original)
    positive_labels = int(original[TARGET].sum())
    if output_dir is None:
        parent = ML_DIR / "outputs" / run_id
        parent.mkdir(parents=True, exist_ok=True)
        output_dir = Path(mkdtemp(prefix="evaluation-supabase-", dir=parent))
    else:
        output_dir.mkdir(parents=True, exist_ok=False)

    metrics.assign(
        setting=SETTING, run_id=run_id, dataset_id=manifest["dataset_id"],
        decision_threshold=threshold, scored_repos=scored_repos, positive_labels=positive_labels,
    ).reset_index().to_json(
        output_dir / "evaluation_metrics.json", orient="records", indent=2, double_precision=15
    )
    disagreements.reset_index().to_json(
        output_dir / "ab_disagreements.json", orient="records", indent=2, double_precision=15
    )
    plot_confusion_matrices(
        metrics, output_dir / "confusion_matrices.png", scored_repos, positive_labels, threshold
    )

    print(f"{SETTING} | Supabase run {run_id}")
    print(f"Dataset {manifest['dataset_id']}")
    print(f"{scored_repos} scored repositories | {positive_labels} positives | cutoff {threshold:g}")
    print(original.groupby("fold_id")[TARGET].agg(repos="size", positives="sum").to_string())
    print("\nVerified metrics and confusion counts against stored results, and score ranges against the manifest.")
    print(metrics[METRIC_COLUMNS + COUNT_COLUMNS].round(6).to_string(na_rep="undefined"))
    print("\nModel B minus Model A")
    print((metrics.loc["model_b", METRIC_COLUMNS] - metrics.loc["model_a", METRIC_COLUMNS]).round(6))
    print(f"\nDifferent A/B scores: {changed_scores} | different classifications: {len(disagreements)}")
    if not disagreements.empty:
        print(disagreements.round(6).to_string())
    print("\nNotebook trapezoidal PR AUC (for reconciliation)")
    print(pd.Series(notebook_pr_auc).round(6).to_string())
    print(f"\nSaved evaluation outputs to {output_dir}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True, help="Published Supabase development run ID")
    parser.add_argument("--output-dir", type=Path, help="New directory for JSON and PNG output")
    args = parser.parse_args()
    try:
        evaluate(args.run_id, args.output_dir)
    except (AssertionError, KeyError, RuntimeError, ValueError, FileExistsError) as error:
        parser.exit(1, f"Evaluation failed: {error}\n")


if __name__ == "__main__":
    main()
