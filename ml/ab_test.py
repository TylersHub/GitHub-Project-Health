"""A/B test: does Model B (with concentration features) beat Model A?

Paired, stratified bootstrap of the ROC AUC difference on the out of fold
development scores of the 200 original repositories. Each resample draws
positives and negatives separately, so every resample has both classes.

    python -m ml.ab_test
    python -m ml.ab_test --source csv --predictions ml/outputs/<run_id>/predictions.csv
"""

import argparse
import io
from pathlib import Path
import zipfile

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score


ROOT = Path(__file__).resolve().parents[1]
HANDOFF = ROOT / "ml" / "tasfia-handoff-483a22c11137-verified.zip"
LABELS = ROOT / "analyst_cleaned_250" / "labels.csv"


def load_predictions(path):
    if path is None:
        with zipfile.ZipFile(HANDOFF) as archive:
            return pd.read_csv(io.BytesIO(archive.read("predictions.csv")))
    return pd.read_csv(path)


def bootstrap_auc_difference(y, score_a, score_b, resamples=10000, seed=46000):
    y = np.asarray(y)
    positives, negatives = np.flatnonzero(y == 1), np.flatnonzero(y == 0)
    if len(positives) == 0 or len(negatives) == 0:
        raise ValueError("Both classes are needed for ROC AUC")
    rng = np.random.default_rng(seed)
    differences = np.empty(resamples)
    for i in range(resamples):
        rows = np.concatenate([rng.choice(positives, len(positives)), rng.choice(negatives, len(negatives))])
        differences[i] = roc_auc_score(y[rows], score_b[rows]) - roc_auc_score(y[rows], score_a[rows])
    return differences


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--predictions", type=Path, help="predictions.csv from a training run (default: verified handoff)")
    parser.add_argument("--source", choices=("supabase", "csv"), default="supabase")
    parser.add_argument("--run-id", help="Pinned warehouse run; default: latest complete run")
    parser.add_argument("--labels", type=Path, help="Offline CSV labels (requires --source csv)")
    parser.add_argument("--resamples", type=int, default=10000)
    parser.add_argument("--seed", type=int, default=46000)
    args = parser.parse_args(argv)

    if args.source == "supabase":
        if args.predictions is not None or args.labels is not None:
            parser.error("--predictions and --labels require --source csv")
        from ml.warehouse import load_run
        predictions, labels, run_id, dataset_id = load_run(args.run_id)
        print(f"Warehouse run {run_id}, dataset {dataset_id}")
    else:
        if args.run_id:
            parser.error("--run-id is only available with --source supabase")
        predictions = load_predictions(args.predictions)
        labels = pd.read_csv(args.labels or LABELS).set_index("repo_id")["maintenance_neglected"]
    scores = predictions.pivot_table(index="repo_id", columns="model_id", values="score_class_1")
    missing = scores.index.difference(labels.index)
    if len(missing):
        raise SystemExit(f"{len(missing)} scored repositories have no label")
    y = labels.loc[scores.index].astype(int).to_numpy()
    a, b = scores["model_a"].to_numpy(), scores["model_b"].to_numpy()

    auc_a, auc_b = roc_auc_score(y, a), roc_auc_score(y, b)
    differences = bootstrap_auc_difference(y, a, b, args.resamples, args.seed)
    low, high = np.percentile(differences, [2.5, 97.5])
    print(f"Repositories {len(y)}, neglected {int(y.sum())}")
    print(f"ROC AUC  Model A {auc_a:.4f}  Model B {auc_b:.4f}  difference {auc_b - auc_a:+.4f}")
    print(f"Paired stratified bootstrap, {args.resamples} resamples: 95% interval [{low:+.3f}, {high:+.3f}]")
    print(f"Model B ahead in {100 * (differences > 0).mean():.0f}% of resamples")
    verdict = "no significant difference" if low <= 0 <= high else "a significant difference"
    print(f"Conclusion: {verdict} between Model A and Model B at the 5% level.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
