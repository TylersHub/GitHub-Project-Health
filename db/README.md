# Database

Hosted Postgres on Supabase (free plan, us-east-1), project `github-project-health`.
All objects live in schema `ghph`, which is not exposed through the Supabase REST API.

For a new project or missing tables, follow [setup.md](setup.md), then run [verify.sql](verify.sql).
Migrations run in order: `001_init`, `002_pitch_feedback`, `003_audit_fixes`, `004_collection_integrity`, `005_maintenance_study`, `006_verified_canonical_humans`.
The original deployment was documented through 003; inspect your target project rather than assuming any migration is already applied.
Migration 004 enforces parent issue/PR relationships and records collection coverage. Its presence in this repository does not mean it has been applied to Supabase.
Migration 005 adds positively identified human accounts, coverage-gated study
features, and a separate maintenance-neglect outcome. Inspect the target rather
than assuming that any migration is applied.
Migration 006 allows an explicitly verified canonical human to resolve an
otherwise unknown/email identity; it does not guess identity matches.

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
select ghph.build_features('2024-11-01', 12);        -- Nov 2023-Oct 2024 predictors
select ghph.build_labels('2024-11-01', 8);           -- Nov 2024-June 2025; LEGACY labels only
```

The current plan covers 20 months: 12 feature months and 8 outcome months.
The functions above are legacy builders and must not be used for the new target.
Use migration 005's functions instead:

```sql
select ghph.build_study_features('2024-11-01');
select ghph.build_maintenance_outcomes('2024-11-01', 8);
select * from ghph.v_maintenance_training;
```

Both builders accept an optional final `bigint[]` of repository IDs, limiting
changes to that batch. Missing endpoint coverage produces unavailable features
or NULL labels, never healthy/zero-risk defaults. `study_features` stores named
numerical metrics and sample sizes; `maintenance_outcomes` stores issue/PR
eligible and neglected counts, the rate, horizon, and `maintenance-neglect-v1`
target definition. The existing `repo_features`, `repo_labels`, and prediction
relationships retain their legacy meanings.

`v_maintenance_training` exposes numerical predictors followed by separately
named outcome fields. Exclude **all outcome counts/rates/labels**, repository
identifiers, and definition/method strings from model inputs. Split by repo.
Current stars/forks are intentionally absent from the new predictors.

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

The new study functions use `authors.is_human` as well as `is_bot` and canonical
identities. The loader sets `is_human` only for an API-identified User account.
Unlinked commits retain hashed email/unknown identities but do not become
verified human contributions automatically. No names/emails are guessed to be
duplicate people.

## Cached collection and loading

`test/github_pipeline.py` connects using `GHPH_DATABASE_URL` and requires TLS
on the client-to-pooler connection. `--migrate` uses `GHPH_ADMIN_DATABASE_URL`
only to apply missing migrations 005-006; data loading never falls back to admin.
Run a pilot as described in [test/README.md](../test/README.md).

The pipeline reuses screening commits and outcome requests, backfills feature
issues and old open backlog, fetches repository-wide comments, and batches PR
review connections through GraphQL with per-PR pagination. It saves each
successful request before loading, uses per-repo transactions and repeatable
upserts, and marks `ingest_queue` done only after loading every required endpoint.
Advisory locks and queue ownership prevent two workers claiming the same repo.

Coverage endpoint names are `commits_features` (feature year only), `issues`,
`comments`, and `reviews` (the study interval including backlog context).
Raw metadata bodies, messages, and diffs are never inserted into Postgres.
The loader stops at a conservative 450 MiB database-size safety threshold.
Use `--load-only` to reload saved datasets without GitHub API calls.

For monthly charts use `ghph.study_monthly(repo_id, '2024-11-01', 8)`.
Uncollected post-cutoff commit months are **NULL**, not zero. The initial
collector does not fetch optional post-cutoff commits, releases, timeline events,
or historical approval-state reconstruction. Its historical item status uses
the latest closure timestamp and is explicitly approximate.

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

These are the **legacy implemented definitions**, not the unanswered-request
outcome. `repo_labels` stores legacy observed outcomes; `predictions` stores
legacy model estimates. Migration 005 stores the new target separately in
`maintenance_outcomes`. Do not mark repository metadata as a known future class
or treat a screening eligibility result as a label. A future model integration
must identify which target its predictions represent.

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
2. For the primary experiment, collect `[2023-11-01, 2025-07-01)` plus older backlog context, with `per_page=100`. Keep the actual pull date separate from study bounds (see [docs/data_collection.md](../docs/data_collection.md)).
3. Schema changes go in a new numbered file in `db/migrations/`.
