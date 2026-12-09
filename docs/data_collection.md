# Data collection plan

## Pull range

The primary experiment uses **20 months per repo**, with `t0 = 2024-11-01 UTC`:

| Purpose | Dates (UTC) | Length |
|---|---|---|
| Predictors | November 1, 2023 through October 31, 2024 | 12 months |
| Observed outcomes | November 1, 2024 through June 30, 2025 | 8 months |
| Full study interval | `[2023-11-01, 2025-07-01)` | 20 months |

A separate 6-month outcome comparison ends at `2025-05-01` exclusive (18 months total). Choose one horizon per experiment and record it; do not mix 6- and 8-month outcomes as interchangeable labels. The 18/24-month feature-window comparisons from the original pitch are deferred and would need earlier data.

Set `repos.history_from` to the actual history start and `snapshot_at` to the actual collection time, not the historical study end. Record endpoint coverage in `ingest_log`. Pull older issues/PRs that overlap the study period, including original creation dates, to reconstruct backlog. API responses can contain later updates; filter timestamps when building features and outcomes.

For the primary neglect label, arrivals are November 2024-March 2025, leaving at least 90 days of follow-up by July 1. Later arrivals are still useful for descriptive charts. See [metrics_plan.md](metrics_plan.md) for exact cohort boundaries and how training/validation/test repositories are separated.

The screening scripts in `test` check candidate eligibility with an 8-month horizon by default (`--outcome-months 6` for the optional comparison). They require 30 human non-merge feature commits from at least 1 human contributor, prefer 10 human outcome requests while accepting a minimum of 5, and apply the repository-type/date/popularity rules in [metrics_plan.md](metrics_plan.md). They save raw feature-commit and request screening responses, reports, and eligible-only lists, but do not upload data to Supabase or establish full dataset readiness. Manually validate tutorial/coursework classification before queueing candidates.

`test/github_pipeline.py` is the next stage: it reuses that cache, collects
missing feature/backlog issues, repository-wide comments, and batched GraphQL
reviews, then loads minimal fields into Postgres. Raw requests and complete
per-repo datasets are saved under the screening run's `collection` directory.
Successful request caches are reused after interruptions. See
[pipeline usage](../test/README.md#collect-and-load-the-selected-repositories).

## Which API

| Option | Verdict | Why |
|---|---|---|
| GraphQL | Default for per-repository screening and authenticated health metadata, commits, and reviews | Requests only the fields the project uses, searches the bounded historical request cohort, and batches reviews across multiple PRs. |
| REST | Repository discovery, full backlog, and repository-wide conversation comments | The repository-wide lists fetch issues and PRs together and retrieve comments without opening every thread. REST also supports unauthenticated health checks on public data. |
| GH Archive (BigQuery event dumps) | **do not use for commits** | Since October 2025, GitHub no longer includes commit details in push events, so commit authors cannot be recovered from the archive for recent months. Needs a Google Cloud account too |
| PyGithub (Python wrapper for REST) | **fine to use** | Actively maintained (2.9.1, April 2026), handles pagination and retries on rate limit errors. Plain `requests` is equally fine and easier to cache |

## Endpoints per repository

| Data | Endpoint | Calls (rough) |
|---|---|---|
| Repo metadata | GraphQL `repository(owner:, name:)` | 1 |
| Default-branch commits | GraphQL `Commit.history(since:, until:)` | commits / 100 |
| Historical screening cohort | GraphQL `search(type: ISSUE)` with separate issue and PR queries, bounded by creation time | results / 100 plus date splits for large cohorts |
| Issues and PRs, recent activity | `GET /repos/{o}/{r}/issues?state=all&since=&per_page=100` | items / 100 |
| Issues and PRs, still open | `GET /repos/{o}/{r}/issues?state=open&per_page=100` (no `since`) | open items / 100 |
| Comments | `GET /repos/{o}/{r}/issues/comments?since=&per_page=100` (whole repo, not per issue) | comments / 100 |
| Releases | `GET /repos/{o}/{r}/releases?per_page=100` | 1 to 2 |
| Tags | `GET /repos/{o}/{r}/tags?per_page=100` | 1 to 2 |
| PR reviews | GraphQL `nodes(ids:)` with `reviews(first: 100)` on each PR | batches of 20 PRs plus additional review pages |

Follow every review and history cursor. Split a screening search when it reaches GitHub's 1,000-result cap and check that paginated totals match GitHub's count. A partial response leaves the repository incomplete. Commit queries use the study bounds and filter returned authored timestamps to the same half-open interval. See [GitHub's comparison of REST and GraphQL](https://docs.github.com/en/rest/about-the-rest-api/comparing-githubs-rest-api-and-graphql-api) and [GraphQL pagination](https://docs.github.com/en/graphql/guides/using-pagination-in-the-graphql-api).

**Why two issue pulls:** `since` on the issues endpoint filters by *last updated* time, not creation time. An issue opened in 2020 that is still open but untouched since would be missed, which undercounts the open backlog at t0. The second pull (all open items, no `since`) closes that gap. Upsert both into the same table.

**Commit fields to keep:** sha, author (account id or email), author date, committer date, and the number of parents (store as `parent_count`; two or more means a merge).

**Tags:** the tags endpoint has no date. Store the date of the tagged commit as `published_at`, or the tag will not count as a release.

**PR merge time:** the issues response includes `pull_request.merged_at`. Check it on one test repo before relying on it; if it is missing, add `GET /repos/{o}/{r}/pulls?state=all&per_page=100`.

Measure API calls, runtime, and storage on a pilot before estimating the full sample. Review pagination and large backlogs can dominate cost; do not assume every repo costs only a few dozen calls.

## Workflow for each teammate

1. Claim a repo from `ghph.ingest_queue` (SQL in [db/README.md](../db/README.md)).
2. Fetch each endpoint and save the raw JSON to `data/raw/{owner}__{repo}/{endpoint}_{page}.json` (gitignored).
3. Load from the saved files into the database with the `ghph_loader` login; set `history_from` and `snapshot_at` on the repo row.
4. Record progress in `ghph.ingest_log`; mark the queue row `done` or `failed`.
5. After a batch, run `select ghph.refresh_rollups();`.

For the maintenance-neglect experiment, the new pipeline instead invokes
`build_study_features` and `build_maintenance_outcomes`, exports `training.csv`,
and uses `study_monthly` for monthly charts. It does not invoke legacy builders
or imply that post-cutoff commits/releases were collected. Missing post-cutoff
commit months remain NULL in the new monthly export.

Never refetch to fix a loading bug; fix the loader and reload from disk.

## Rate limit etiquette

1. Always authenticate (unauthenticated calls get a far lower limit).
2. Read `X-RateLimit-Remaining` and sleep until `X-RateLimit-Reset` when it runs low.
3. No parallel requests on one token; parallelism comes from multiple people.

## Identity and bot handling at load time

1. `author_key` = `gh:<user id>` when GitHub links the commit to an account, otherwise `email:<sha256 of lowercased email>`.
2. Bots are flagged by the database on insert. Add any other automation account you notice by setting `is_bot = true`.
3. When you find that an email identity and an account are the same person, set `canonical_author_id` on the email row to the account row.
4. Store no commit messages, diffs, file lists or comment bodies (500 MB database limit).
