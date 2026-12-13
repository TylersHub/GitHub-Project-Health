"""Score a CSV of new repositories using the saved pipelines from one training run."""

import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from ml.train import STUDY, development_ids, positive_scores, read_table, require


def score_repositories(run_dir, feature_file):
    manifest = json.loads((run_dir / "run_manifest.json").read_text(encoding="utf-8"))
    features = read_table(feature_file)
    training_ids = development_ids(run_dir)
    require(not features.empty, "The input CSV must contain at least one repository")
    require(features.index.intersection(training_ids).empty,
            "Input includes development repositories. Use the run's out-of-fold results for original-cohort IDs.")
    study = {key: manifest[key] for key in STUDY}
    study["target_definition"] = manifest["target_definition"]
    for field, expected in study.items():
        if field in features:
            require(features[field].eq(expected).all(), f"{field} must match the saved run ({expected})")

    required = list(dict.fromkeys(
        column for model in manifest["models"].values() for column in model["features"]
    ))
    missing = set(required).difference(features.columns)
    require(not missing, f"Missing feature columns: {', '.join(sorted(missing))}")
    features = features[required].apply(pd.to_numeric).astype(float)
    require(not np.isinf(features.to_numpy()).any(), "Predictors must be finite or blank")

    threshold = manifest["decision_threshold"]
    batches = []
    for model_id, settings in manifest["models"].items():
        model = joblib.load(run_dir / settings["artifact"])
        scores = positive_scores(model, features)
        batches.append(pd.DataFrame({
            "repo_id": features.index, **study,
            "run_id": manifest["run_id"],
            "model_id": model_id, "prediction_type": "new_repos", "score_class_1": scores,
            "decision_threshold": threshold, "predicted_class": (scores >= threshold).astype(int),
        }))
    return pd.concat(batches, ignore_index=True).sort_values(["repo_id", "model_id"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True, help="Trusted local training run directory")
    parser.add_argument("--features", type=Path, required=True, help="CSV with repo_id and pre-cutoff features")
    parser.add_argument("--output", type=Path, required=True, help="New CSV file to write")
    args = parser.parse_args()
    try:
        predictions = score_repositories(args.run_dir, args.features)
        predictions.to_csv(args.output, index=False, mode="x")
    except (ValueError, KeyError, OSError) as error:
        parser.exit(1, f"Could not score repositories: {error}\n")
    print(f"Saved {len(predictions)} scores to {args.output}")


if __name__ == "__main__":
    main()
