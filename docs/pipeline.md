# Automated pipeline

One command runs the project's steps in order, stops at the first failure, and saves a record of the run. GitHub Actions runs it automatically.

```mermaid
flowchart LR
    T[tests] --> S[screen] --> C[collect] --> L[load] --> K[clean] --> TR[train] --> AB[abtest] --> H[health]
    L -. warehouse .-> DB[(Supabase ghph)]
    H -. report .-> R[summary.csv]
```

## Stages

| Stage | What it does | Script it runs | Needs |
| --- | --- | --- | --- |
| `tests` | All three test suites, so a broken change stops the run | `unittest`, `node --test` | `npm ci` in `db/` |
| `screen` | Finds eligible repositories | `test/github-extract.py` | `GITHUB_TOKEN` |
| `collect` | Downloads study data from GitHub into the saved cache | `test/github_pipeline.py --collect-only` | `GITHUB_TOKEN`, `--screening-dir` |
| `load` | Loads saved data into the warehouse, no GitHub calls | `test/github_pipeline.py --load-only` | `GHPH_DATABASE_URL`, `--screening-dir` |
| `clean` | Exports the cleaned dataset from the warehouse | `test/github_cleaning.py` | `GHPH_DATABASE_URL`, `--screening-dir` |
| `train` | Trains the dummy, Model A and Model B | `ml/train.py` | nothing |
| `abtest` | Bootstrap test of Model B against Model A | `ml/ab_test.py` | nothing |
| `health` | Scores every repository in `pipeline/watchlist.txt` | `ml/health.py` | `GITHUB_TOKEN` for busy repositories |

The runner always runs stages in the order above, whatever order you type them in. `--stages all` runs everything except `screen`, because screening picks a new sample.

## Run it yourself

From the repository root, after installing the packages (`pip install -r ml/requirements.txt` and `npm ci` in `db/`):

```bash
# Retrain and retest from the checked-in data. No secrets needed.
python -m pipeline.run --stages tests,train,abtest

# Score the watchlist with a freshly trained model.
python -m pipeline.run --stages train,health

# Rebuild from the saved GitHub caches without calling GitHub.
python -m pipeline.run --stages load,clean,train,abtest \
    --screening-dir data/raw/screening/20261206T000613958311Z \
    --screening-dir data/raw/screening/enrichment_70

# See the commands without running anything.
python -m pipeline.run --stages all --screening-dir data/raw/screening/20261206T000613958311Z --dry-run
```

With Docker: `docker compose run --rm app python -m pipeline.run --stages tests,train,abtest`.

Each run writes `pipeline/runs/<UTC time>/manifest.json` with the git commit, every command, its timing and its outputs, plus `ab_test.txt` and `health/summary.csv` when those stages ran. The folder is excluded from Git.

## Put a new repository through the pipeline

The full study took about 16 hours to collect (250 repositories, 20 months each). One new repository takes minutes: the `health` stage downloads only that repository's history, computes the same features with the same SQL in a local database, and scores it with the freshly trained models.

```bash
docker compose build
docker compose up -d warehouse          # live Postgres container with the warehouse schema
docker compose ps                       # warehouse shows "running (healthy)"
docker compose run --rm app python -m pipeline.run --stages tests,train,abtest,health --repo OWNER/REPO
```

Put `GITHUB_TOKEN` in `.env` first, or GitHub may rate limit a busy repository.

What the repository needs:

| History | What you get |
| --- | --- |
| Under about 3 months | Health status "insufficient evidence": no request has had its 90-day follow-up yet |
| 3 to 12 months | Observed health (share of requests left unanswered), no model score |
| 12 months or more, Python, 200 to 20,000 stars, 30+ human commits in the last year, not archived | Observed health and Model A and Model B scores |

The outputs land in `pipeline/runs/<UTC time>/health/`, mounted from the container to your machine:

- `summary.csv`: one row per repository with health status and both model scores.
- `metrics.csv`: the same plus every measured feature.
- `tableau_compare.csv`: the new repository next to the 250 study repositories (with their development scores), one table for Tableau. Use the `group` column to tell them apart.

In Tableau: **Connect › Text file › `tableau_compare.csv`**. Useful sheets: `issue_no_response_30d_fraction` against `days_since_last_commit` coloured by `group`; `model_b_score` by `repository` with a reference line at 0.5; a text table filtered to `group = New repository`.

## GitHub Actions

| Workflow | When | Stages | Secrets |
| --- | --- | --- | --- |
| `CI` (`.github/workflows/ci.yml`) | Every push and pull request | `tests,train,abtest` | none |
| `Health watch` (`.github/workflows/health-watch.yml`) | Mondays 13:17 UTC, or by hand from the Actions tab | `train,health` by default; any stages by hand | `GH_API_TOKEN` (optional), `GHPH_DATABASE_URL` (load only) |

Each run shows a stage table, the A/B test result and the watchlist scores on its summary page, and keeps the run folder and trained models as a downloadable artifact.

To add secrets: repository **Settings › Secrets and variables › Actions › New repository secret**. `GH_API_TOKEN` is a fine grained token with read access to public repositories; without it the workflow uses its own token. `GHPH_DATABASE_URL` is the `ghph_loader` connection string, never the admin login.

## What stays manual

- `collect`, `load` and `clean` read the saved screening caches under `data/raw/screening/`, which are kept out of Git. Run those stages on a machine that has the caches, or on a self-hosted Actions runner.
- The 50 outcome-selected enrichment repositories were picked by hand. Automated screening finds new candidates but does not replace that choice.
- The study window is fixed at a November 1, 2024 cutoff, so rerunning the study stages reproduces the same results. The weekly health check is the part that tracks repositories as they change, using the current month as its cutoff.
