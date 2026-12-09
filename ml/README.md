# Repository health models

These models predict the exported `maintenance_neglected` label. A repository is positive when at least 70% of its eligible requests were neglected, with a minimum of five requests. The export uses 12 months of features before November 1, 2024 and an 8-month outcome window.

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

From the same repository folder, run:

```powershell
.\ml\.venv\Scripts\python.exe .\ml\train.py
```

To run the six offline tests:

```powershell
.\ml\.venv\Scripts\python.exe -m unittest -v ml.test_train
```

## Find your outputs

Training prints the full path to a new folder under `ml/outputs/`. Open that folder in File Explorer. These files are generated on your machine and excluded from Git.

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
- [ ] Reproduce the run locally and share `results.csv`, `predictions.csv`, `splits.csv`, and `run_manifest.json` with Tasfia.
- [ ] Ask Hurera and Furkan for an independently selected, consistently labeled cohort if the team wants an evidence-backed Model A vs. Model B comparison.
- [ ] Score that cohort with the saved run and give Tasfia the scores for formal evaluation. If a new cohort is unavailable, present the current numbers as prototype results.
