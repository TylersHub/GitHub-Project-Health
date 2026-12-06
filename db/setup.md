# Set up the Supabase database

## Credentials

The public/anon/publishable API key cannot create these tables. Neither that key nor a service-role key is needed for this SQL-based setup.

For direct administration, use the project's Postgres connection string as the `postgres` user. In Supabase, choose **Connect**, then copy the direct connection or **Session pooler** connection (port 5432). Use the session pooler on an IPv4-only network.

Keep the real connection string in the gitignored local `.env`, under `GHPH_ADMIN_DATABASE_URL`. Include `sslmode=require` and percent-encode reserved characters in the password. Never paste passwords into chat, commit them, or put admin credentials in a shared notebook.

The alternative requires no local credentials: apply the SQL using the project's **SQL Editor**, running as `postgres`.

## Inspect before applying

The older database README described a previously provisioned project. That does not establish what is deployed in your current project. In its SQL Editor, run:

```sql
select current_database(), current_user;
select table_name
from information_schema.tables
where table_schema = 'ghph'
order by table_name;
```

In the Table Editor, select the **ghph** schema, not just `public`. Our tables intentionally live outside the exposed REST schema.

## Apply to an empty project

Run the complete contents of each file, once, in this order:

1. `migrations/001_init.sql`
2. `migrations/002_pitch_feedback.sql`
3. `migrations/003_audit_fixes.sql`
4. `migrations/004_collection_integrity.sql`
5. `migrations/005_maintenance_study.sql`
6. `migrations/006_verified_canonical_humans.sql`

For each of 001-003, wrap the whole file in `begin;` and `commit;` before running it, so a failed statement rolls back that file. Migrations 004-006 already include their transactions.

These are ordered migrations, not repeatable seed scripts. Do not rerun them blindly or drop an existing schema. If some objects already exist, identify the applied migrations first. If existing rows violate migration 004, it fails and rolls back; fix the source/load problem rather than deleting records to make it pass.

Run `verify.sql` afterward. All boolean checks in the last result should be true. The second result lists the actual foreign keys.

Local tests use an embedded PostgreSQL engine, not your hosted Supabase project:

```powershell
Set-Location .\db
npm ci
npm test
```

## Table relationships

| Parent | Child | Relationship / deletion behavior |
|---|---|---|
| `repos` | commits, releases, issues, comments, reviews, features, labels, predictions, ingestion log | One repository has many records; deleting it cascades to its data. |
| `authors` | commits, issue openers, comment authors, reviewers | Numeric identity foreign keys; deleting a referenced identity is blocked. Missing API accounts can remain NULL where supported, never invent a human. |
| `authors` | canonical identity | Optional self-reference for merged identities. Point aliases directly to the final canonical row, not chains. |
| `issues` | `issue_comments` | Composite `(repo_id, issue_number)` key prevents orphan and cross-repository comments. |
| `issues` with `is_pr = true` | `pr_reviews` | Composite key enforces that the parent is a PR in the same repository. |
| `repos` | `ingest_queue` | Optional until the repository is fetched; deletion clears the ID but preserves the queue entry. |
| `repo_features` | `predictions` | Predictions reference the repository, cutoff, and exact feature window used. |
| `models` | `predictions` | A model must be registered before predictions are saved. |

Predictions intentionally do not require a label row: scoring current repositories must work before their future outcomes exist. Feature and label windows remain explicit in the modeling keys.

## Safe loading order

1. Claim a queue entry.
2. Save raw API responses locally.
3. Upsert repository metadata, then author identities.
4. Upsert commits, releases, and issues/PRs.
5. Upsert comments and reviews after their parent issue/PR rows exist.
6. Record ingestion status and mark the queue entry done only after required endpoints are complete.
7. Refresh rollups after a successful batch.

Do not write generated columns: `commits.is_merge`, `pr_reviews.is_pr`, or generated label flags. Supply `parent_count` for commits. `issues.is_draft` is optional current-snapshot PR metadata, not historical readiness.

For every endpoint, populate `ingest_log.coverage_from` (inclusive), `coverage_until` (exclusive), and `pagination_complete` only when the claimed interval is actually covered. `pagination_complete = true` requires status `ok`; reviews also require completing all nested pages. NULL coverage means unknown, not complete. For issue/backlog coverage, the required pull includes older open items as described in the collection plan.

The legacy feature/label builders do not gate on these fields. Migration 005
adds separate `study_features`, `maintenance_outcomes`, builders that enforce
endpoint coverage, and `v_maintenance_training`; it does not change the older
labels. Use `test/github_pipeline.py` for cached collection and loading.

## Access after setup

Use the database README's role-password commands in the SQL Editor to set separate generated passwords for `ghph_loader` and `ghph_tableau`. Do not share the admin login.

Use `GHPH_DATABASE_URL` with the loader role for collection. The Tableau role is read-only. The `ghph` schema remains unavailable to public/anon/authenticated API roles; do not expose it or grant public access to make ingestion work.

With the session pooler, login names include the project ref, for example `ghph_loader.<project-ref>`. Copy the exact host and project ref from your project's Connect dialog, not the old README.

Reference: [Supabase Postgres connections](https://supabase.com/docs/guides/database/connecting-to-postgres).
