# Model evaluation handoff for Tasfia

**From Tyler. Development run `483a22c11137`.** This packet lets you reproduce the development comparison between the dummy reference, Model A (activity and health), and Model B (the same features plus concentration and retention). The experiment uses `maintenance-neglect-70-percent-export-v1`, a November 1, 2024 cutoff, 12 months of features, and 8 months of outcomes.

## Files to use

| File | Use |
|---|---|
| `results.csv` | Reference values for accuracy, alert counts, precision, recall, average precision, and ROC AUC. |
| `predictions.csv` | Out-of-fold scores and predicted classes for each original repository and model. |
| `labels.csv` | Observed `maintenance_neglected` labels from `analyst_cleaned_250/labels.csv`. |
| `splits.csv` | Verify cohort membership and that the held-out fold matches each scored row. |
| `run_manifest.json` | Confirm the run ID, target definition, settings, thresholds, and cohort counts. |

## Reproduce the development comparison

1. Start with the **600 prediction rows** marked `development_oof`. Join labels and splits to predictions on `repo_id`, keeping the prediction rows. The labels and splits cover all 250 development repositories. The scored rows should match **200 original repositories per model**, including **four positives per model**. The 50 enrichment repositories have blank scoring folds and no development predictions.
2. Use `predicted_class` against `maintenance_neglected` for accuracy, confusion counts, precision, and recall. The published scores use a fixed **0.50** alert threshold. Use `score_class_1` and `maintenance_neglected` for average precision and ROC AUC. For a paired A/B comparison, align the two models by `repo_id` so each comparison uses the same repositories.
3. Compare your numbers with [Model results](RESULTS.md). The dummy achieved **98.0% accuracy** and missed all four positive cases. A and B each achieved **91.5% accuracy**, caught **three of four positives**, and raised **16 false alerts**. One positive changes the pooled recall by 25 percentage points. Use these numbers as development diagnostics.

## Formal evaluation when new data is available

- **Hurera and Furkan** supply a disjoint cohort selected without using neglect outcomes, with the same feature definitions, cutoff, coverage rules, and 70% label.
- **Tyler** freezes the three saved models and sends repository IDs, scores, predicted classes, and the matching run ID. The development packet contains everything needed to review the current comparison.
- **Tasfia** checks cohort provenance and positive counts, joins the new scores to independently prepared labels, and reports paired A/B results with uncertainty. Use the dummy as a reference and show alert counts alongside accuracy and ranking metrics. A formal conclusion about the added features requires enough independently sampled positives.

For column definitions and an example, see [How to read the ML output files](OUTPUT_GUIDE.md).
