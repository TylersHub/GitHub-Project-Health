# Repository health models

These models predict the exported `maintenance_neglected` label. A repository is positive when at least 70% of its eligible requests were neglected, with a minimum of five requests. The export uses 12 months of features before November 1, 2024 and an 8-month outcome window.

## What was done

1. Checked that the local feature, label, and audit files agree by repository ID.
2. Built a dummy classifier, **Model A** using six activity and health features, and **Model B** using the same six plus five concentration and retention features. The logistic models fill missing values with training medians and scale inputs inside each fitted pipeline.
3. Scored the original 200 repositories in four folds. Each one was scored by a model that had not seen its row. The 50 outcome-selected repositories were used for training only.
4. Refit on all 250 development rows and saved each model with its preprocessing. Checked the saved models against their pre-save scores.

## Run locally

With Python 3.11 in a virtual environment, run from the repository root:

```text
python -m pip install -r ml/requirements.txt
python -m unittest ml.test_train
python ml/train.py
```

Each run writes to `ml/outputs/<run_id>/`:

- `predictions.csv` has 600 development scores. Join labels or display names on `repo_id`.
- `splits.csv` records the scoring fold and cohort for each repository.
- `run_manifest.json` records the settings, feature lists, file fingerprints, and basic development checks.
- Three `.joblib` files contain the refitted models. Load these artifacts only from a trusted run and use the same package versions for scoring.

The original cohort contains just four positives. The enrichment cohort was selected using the outcome, so treat the scores as development results. The raw scores have no established population-risk interpretation.

## Checklist

- [x] Check the local export and lock the feature lists.
- [x] Train and test the dummy, Model A, and Model B.
- [x] Export the fold assignments and development scores.
- [x] Save the fitted pipelines and verify that they reload.
- [ ] Score a fresh, independently selected cohort when it is available and hand the results to Tasfia for evaluation.
