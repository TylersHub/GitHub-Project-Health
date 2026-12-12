# GitHub Project Health

Team 4345, CSC 46000 Intro to Data Science, The City College of New York.

**Research question.** Can contributor concentration and bus factor metrics help predict future maintenance neglect in open-source Python repositories?

Many teams depend on libraries maintained by a handful of volunteers. A repository can have thousands of stars while almost all recent work comes from two or three people. We measure that concentration from GitHub activity before a cutoff date (`t0`) and use later issues and pull requests to measure maintenance neglect.

## Approach

1. **Collect** repository metadata, feature-window commits, issues, pull requests, comments, and reviews from the GitHub API. See [the collection plan](docs/data_collection.md).
2. **Store** everything in a hosted Postgres database (see [db/README.md](db/README.md)).
3. **Engineer features** over the 12 months before t0 (November 2023-October 2024): contribution and review concentration, retention, activity, responsiveness, and backlog. Migration 005 computes versioned, coverage-gated measurements in SQL.
4. **Observe outcomes** over the next 8 months (November 2024-June 2025): migration 005 stores maintenance-neglect counts and labels separately from the legacy work/interaction/overload labels. A separate 6-month comparison is optional.
5. **Model** with a dummy reference and two logistic regressions. Model A uses activity and health features. Model B adds concentration and retention.
6. **Check development results** on the 200 original repositories using four folds. The 50 outcome-selected repositories are training-only. Formal evaluation of accuracy, precision, recall, average precision, and ROC AUC requires an independently selected cohort. See [the model results](ml/RESULTS.md).
7. **Visualize** in Tableau: monthly heatmaps, window comparisons, contributor departure impact, model comparison.

Midpoint pitch feedback and how this plan answers it: [docs/pitch_feedback.md](docs/pitch_feedback.md).

See the [metrics plan](docs/metrics_plan.md) for study definitions, collection requirements, and known limitations.

## Team

| # | Name | Role | Main focus | Depends most on |
|---|---|---|---|---|
| 1 | Hurera | Data Engineer | GitHub API and collection | Repository selection |
| 2 | Furkan | Data Analyst | Cleaning and features | Person 1 |
| 3 | Tyler | ML Engineer | Model training | Person 2 |
| 4 | Tasfia | Evaluation Analyst | Model comparison | Persons 2 and 3 |
| 5 | Nicole | BI Developer | Tableau dashboards | Persons 3 and 4 |
| 6 | Zihad | Integration Engineer | Architecture, database, deployment; helps wherever needed | All |

Per the pitch feedback, **everyone helps with data collection**, each with their own GitHub token, using the shared work queue in the database.

## Repository layout

```
db/
  migrations/      numbered SQL files, applied in order (001 to 007)
  README.md        tables, logins, how to connect
docs/
  data_collection.md
  pitch_feedback.md
  metrics_plan.md
ml/               model training, scoring, tests, and results
analyst_cleaned_250/   historical CSV fixture for explicit offline reproduction
test/
  github_pipeline.py   resumable cached collection, Postgres loading, SQL exports
.env.example       copy to .env and fill in (never commit .env)
Dockerfile, docker-compose.yml, docker/   reproducible environment and local warehouse (docs/docker.md)
pipeline/          one-command pipeline runner and health watchlist (docs/pipeline.md)
.github/workflows/ CI on every push; weekly health watch
web/               web front end: FastAPI + React (docs/web.md)
db/tableau/        live Tableau custom SQL; db/seed/ loads model results (docs/tableau_live.md)
```

## Getting started

For the machine learning component, start with the [ML guide](ml/README.md) or open [model results and accuracy](ml/RESULTS.md). Training reads versioned Supabase datasets and publishes results to the warehouse. CSVs are an explicit offline compatibility mode. Saved model artifacts remain local.

To check a single GitHub repository by name or URL, follow the [repository health command guide](ml/REPO_HEALTH.md). For the class presentation, follow the [demo runbook](docs/demo_runbook.md).

The whole pipeline runs with one command and on GitHub Actions: see [automated pipeline](docs/pipeline.md). The web front end runs in Docker at http://localhost:8000: see [web front end](docs/web.md). The warehouse schema is in second normal form: see [normalization](docs/normalization.md). Optional steps to connect Tableau live to the warehouse are in [Tableau live connection](docs/tableau_live.md). The recording checklist for the final demo is [docs/demo_recording.md](docs/demo_recording.md). Workflow, data model and use case diagrams are in [docs/diagrams.md](docs/diagrams.md). The Model A versus Model B significance test is `python -m ml.ab_test`.

1. Get the database passwords and pooler host from Zihad (privately).
2. Copy `.env.example` to `.env` and fill it in.
3. Create a fine grained GitHub token with read access to public repositories and put it in `.env`.
4. Read [db/README.md](db/README.md) before writing any loader or notebook code.

The screener and cache-reusing collector/loader are documented in
[test/README.md](test/README.md). Screening does not itself write to Supabase.

If the database has no tables yet, follow [db/setup.md](db/setup.md). Setup uses the Supabase SQL Editor or an admin Postgres connection, not a public API key.

## Open decisions

| Decision | Status |
|---|---|
| Cutoff and primary collection interval | t0 = Nov 1, 2024; 12 feature months + 8 outcome months, Nov 2023-June 2025 |
| Repository sample | 200+ public Python repos, 200 to 20k stars, created on or before Nov 1, 2023; exclude forks, tutorials, and coursework; at least 30 human non-merge feature commits and 1 human contributor; preferably 10 human outcome requests, minimum 5 (see metrics guide) |
| Label definition and thresholds | Migration 005 stores an 80% maintenance-neglect label. The checked-in ML export uses 70% and records both versions in the audit. |
| Formal model evaluation | Pending an independently selected cohort with enough positive cases. The current report contains development results. |
