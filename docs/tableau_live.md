# Tableau live connection

The production flow is **GitHub API -> Supabase -> versioned cleaned dataset ->
ML results in Supabase -> Tableau Desktop**. CSVs are retained only for explicit
offline reproduction; they are not production dashboard sources.

## One-time warehouse setup

An administrator runs `db\migrations\007_model_results.sql`, then
`db\migrations\008_cleaned_datasets.sql` in Supabase SQL Editor. Both enable RLS
with policies for the loader and read-only Tableau roles. Do not rerun a
migration that already succeeded. The `ghph` schema stays private; do not expose
it or grant public/anon/authenticated access.

Build the cleaned snapshot and train as described in [the ML guide](../ml/README.md).
The trainer publishes the run, metrics, 200 original-repository folds and 600
out-of-fold scores together. Enrichment repositories are training-only.
The old long seed SQL is preserved as a historical artifact; new results are
published automatically, not manually pasted from CSVs.

Set the Tableau role's password privately if necessary:

```sql
alter role ghph_tableau password '<generated password>';
```

## Open the workbook

`tableau\GitHub_Project_Health.twbx` contains live PostgreSQL connections only:
no packaged CSVs or Hyper extracts. Its original field identifiers,
calculations, relationships, worksheets and dashboards are retained.
Connections use `ghph_tableau.<project ref>`, not the database administrator.
No password is saved in the package.

Open it with Tableau Desktop (Tableau Public does not support live PostgreSQL).
Supply the Tableau password, the Session pooler host from Supabase's Connect
dialog, port `5432`, database `postgres`, and require SSL. Keep every source Live.
Once the warehouse is populated, refresh the workbook. Actual Tableau rendering
must be checked in Desktop; automated tests verify SQL, fields and source structure.

## Queries

| Source | SQL |
| --- | --- |
| Repository features, audit and labels | `db\tableau\repositories.sql` |
| Original-repository model scores | `db\tableau\model_scores.sql` |
| Model metrics | `db\tableau\model_results.sql` |
| A/B classification disagreements | `db\tableau\disagreements.sql` |
| Monthly workbook relations | `db\tableau\monthly_commits.sql`, `monthly_rollups.sql` |
| Twenty-month study overview | `db\tableau\monthly.sql` |
| Study and newly checked repositories | `db\tableau\health_compare.sql` |

Features, labels and model scores reference the **same immutable dataset** through
`v_latest_model_run`. Cohort membership comes from the database, not hard-coded IDs.
New health scores identify their model run and remain marked exploratory, not
interchangeable with out-of-fold development performance.

The monthly relations query database measurements, not stale materialized
rollups or packaged extracts. Uncollected post-cutoff commits and releases
remain NULL rather than fabricated zero activity.

## Interpretation

`maintenance_neglected` uses the team's 70% threshold with at least five eligible
requests. `stored_maintenance_neglected_80` preserves the original 80% rule.
`sample_cohort` distinguishes 200 original repositories from 50 outcome-selected
enrichment repositories. Filter population/descriptive charts to the original
cohort; the enrichment sample is not a prevalence estimate.

Model A and B scores are development ranking scores, not calibrated probabilities.
Lead the model page with ROC AUC and recall, not accuracy alone. The original
verified run has only four original-cohort positives; its results are not an
independent evaluation.

To regenerate the live package after changing its custom SQL, configure the
read-only `GHPH_TABLEAU_DATABASE_URL` in `.env`. The converter refreshes PostgreSQL
field types without saving the password:

```powershell
python .\tableau\make_live.py
```

`--offline` preserves cached field types without a database connection.
