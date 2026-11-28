# Data collection plan

## Which API

| Option | Verdict | Why |
|---|---|---|
| REST API with `per_page=100` | **use for almost everything** | Lists return up to 100 items per call; commits accept `since` and `until`, issues and comments accept `since`, so we only pull the 24 months around t0 |
| GraphQL API | **use only for PR reviews** | REST needs one call per PR for reviews; one GraphQL query can return 100 PRs with their reviews. Limits: 100 items per connection, 5,000 points per hour |
| GH Archive (BigQuery event dumps) | **do not use for commits** | Since October 2025, GitHub no longer includes commit details in push events, so commit authors cannot be recovered from the archive for recent months. Needs a Google Cloud account too |
| PyGithub (Python wrapper for REST) | **fine to use** | Actively maintained (2.9.1, April 2026), handles pagination and retries on rate limit errors. Plain `requests` is equally fine and easier to cache |

## Endpoints per repository

| Data | Endpoint | Calls (rough) |
|---|---|---|
| Repo metadata | `GET /repos/{owner}/{repo}` | 1 |
| Commits | `GET /repos/{o}/{r}/commits?since=&until=&per_page=100` | commits / 100 |
| Issues and PRs | `GET /repos/{o}/{r}/issues?state=all&since=&per_page=100` (PRs carry `pull_request.merged_at`) | items / 100 |
| Comments | `GET /repos/{o}/{r}/issues/comments?since=&per_page=100` (whole repo, not per issue) | comments / 100 |
| Releases | `GET /repos/{o}/{r}/releases?per_page=100` | 1 to 2 |
| Tags | `GET /repos/{o}/{r}/tags?per_page=100` | 1 to 2 |
| PR reviews | GraphQL `pullRequests(first: 100) { reviews(first: 20) }` | PRs / 100 |

A typical sampled repo costs about 20 to 60 calls. At 5,000 REST calls per hour per token, one person covers roughly 100 to 200 repos an hour. Six people with six tokens cover the whole sample in about an hour.

Verify `pull_request.merged_at` appears in the issues response on a test repo before relying on it; if it does not, add `GET /repos/{o}/{r}/pulls?state=all&per_page=100`.

## Workflow for each teammate

1. Claim a repo from `ghph.ingest_queue` (SQL in [db/README.md](../db/README.md)).
2. Fetch each endpoint and save the raw JSON to `data/raw/{owner}__{repo}/{endpoint}_{page}.json` (gitignored).
3. Load from the saved files into the database with the `ghph_loader` login.
4. Record progress in `ghph.ingest_log`; mark the queue row `done` or `failed`.
5. After a batch, run `select ghph.refresh_rollups();`.

Never refetch to fix a loading bug; fix the loader and reload from disk.

## Rate limit etiquette

1. Always authenticate (unauthenticated calls get a far lower limit).
2. Read `X-RateLimit-Remaining` and sleep until `X-RateLimit-Reset` when it runs low.
3. No parallel requests on one token; parallelism comes from multiple people.

## Bot and identity handling at load time

1. `author_key` = `gh:<user id>` when GitHub links the commit to an account, otherwise `email:<sha256 of lowercased email>`.
2. `is_bot` = true when the login ends in `[bot]` or is in the known automation list.
3. Store no commit messages, diffs, file lists or comment bodies (500 MB database limit).
