# Model evaluation handoff for Tasfia

**From Tyler. Development run `483a22c11137`.** This packet lets you reproduce the development comparison between the dummy reference, Model A (activity and health), and Model B (the same features plus concentration and retention). The experiment uses `maintenance-neglect-70-percent-export-v1`, a November 1, 2024 cutoff, 12 months of features, and 8 months of outcomes.

## Verified data and results

- A read-only Supabase check on December 8, 2026 found all **250** repositories in the study view. The live feature rows and outcome counts matched all 250 rows in the checked-in export. All ten schema checks passed.
- Supabase stores **30 positives at 80%**. Applying the ML export's **70%** rule to the same counts gives **54 positives** across the full development data. Use the packet's `labels.csv` for evaluation. Only four positives appear in the 200-repository scored cohort.
- A fresh local training run reproduced all 600 out-of-fold scores, fold assignments, and published metrics. The optional `ml.health` status describes observed handling over a look-back window. Use the study labels and saved model scores for the A/B evaluation.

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
3. Compare your numbers with [Model results](RESULTS.md). The dummy achieved **98.0% accuracy** and missed all four positive cases. A and B each achieved **91.5% accuracy**, caught **three of four positives**, and raised **16 false alerts**. Their scores differed on all 200 repositories. Six classifications differed at 0.50, and each model was right on three of those six. One positive changes pooled recall by 25 percentage points. Use these numbers as development diagnostics.

## Formal evaluation when new data is available

- **Hurera and Furkan** supply a disjoint cohort selected without using neglect outcomes, with the same feature definitions, cutoff, coverage rules, and 70% label. Keep both original and enrichment development IDs out of this cohort.
- **Tyler** freezes the three saved models and the 0.50 alert threshold, then sends repository IDs, scores, predicted classes, and the matching run ID.
- **Tasfia** checks cohort provenance and positive counts, joins the new scores to independently prepared labels, and reports paired A/B results with uncertainty. Report average precision, ROC AUC, and precision and recall at 0.50 alongside the confusion counts and accuracy. Use identical repositories for all three models and give the positive count with every summary. If the team uses those results to select features, weights, or a threshold, reserve another untouched cohort for the final comparison.

For column definitions and an example, see [How to read the ML output files](OUTPUT_GUIDE.md). For class presentation wording, see the [professor presentation guide](PROFESSOR_PRESENTATION_GUIDE.md).
