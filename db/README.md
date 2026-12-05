# Database

Hosted Postgres on Supabase (free plan, us-east-1), project `github-project-health`.
All objects live in schema `ghph`, which is not exposed through the Supabase REST API.

For a new project or missing tables, follow [setup.md](setup.md), then run [verify.sql](verify.sql).
Migrations run in order: `001_init`, `002_pitch_feedback`, `003_audit_fixes`, `004_collection_integrity`.
The original deployment was documented through 003; inspect your target project rather than assuming any migration is already applied.
Migration 004 enforces parent issue/PR relationships and records collection coverage. Its presence in this repository does not mean it has been applied to Supabase.

## Workflow

```
loader (each teammate)            database                               analysis
---------------------             --------                               --------
claim repo from ingest_queue  ->  raw tables
save raw JSON to disk         ->  repos, authors, commits, issues,
load from disk                ->  issue_comments, pr_reviews, releases
                                  select ghph.refresh_rollups();      ->  mv_repo_month (charts)
                                  select ghph.build_features(t0, n);  ->  repo_features
                                  select ghph.build_labels(t0, n);    ->  repo_labels
                                                                       ->  models write predictions
                                                                       ->  Tableau reads v_dashboard
```

Features and labels are computed **in the database**, from one definition, so every notebook and model sees the same numbers. Do not recompute them in Python.

```sql
select ghph.refresh_rollups();                       -- after every load batch
select ghph.build_features('2024-11-01', w)          -- for w in 3, 6, 9, 12, 18, 24
from unnest(array[3, 6, 9, 12, 18, 24]) w;
select ghph.build_labels('2024-11-01', 12);          -- label window(s) the team picks
```

`t0` must be the first day of a month. Repos whose window is not fully covered by pulled data, or that are younger than the window, are skipped rather than given partial numbers.

## Raw tables (filled by the loader)

| Table | Holds | Loader must set |
|---|---|---|
| repos | one row per sampled repo | `history_from` = the `since` date used for the pull; `snapshot_at` = pull time |
| authors | one row per identity | `author_key` = `gh:<id>` or `email:<sha256 of lowercased email>`; bots are flagged automatically |
| commits | sha, repo, author, timestamps | `parent_count` from the commit's parents (merge detection is derived from it) |
| releases | releases and bare tags | `published_at`; for bare tags use the tagged commit's date |
| issues | issues and PRs | `merged_at` for PRs; `first_response_at` can be left empty (derived) |
| issue_comments | repo wide comments | |
| pr_reviews | PR reviews and reviewer | |
| ingest_queue | repos to collect and who claimed them | |
| ingest_log | loader progress per repo and endpoint | |

Automatic in the database:
1. **Bots:** logins ending in `[bot]` and known automation accounts are flagged on insert.
2. **Merges:** `is_merge` is true when `parent_count > 1`; merges are excluded from contributor counts.
3. **Identities:** when two author rows are the same person, set `canonical_author_id` on one; every rollup counts them as one.
4. **First response:** filled from the first comment or review by a different, non bot person.

## Rollups (rebuilt by `refresh_rollups()`)

| Object | Grain | Use |
|---|---|---|
| mv_author_month | repo, author, month | contributor activity, departures |
| mv_repo_month | repo, month, from `history_from` to the last complete month before the snapshot | heatmaps and trend charts only |

## Functions

| Function | Returns | Notes |
|---|---|---|
| `window_metrics(t0, months)` | metrics for the N full months before t0 | every value uses only data before t0; `window_complete` says whether the window is fully covered |
| `core_departures(t0, before, after)` | authors covering half of commits before t0 who went silent after | `after_window_complete` flags windows that run past the data |
| `build_features(t0, months)` | rows written to `repo_features` | writer login only |
| `build_labels(t0, months)` | rows written to `repo_labels` | writer login only; skips repos whose label window ends after the snapshot |
| `refresh_rollups()` | | writer login only |

Rates (`issue_close_rate`, `pr_merge_rate`) are the share of items opened in the window that were closed or merged before t0. Medians count only responses and closes before t0, which slightly favors fast responders; treat them as lower bounds.

## Modeling tables

| Table | Key | Notes |
|---|---|---|
| models | model_id | add a row for every new model before writing predictions |
| repo_features | repo, t0, feature_window_months | written by `build_features` |
| repo_labels | repo, t0, label_window_months | written by `build_labels`; three labels computed by the database |
| predictions | repo, t0, both windows, model, run_id | must point at an existing `repo_features` row |
| v_dashboard (view) | repo, t0, windows, model | latest run per model, for Tableau |
| v_features_labels (view) | repo, t0, both windows | features next to labels, for analysis before any model exists |

### Stagnation labels

Thresholds are stated per 12 months and scale with the label window (a 6 month window uses half).

| Label | True when (per 12 months) |
|---|---|
| stagnant | fewer than 5 human commits and no release, or archived |
| stagnant_interaction | stagnant and fewer than 10 new issues, PRs and comments, or archived |
| overloaded | 24 or more new issues and PRs, under 25 percent of them handled in the window |

`archived_in_window` uses archived status at snapshot time, since GitHub does not expose the archive date. Thresholds are a first proposal for the team to confirm; changing one means a new migration.

## Splitting collection across the team

Each teammate runs the loader with their own GitHub token. Claim the next repo like this, so two people never pull the same one:

```sql
update ghph.ingest_queue
set status = 'claimed', assigned_to = 'hurera', claimed_at = now()
where full_name = (
    select full_name from ghph.ingest_queue
    where status = 'todo'
    order by full_name
    for update skip locked
    limit 1)
returning full_name;
```

Set `status = 'done'` (or `'failed'` with a `note`) when finished.

## Logins

| Login | Can | Used by |
|---|---|---|
| ghph_loader | read and write rows, run refresh and build functions | loader, feature and model scripts |
| ghph_tableau | read only, 60 second query limit | Tableau, analysis notebooks |
| postgres | everything | migrations only, never shared |

Neither login has a password until the project owner sets one in the Supabase SQL editor:

```sql
alter role ghph_loader  password '<generated password>';
alter role ghph_tableau password '<generated password>';
```

Share passwords privately, never in this repo.

## Connecting

Use the **Session pooler** connection (Supabase dashboard, Connect button, Session pooler).
The direct `db.<ref>.supabase.co` host is IPv6 only on the free plan and most home and campus networks cannot reach it.

| Field | Value |
|---|---|
| Host | from the Connect dialog, looks like `aws-<n>-us-east-1.pooler.supabase.com` |
| Port | 5432 |
| Database | postgres |
| User | `ghph_tableau.oaonrpveswxvnrulwlhu` (login name, a dot, then the project ref) |
| SSL | required |

```python
import os
import sqlalchemy as sa
engine = sa.create_engine(os.environ["GHPH_DATABASE_URL"])
```

Copy `.env.example` to `.env` and fill it in. `.env` is gitignored.

## Free plan limits to respect

1. 500 MB database size. Store metadata only: no commit messages, diffs, file lists or comment bodies.
2. Projects pause after a week of low activity. Run a query at least weekly, and check it is awake before any demo.
3. No automatic backups on the free plan. The raw JSON files on disk are the backup; keep them.

## Rules

1. Save raw GitHub API responses to disk first, then load from those files. Never refetch to fix a load bug.
2. Pull from 24 months before t0 up to the pull date, with `per_page=100` (see [docs/data_collection.md](../docs/data_collection.md)).
3. Schema changes go in a new numbered file in `db/migrations/`.
