# Development cross-validation

## Original 200-repository run

Run `483a22c11137` scored the same 200 original repositories for all three models. Four were positive under the 70% maintenance-neglect export label. Each of the four scoring folds had 50 repositories and one positive. The 50 outcome-selected positives were used for training in every fold. The study used a November 1, 2024 cutoff, 12 feature months, and eight outcome months.

### Slide-ready results

| Model | Accuracy | Precision | Recall | Average precision | ROC AUC |
|---|---:|---:|---:|---:|---:|
| Dummy | 98.0% (196/200) | Undefined | 0% (0/4) | 0.0200 | 0.5000 |
| Model A | 91.5% (183/200) | 15.8% (3/19) | 75% (3/4) | 0.1976 | 0.9401 |
| Model B | 91.5% (183/200) | 15.8% (3/19) | 75% (3/4) | 0.1808 | 0.9426 |

Accuracy, precision, recall, and counts use the 0.50 score cutoff. The dummy flagged zero repositories, leaving precision undefined. Average precision and ROC AUC use the saved scores pooled across the four folds.

### Confusion matrices at 0.50

| Model | Observed | Predicted unflagged | Predicted flagged |
|---|---|---:|---:|
| Dummy | Negative | 196 | 0 |
| | Positive | 4 | 0 |
| Model A | Negative | 180 | 16 |
| | Positive | 1 | 3 |
| Model B | Negative | 180 | 16 |
| | Positive | 1 | 3 |

### Paired Model A and Model B comparison

All 200 scores differed. At 0.50, six classifications changed and each model was correct on three. Each model caught a positive the other missed and avoided two of the other's false alerts.

| Repository | Fold | Observed label | A score | B score | Correct model at 0.50 |
|---|---:|---:|---:|---:|---|
| sanic-org/sanic | 4 | 0 | 0.490 | 0.543 | A |
| newren/git-filter-repo | 1 | 0 | 0.620 | 0.457 | B |
| mvt-project/mvt | 1 | 0 | 0.443 | 0.526 | A |
| Mikubill/sd-webui-controlnet | 1 | 1 | 0.395 | 0.542 | B |
| GreyDGL/PentestGPT | 2 | 0 | 0.564 | 0.477 | B |
| YaoFANGUK/video-subtitle-remover | 2 | 1 | 0.657 | 0.467 | A |

Model A led on average precision by 0.0167. Model B led on ROC AUC by 0.0026. With four scored positives, a single case moves recall by 25 percentage points. The development results are insufficient to establish a gain from adding concentration and retention features.

## Expanded 205-repository run

Supabase run `859fc8e99454` added five repositories to the original scoring cohort. All five had negative observed labels, so the expanded cohort still had four positives. The four folds scored 52, 51, 51, and 51 repositories, with one positive per fold. The same 50 outcome-selected positives remained training-only in every fold. The cutoff, feature and outcome windows, and 70% label rule were the same as in the original run.

Each added repository was scored by the model fitted for its held-out fold in the expanded development run. The five were incorporated into the cross-validation design and could contribute to training in other folds. Independent testing with the original frozen models remains pending.

### Slide-ready results at 0.50

| Model | Accuracy | Precision | Recall | Average precision | ROC AUC |
|---|---:|---:|---:|---:|---:|
| Dummy | 98.05% (201/205) | Undefined | 0% (0/4) | 0.0194 | 0.4981 |
| Model A | 91.22% (187/205) | 15.00% (3/20) | 75% (3/4) | 0.1664 | 0.9117 |
| Model B | 90.73% (186/205) | 10.53% (2/19) | 50% (2/4) | 0.1687 | 0.9179 |

### Confusion matrices at 0.50

| Model | True negative | False positive | False negative | True positive |
|---|---:|---:|---:|---:|
| Dummy | 201 | 0 | 4 | 0 |
| Model A | 184 | 17 | 1 | 3 |
| Model B | 184 | 17 | 2 | 2 |

### Paired Model A and Model B comparison

All 205 scores differed. At 0.50, the models disagreed on three classifications. Model A was correct on two and Model B was correct on one.

| Repository | Fold | Observed label | A score | B score | Correct model at 0.50 |
|---|---:|---:|---:|---:|---|
| newren/git-filter-repo | 1 | 0 | 0.567 | 0.403 | B |
| mvt-project/mvt | 1 | 0 | 0.446 | 0.567 | A |
| YaoFANGUK/video-subtitle-remover | 3 | 1 | 0.607 | 0.417 | A |

### Comparison with the original run

At 0.50, A and B tied on accuracy, precision, and recall in the original run. In the expanded run, A still caught three of the four positives, while B caught two. Both models had 17 false positives. A/B classification disagreements fell from six to three.

B led on ROC AUC in both runs. A led on average precision in the original run, and B led by 0.0023 in the expanded run. These are comparisons between two development runs with refitted folds and only four scored positives each.

## Recompute from Supabase

Published run `66da6e3e90c7` reproduces the original 200-repository results from
`483a22c11137`. Use `859fc8e99454` for the expanded 205-repository demo. Pin
the run ID so a newer run cannot change the demo cohort.

Configure `GHPH_DATABASE_URL` privately in the repository root's ignored
`.env` or in the environment. Use a TLS-enabled Postgres connection with read
access to the private `ghph` schema. Keep the connection string off-screen.

From the repository root on macOS or Linux, with Python 3.12:

```sh
python3.12 -m venv ml/.venv
ml/.venv/bin/python -m pip install -r ml/requirements-evaluation.txt
ml/.venv/bin/python -m ml.evaluate --run-id 66da6e3e90c7
ml/.venv/bin/python -m ml.evaluate --run-id 859fc8e99454
```

On Windows PowerShell:

```powershell
py -3.12 -m venv .\ml\.venv
.\ml\.venv\Scripts\python.exe -m pip install -r .\ml\requirements-evaluation.txt
.\ml\.venv\Scripts\python.exe -m ml.evaluate --run-id 66da6e3e90c7
.\ml\.venv\Scripts\python.exe -m ml.evaluate --run-id 859fc8e99454
```

The evaluation reads scores, folds, stored metrics, and observed labels from
Supabase in one read-only transaction. It checks the cohort counts and verifies
the published folds against the reconstructed assignments. It then matches the
predictions, labels, and verified folds by repository ID. The repository and
positive label counts come from the matched rows. The script checks the
recomputed metrics and confusion counts against the published results and
manifest.

Show the run ID, decision threshold, metrics, and named A/B disagreements in the
terminal. Open `confusion_matrices.png` from the output directory printed on
the final line. The same directory contains `evaluation_metrics.json` and
`ab_disagreements.json`. Each invocation creates a fresh directory under
`ml/outputs/<run-id>/`. Pass `--output-dir PATH` to use a specific new directory.

The terminal also prints the notebook's trapezoidal PR AUC for reconciliation.
Average precision uses recall-weighted precision and appears in the main
metrics table. Precision is undefined for a model that flags no repositories.

## Independent evaluation inputs

Independent evaluation is a separate workflow. It requires:

- A cohort roster with `repo_id` and documentation showing selection without using neglect outcomes. Its IDs must be disjoint from all 250 development IDs, including the 50 enrichment repositories.
- Independently derived observed labels for those IDs with `maintenance_neglected` under the same 70% definition, cutoff, windows, and coverage rules.
- Matching predictions from the frozen refits of a documented run, with `repo_id`, run ID, cutoff date, class-1 scores, and decision threshold. Scoring requires compatible pre-cutoff features and the fitted model artifacts.
