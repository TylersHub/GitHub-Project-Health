# Tableau live connection

The project rules require live data in Tableau, with no CSV, Excel or Google Sheets sources: GitHub API → Python → Postgres → Tableau. This guide connects Tableau Desktop straight to the Supabase warehouse with the read only `ghph_tableau` login.

## One time setup (Zihad, Supabase SQL Editor)

1. Run `db/migrations/007_model_results.sql`.
2. Run `db/seed/model_results_483a22c11137.sql`. It loads the verified development scores from Tyler's run: 1 run, 200 folds, 3 model result rows, 600 scores. It is safe to run twice.
3. If `ghph_tableau` has no password yet, set one and share it privately:

   ```sql
   alter role ghph_tableau password '<generated password>';
   ```

## What the current workbook uses (checked 12/09)

`tableau/GitHub_Project_Health.twbx` has one live Supabase connection, for the monthly heatmap, and six packaged CSV files for everything else: `ghph_cleaned.csv`, `ghph_outcome_audit.csv`, `labels.csv`, `predictions.csv`, `results.csv` and `ab_disagreements.csv`. The project rules allow no flat files, so replace them as below.

The live connection signs in as `postgres`, the database admin. Switch it to `ghph_tableau`, which can only read. No password is saved in the workbook; change the admin password after the demo.

## Connect Tableau Desktop

Tableau Public cannot connect to Postgres, so use Tableau Desktop with the student license.

1. Connect, then To a Server, then **PostgreSQL**.
2. Server: the Session pooler host from the Supabase Connect dialog. Port `5432`. Database `postgres`.
3. Username `ghph_tableau.<project ref>`, the password from Zihad, and **Require SSL** checked.
4. Drag **New Custom SQL** onto the canvas once for each query below, and keep the connection **Live**.

| New data source | Paste this file | Replaces |
|---|---|---|
| Repositories | `db/tableau/repositories.sql` | `ghph_cleaned.csv`, `ghph_outcome_audit.csv`, `labels.csv` |
| Monthly activity | `db/tableau/monthly.sql` | the current monthly extract (or keep it, since it already comes from Postgres) |
| Model scores | `db/tableau/model_scores.sql` | `predictions.csv`, and `ab_disagreements.csv` (compare `model_a` and `model_b` rows per repository) |
| Model results | `db/tableau/model_results.sql` | `results.csv` |

Then for each old CSV source: right click it in the Data pane, **Replace Data Source**, and pick the new one. The queries return the same column names and 0/1 values as the CSV files, so existing fields keep working. Close the old CSV sources afterwards.

The read only login stops any query after 60 seconds. If the monthly query hits that limit, switch only that data source to an Extract taken from the same Postgres connection. It still comes from the database, not a file.

## Fields to know

| Field | Meaning |
|---|---|
| `sample_cohort` | `original` (the 200 repositories) or `outcome_selected_enrichment` (50 hand-picked for being neglected); `sample_group` is the same with friendly names |
| `maintenance_neglected` | The team's label: at least 70% of 5 or more requests neglected (same as the CSV files) |
| `stored_maintenance_neglected_80` | The stored 80% label, for the sensitivity check only |
| `neglected_rate` | Share of a repository's requests that were neglected |
| `bus_factor_group` | 1 Single contributor, 2 Low (2 to 3), 3 Moderate (4 to 5), 4 High (6+) |
| `model_a_score`, `model_b_score` | Development risk scores; blank for hand-picked repositories |
| `period` (monthly) | Before cutoff (12 feature months) or After cutoff (8 outcome months) |

## Dashboard checklist before the demo

1. **Filter every repository chart to `sample_cohort = original` by default.** In the workbook, "Bus Factor vs. Future Neglect Rate" has a sample_cohort filter that keeps every value, so it shows 43.1% for single contributors. The original 200 alone give 7.5% (single), 1.9% (2 to 3), 0% (4 to 5) and 0% (6+).
2. **Risk scores and top picks.** The project brief asks for risk scores, top picks and an A/B comparison. Rank original repositories by `model_b_score`: highest is most at risk, lowest are the top picks.
3. **Model page:** lead with ROC AUC and recall. Label the dummy's precision as not applicable. Remove leftover legends ("Prediction Result", "Measure Names"). State that results are scored on the 200 original repositories. Model B versus A: +0.003 ROC AUC, 95% bootstrap interval −0.046 to +0.048, so no real difference (`python -m ml.ab_test`).
4. **Activity page:** replace "Repository Stagnation" (every bar is 3) with unanswered requests or PR backlog over time. Show all 20 months. Define the activity level scale. Delete the empty "Sheet 12".
5. **Rename raw labels:** `outcome_select...` to Hand-picked, "Maintenance Neglec..." to Maintenance neglected, "Contributor Retention 90D" to Contributor retention (90 days).
6. **One sentence takeaway** on each dashboard.
7. Save over `tableau/GitHub_Project_Health.twbx` and commit it.
