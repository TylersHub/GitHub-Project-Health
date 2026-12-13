# How to read the ML output files

Default training stores results, scores and fold assignments in Supabase's `ghph.model_dev_results`, `ghph.model_dev_scores` and `ghph.model_dev_folds`, keyed by `run_id`. In the printed `ml/outputs/<run_id>/` folder, `run_manifest.json` includes the matching `dataset_id` and model diagnostics, and `splits.json` records cohort membership and fold assignments alongside the three model artifacts.

The CSV guide below applies to **offline runs (`--source csv`) and the historical handoff**, not to the default Supabase run.

| File | What it contains | How to read it |
|---|---|---|
| `results.csv` | One summary row per model. | Start here. Format accuracy, precision, and recall as percentages. For example, `0.915` means **91.5% accuracy**. The dummy's precision is blank because it raised zero alerts. The four count columns show correct alerts (`true_positive`), false alerts (`false_positive`), missed neglect (`false_negative`), and correctly unflagged repositories (`true_negative`). |
| `predictions.csv` | One row per scored repository per model. The current run has **600 rows** (200 repositories × 3 models). | Filter `model_id` to `dummy`, `model_a`, or `model_b`. Sort `score_class_1` from highest to lowest to see which repositories the model ranked highest for neglect. Filter `predicted_class` to `1` to see alerts at the `0.50` threshold. |
| `splits.csv` | One row per development repository, with its cohort and scoring fold. | `scoring_fold` tells you when the original repository was held out and scored. A blank scoring fold with `development_role=training_only` marks a repository from the 50 outcome-selected examples. |
| `run_manifest.json` | The run ID, feature lists, label version, dates, thresholds, package versions, and input file hashes. | Start with `target_definition`, `cohorts`, and `evaluation_status`. Use `models` to see the feature lists and `input_sha256` to verify the source files. |
| `dummy.joblib`, `model_a.joblib`, `model_b.joblib` | The saved models refitted on all 250 development repositories. Models A and B include their preprocessing. | Use the `ml.score` command from the ML guide with a new feature CSV. The original development scores are already in `predictions.csv`. |
| `new_predictions.csv` | The example output filename from `ml.score` when scoring new repository IDs. | Read the scores and classes the same way as `predictions.csv`. `prediction_type=new_repos` identifies scores from the saved refits. They become independent evaluation data only if the cohort was selected independently and has matching observed labels. |

## Read a repository's row

1. Find its `repo_id` in `predictions.csv` and pick a model. Match that ID to `analyst_cleaned_250/ghph_cleaned.csv` to find the GitHub repository name.
2. Read `score_class_1` as a ranking score. A score of `0.077` falls below the `0.50` threshold and produces `predicted_class=0`. The score has no established interpretation as an absolute probability of neglect.
3. Match the same `repo_id` to `analyst_cleaned_250/labels.csv`. `maintenance_neglected` is the observed outcome. For example, an observed `1` paired with a predicted `0` is a missed case.

The **70% label threshold** defines what counted as neglect in the observed data. The **0.50 score threshold** defines when the model raises an alert. See [Model results](RESULTS.md) for how the three models performed.
