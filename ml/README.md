# Repository health models

These models predict the exported `maintenance_neglected` label. A repository is positive when at least 70% of its eligible requests were neglected, with a minimum of five requests. The export uses 12 months of features before November 1, 2024 and an 8-month outcome window.

## What was done

1. Checked that the local feature, label, and audit files agree by repository ID.
2. Built a dummy classifier, **Model A** using six activity and health features, and **Model B** using the same six plus five concentration and retention features. The logistic models fill missing values with training medians and scale inputs inside each fitted pipeline.
3. Scored the original 200 repositories in four folds. Each one was scored by a model that had not seen its row. The 50 outcome-selected repositories were used for training only.
4. Refit on all 250 development rows and saved each model with its preprocessing. Checked the saved models against their pre-save scores.

## Install the Python packages

Open PowerShell in the `GitHub-Project-Health` folder. You should see both `ml/` and `analyst_cleaned_250/` there. Run these commands once:

```powershell
py -3.11 --version
py -3.11 -m venv .\ml\.venv
.\ml\.venv\Scripts\python.exe -m pip install -r .\ml\requirements.txt
```

If the first command reports that Python 3.11 is missing, install Python 3.11 for Windows and open a new PowerShell window. The packages go into `ml/.venv/`, a virtual environment for this project. The commands below use that environment directly, so there is no activation step.

## Train the models

From the same repository folder, run:

```powershell
.\ml\.venv\Scripts\python.exe .\ml\train.py
```

To run the six offline tests:

```powershell
.\ml\.venv\Scripts\python.exe -m unittest -v ml.test_train
```

Training prints the path to a new folder under `ml/outputs/`. See [Model results](RESULTS.md) for the comparison from the first run. Each run folder contains:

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
