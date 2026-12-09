# Development cross-validation

Run `483a22c11137` scored the same 200 original repositories for all three models. Four were positive under the 70% maintenance-neglect export label. Each of the four scoring folds had 50 repositories and one positive. The 50 outcome-selected positives were used for training in every fold. The study used a November 1, 2024 cutoff, 12 feature months, and eight outcome months.

## Slide-ready results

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

## Reproduce locally

Run these commands from the repository root with Python 3.11, 3.12, or 3.13. Select one of those versions if your default Python is newer than 3.13. If you already use `ml/.venv` for training, choose another virtual environment path for evaluation. The evaluation pins SciPy 1.17.1 because the training pin's SciPy 1.15.3 wheel can fail to load on recent Apple Silicon macOS releases. See the [SciPy wheel issue](https://github.com/scipy/scipy/issues/25635).

**macOS or Linux**

```sh
python3 --version
python3 -m venv ml/.venv
ml/.venv/bin/python -m pip install -r ml/requirements-evaluation.txt
ml/.venv/bin/python -m ml.evaluate
```

**Windows PowerShell**

```powershell
py -3.11 -m venv .\ml\.venv
.\ml\.venv\Scripts\python.exe -m pip install -r .\ml\requirements-evaluation.txt
.\ml\.venv\Scripts\python.exe -m ml.evaluate
```

The checked-in [Tyler handoff ZIP](tasfia-handoff-483a22c11137-verified.zip) contains all five runtime inputs: `predictions.csv`, `labels.csv`, `splits.csv`, `results.csv`, and `run_manifest.json`. The evaluator reads them directly from the archive. To use another copy of the same verified handoff, append `--handoff PATH_TO_ZIP`. The script joins the inputs by `repo_id`, verifies the labels file hash, checks the run metadata and saved classes, and reconstructs the fold assignments from the trainer's seed and split logic.

All recomputed metrics, counts, and score ranges agree with the handoff's `results.csv` and run manifest. The Colab notebook calculated trapezoidal PR AUC, which yields 0.5100 for Dummy, 0.1509 for A, and 0.1395 for B on these same scores. Tyler's results report average precision, the recall-weighted sum of precision at each threshold. The notebook also displayed precision as zero when there were no alerts. The evaluation follows Tyler's blank value for that case.

The command writes `evaluation_metrics.csv`, `confusion_matrices.png`, and `ab_disagreements.csv` to `ml/outputs/483a22c11137/evaluation/`. That directory is Git-ignored. The files for version control are this report, `ml/evaluate.py`, `ml/requirements-evaluation.txt`, and the link in `ml/README.md`.

## Independent evaluation inputs

The updated checkout contains the 250-repository development export and the handoff with its out-of-fold scores. The separate evaluation still needs:

- A cohort roster with `repo_id` and documentation showing selection without using neglect outcomes. Its IDs must be disjoint from all 250 development IDs, including the 50 enrichment repositories.
- An independently prepared label CSV for those IDs with `maintenance_neglected` under the same 70% definition, cutoff, windows, and coverage rules.
- Matching `new_repos` predictions for Dummy, A, and B from the frozen refits for run `483a22c11137`, with `repo_id`, run ID, class-1 scores, and the 0.50 cutoff. If the scores need to be generated, Tyler needs the compatible pre-cutoff feature CSV and the fitted model artifacts.
