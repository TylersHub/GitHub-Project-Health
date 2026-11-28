# Database

Hosted Postgres on Supabase (free plan, us-east-1), project `github-project-health`.
All objects live in schema `ghph`, which is not exposed through the Supabase REST API.
Migrations applied: `001_init`, `002_pitch_feedback`.

## Raw tables (filled by the loader)

| Table | Holds |
|---|---|
| repos | one row per sampled repo; stars and forks are snapshot values, not values at t0 |
| authors | one row per identity, `is_bot` flag; `author_key` is `gh:<id>` or `email:<sha256>` |
| commits | sha, repo, author, timestamps, merge flag (no messages or diffs) |
| releases | releases and bare tags |
| issues | issues and PRs: created, closed, merged, first response |
| issue_comments | repo wide comments (one API call per 100 comments) |
| pr_reviews | PR reviews and reviewer, for "not enough people to approve PRs" |
| ingest_queue | repos to collect and who claimed them |
| ingest_log | loader progress per repo and endpoint |

## Rollups (rebuilt with `select ghph.refresh_rollups();` after each load)

| Object | Grain | Use |
|---|---|---|
| mv_author_month | repo, author, month | contributor activity, departures |
| mv_repo_month | repo, month (last 36 months, zero months included) | heatmaps and trend charts: commits, bus factor, open issues and unmerged PRs at month end, issues closed, first response, reviewers, releases |

## Functions

```sql
-- Metrics for the N full months before t0 (t0 must be the 1st of a month)
select * from ghph.window_metrics('2024-11-01', 3);   -- also 6, 9, 12, 18, 24

-- Core contributors before t0 who went silent after it, and how much of the work they did
select * from ghph.core_departures('2024-11-01', 12, 12);
```

## Modeling tables

| Table | Key | Notes |
|---|---|---|
| models | model_id | add a row for every new model (C, D, ...) before writing predictions |
| repo_features | repo, t0, feature_window_months | data before t0 only |
| repo_labels | repo, t0, label_window_months | data after t0 only; three labels computed by the database |
| predictions | repo, t0, both windows, model, run_id | |
| v_dashboard (view) | repo, t0, windows, model | long format, one view for Tableau |

### Stagnation labels (thresholds are a first proposal, team to confirm)

| Label | True when |
|---|---|
| stagnant | no work: fewer than 5 human commits and no release, or archived |
| stagnant_interaction | no work and fewer than 10 new issues, PRs and comments combined, or archived |
| overloaded | 24 or more new issues and PRs but under 25 percent handled: busy, not dead |

Changing a threshold means a new migration, not a notebook edit.

## Splitting collection across the team

Each teammate runs the loader with their own GitHub token (each token has its own hourly limit).
Claim the next repo like this, so two people never pull the same one:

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
| ghph_loader | read and write rows, refresh rollups | loader, feature and model scripts |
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

## Rules

1. Save raw GitHub API responses to disk first, then load from those files. Never refetch to fix a load bug.
2. Only pull the 24 months around t0 (`since` and `until` on commits, `since` on issues and comments) with `per_page=100`.
3. Schema changes go in a new numbered file in `db/migrations/`.
