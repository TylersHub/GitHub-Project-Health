# Model results

**Development run `483a22c11137`** used the 70% maintenance-neglect label. Each model scored the same **200 original repositories** in four folds. Four of those repositories were positive. The 50 outcome-selected positives were used for training only.

| Result | Dummy classifier | Model A | Model B |
|---|---:|---:|---:|
| **Accuracy (share of correct classifications)** | **98.0% (196/200)** | **91.5% (183/200)** | **91.5% (183/200)** |
| Neglected repositories flagged | 0 | 3 | 3 |
| False alerts | 0 | 16 | 16 |
| Neglected repositories missed | 4 | 1 | 1 |
| Non-neglected repositories correctly passed | 196 | 180 | 180 |
| Precision (share of alerts that were correct) | — | 15.8% | 15.8% |
| Recall (share of neglected repositories flagged) | 0% | 75% | 75% |
| Average precision (precision–recall summary) | 0.020 | 0.198 | 0.181 |
| ROC AUC (ranking score) | 0.500 | 0.940 | 0.943 |

Accuracy, alert counts, precision, and recall use a model-score threshold of **0.50**. The dummy raised no alerts, so its precision is undefined. Average precision and ROC AUC use the scores across all four folds.

**Why accuracy is tied.** Model B used all six Model A features plus five concentration and retention features. Its score differed from Model A's on all 200 repositories. At the `0.50` threshold, the models disagreed on six classifications. Each model got three of those six right, so both finished with **183 correct out of 200**. The extra features changed the rankings, and the ranking metrics favored different models.

## Are the models good enough?

**For a class prototype, yes.** The dummy reached 98% accuracy by predicting that every repository was non-neglected. Both logistic models found three of the four neglected repositories, and only 3 of their 19 alerts were correct.

**For a reliable alert tool or a claim that the extra features improve prediction, the evidence is insufficient.** Model A had higher average precision and Model B had slightly higher ROC AUC. With four positive cases, a single case moves recall by 25 percentage points. Tasfia needs a fresh, independently selected cohort to judge the comparison.

To regenerate the files, follow the [setup and training instructions](README.md). Open `results.csv` for the summary and `predictions.csv` for the repository-level scores in the run folder printed by training.
