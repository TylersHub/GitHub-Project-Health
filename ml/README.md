# Repository health models

These models predict the versioned `maintenance_neglected` label in Supabase. A repository is positive when at least 70% of its eligible requests were neglected, with a minimum of five requests. Each dataset uses 12 months of features before November 1, 2024 and an 8-month outcome window. The original stored 80% label remains unchanged.

## Start here

- **See how the models did.** Open [model results and accuracy](RESULTS.md).
- **Verify the saved scores and prepare slides.** Open [development cross-validation evaluation](EVALUATION.md).
- **Check a GitHub repository by name or URL.** Follow the [single-repository command guide](REPO_HEALTH.md).
- **Reproduce the results.** [Install the packages](#install-the-python-packages) once, then [train the models](#train-the-models).
- **Read the generated files.** Open the [output file guide](OUTPUT_GUIDE.md).
- **Use a saved model.** [Score a new feature CSV](#score-new-repositories) once Furkan provides one.
- **Share the run with Tasfia.** Start with the [evaluation handoff](HANDOFF_TASFIA.md).
- **Explain the experiment in class.** Open the [professor presentation guide](PROFESSOR_PRESENTATION_GUIDE.md).

The dummy classifier gives a prevalence-based reference score. **Model A** uses six activity and health features. **Model B** adds five contributor and reviewer concentration and retention features. Each saved logistic model includes its own imputation and scaling.

## Install the Python packages

Open PowerShell in the `GitHub-Project-Health` folder. You should see both `ml/` and `analyst_cleaned_250/` there. Run these commands once:

```powershell
py -m venv .\ml\.venv
.\ml\.venv\Scripts\python.exe -m pip install -r .\ml\requirements.txt
```

If the first command reports that Python 3.11 is missing, install Python 3.11 for Windows and open a new PowerShell window. The packages go into `ml/.venv/`, a virtual environment for this project. The commands below use that environment directly, so there is no activation step.

## Train the models

An administrator must first apply `db\migrations\007_model_results.sql` and
`db\migrations\008_cleaned_datasets.sql` in order in Supabase SQL Editor. Both
scripts enable RLS. Do not rerun a migration that already succeeded. Alternatively,
configure `GHPH_ADMIN_DATABASE_URL` privately in `.env` and run
`python -m ml.warehouse --migrate`; it applies only missing migrations.

Configure `GHPH_DATABASE_URL` with the loader login and SSL. Build a fresh cleaned
snapshot directly from Supabase using the saved screening selections:

```powershell
python .\test\github_cleaning.py `
    --screening-dir .\data\raw\screening\20261206T000613958311Z `
    --screening-dir .\data\raw\screening\enrichment_70
```

If the screening caches are unavailable, a **one-time legacy import** is supported:
`python -m ml.warehouse --import-export .\analyst_cleaned_250`. This validates the
historical export and stores it; subsequent training does not read those CSVs.

Train and publish results from the latest validated 70% dataset:

```powershell
.\ml\.venv\Scripts\python.exe -m ml.train
.\ml\.venv\Scripts\python.exe -m ml.ab_test
```

Use `--dataset-id ID` to pin training and `ml.ab_test --run-id ID` to pin the A/B
comparison to that run. Model metrics, scores and held-out fold assignments are
written to Supabase in one transaction. No partial run becomes Tableau's latest run.

For historical/offline reproduction only:

```powershell
python -m pipeline.run --stages train,abtest --source csv
```

To run the tests (including a temporary local database, no hosted writes):

```powershell
.\ml\.venv\Scripts\python.exe -m unittest -v ml.test_train ml.test_warehouse
```

## Find your outputs

Training prints a folder under `ml/outputs/`. Database-backed runs keep the three
`.joblib` artifacts, `splits.json` and `run_manifest.json` locally; numerical results
live in Supabase. The manifest identifies the source dataset and model run.
Tableau reads these through `db/tableau/` queries. The CSV files listed below
are generated **only with `--source csv`** for historical reproduction.

| If you want to…                                               | Open                                                                                                                                  |
| ------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- |
| Compare accuracy, precision, recall, and other metrics        | `results.csv`                                                                                                                         |
| See each repository's score                                   | `predictions.csv`. Filter `model_id` for `model_a` or `model_b`. Match `repo_id` to `analyst_cleaned_250/ghph_cleaned.csv` for names. |
| Check which rows were held out                                | `splits.csv`                                                                                                                          |
| Review feature lists, package versions, and training settings | `run_manifest.json`                                                                                                                   |
| Score additional repositories                                 | Use the three `.joblib` files through the command below.                                                                              |

## Score new repositories

Ask Furkan for a `new_features.csv` with one row per new `repo_id` and the same pre-cutoff feature definitions, cutoff, and window as the training export. The `models` section of `run_manifest.json` lists the required columns. A checked-in example of the column layout is `analyst_cleaned_250/features.csv`. If the input includes cutoff, window, or target-version columns, the scorer checks them against the saved run. For a feature-only CSV, confirm those settings with Furkan before scoring.

Put `new_features.csv` in the repository root. In PowerShell, replace `YOUR_RUN_ID` with the folder name printed by training, then run:

```powershell
.\ml\.venv\Scripts\python.exe -m ml.score --run-dir .\ml\outputs\YOUR_RUN_ID --features .\new_features.csv --output .\ml\outputs\new_predictions.csv
```

This writes one row per repository per model. `score_class_1` ranks repositories by predicted neglect and `predicted_class` flags scores of at least 0.50. The score has no established interpretation as a probability of real-world neglect. Use a fresh output filename each time. Use saved models only from a trusted run in the same package environment. The scorer rejects IDs already used for development. Look those up in the run's `predictions.csv`.

## Checklist

- [x] Check the local export and lock the feature lists.
- [x] Train and test the dummy, Model A, and Model B.
- [x] Export the fold assignments and development scores.
- [x] Save the fitted pipelines and verify that they reload.
- [x] Reproduce the run locally and share `results.csv`, `predictions.csv`, `splits.csv`, and `run_manifest.json` with Tasfia.
- [ ] Ask Hurera and Furkan for an independently selected, consistently labeled cohort if the team wants an evidence-backed Model A vs. Model B comparison.
- [ ] Score that cohort with the saved run and give Tasfia the scores for formal evaluation. If a new cohort is unavailable, present the current numbers as prototype results.
