# Model results

**Development run `372482763623`** used the 70% maintenance-neglect label. Each model scored the same **200 original repositories** in four folds. Four of those repositories were positive. The 50 outcome-selected positives were used for training only.

| Result | Dummy classifier | Model A | Model B |
|---|---:|---:|---:|
| Neglected repositories flagged | 0 | 3 | 3 |
| False alerts | 0 | 16 | 16 |
| Neglected repositories missed | 4 | 1 | 1 |
| Non-neglected repositories correctly passed | 196 | 180 | 180 |
| Precision (share of alerts that were correct) | — | 15.8% | 15.8% |
| Recall (share of neglected repositories flagged) | 0% | 75% | 75% |
| Average precision (precision–recall summary) | 0.020 | 0.198 | 0.181 |
| ROC AUC (ranking score) | 0.500 | 0.940 | 0.943 |

Alert counts, precision, and recall use a model-score threshold of **0.50**. The dummy raised no alerts, so its precision is undefined. Average precision and ROC AUC use the scores across all four folds.

**Takeaway.** Both logistic models found three of the four neglected repositories and raised 16 false alerts. Model A had higher average precision, while Model B had slightly higher ROC AUC. With four positive cases, an independent evaluation is needed to tell whether the extra features in Model B improve prediction.

The underlying local files are `ml/outputs/372482763623/predictions.csv` and `ml/outputs/372482763623/run_manifest.json`. See the [setup and training instructions](README.md) to reproduce the run.
