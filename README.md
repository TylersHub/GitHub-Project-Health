# GitHub Project Health

Team 4345, CSC 46000 Intro to Data Science, The City College of New York.

**Question:** can contributor concentration and bus factor metrics identify open source Python repositories at risk of becoming stagnant?

Many teams depend on libraries maintained by a handful of volunteers. A repository can have thousands of stars while almost all recent work comes from two or three people. We measure that concentration from GitHub activity before a cutoff date (t0), then test whether it predicts stagnation in the months after t0.

## Approach

1. **Collect** repository, commit, issue, PR, comment, review and release history from the GitHub API (see [docs/data_collection.md](docs/data_collection.md)).
2. **Store** everything in a hosted Postgres database (see [db/README.md](db/README.md)).
3. **Engineer features** over 3, 6, 9, 12, 18 and 24 month windows before t0: bus factor, top contributor share, Gini, retention, burstiness, responsiveness, unmerged PRs. Features and labels are computed inside the database so every notebook uses the same definitions.
4. **Label** each repo after t0 with three definitions: no work, no interaction, and overloaded (busy but falling behind).
5. **Model** with several classifiers, starting from a logistic regression baseline (Model A) against the same model with concentration features (Model B).
6. **Evaluate** with ROC AUC, PR AUC, precision and recall on the stagnant class, on repos and time periods held out from training.
7. **Visualize** in Tableau: monthly heatmaps, window comparisons, contributor departure impact, model comparison.

Midpoint pitch feedback and how this plan answers it: [docs/pitch_feedback.md](docs/pitch_feedback.md).

Proposed metrics, GitHub API feasibility, and deadline priorities: [docs/metrics_plan.md](docs/metrics_plan.md). This guide proposes a maintenance-neglect outcome; it does not change the existing SQL labels.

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
  migrations/      numbered SQL files, applied in order
  README.md        tables, logins, how to connect
docs/
  data_collection.md
  pitch_feedback.md
  metrics_plan.md
.env.example       copy to .env and fill in (never commit .env)
```

## Getting started

1. Get the database passwords and pooler host from Zihad (privately).
2. Copy `.env.example` to `.env` and fill it in.
3. Create a fine grained GitHub token with read access to public repositories and put it in `.env`.
4. Read [db/README.md](db/README.md) before writing any loader or notebook code.

If the database has no tables yet, follow [db/setup.md](db/setup.md). Setup uses the Supabase SQL Editor or an admin Postgres connection, not a public API key.

## Open decisions

| Decision | Status |
|---|---|
| Cutoff date t0 | proposed Nov 2024 (needs 12 months of history before and after) |
| Repository sample | proposed 200+ Python repos, 200 to 20k stars, created before 2022; 10 to 15 well known libraries as case studies |
| Label thresholds | first proposal in the database, team to confirm |
| Models beyond A and B | to choose (suggestions in docs/pitch_feedback.md) |
