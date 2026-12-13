# Repository eligibility screener

Both `github-extract.py` and `github-extract-v2.py` run the same screener.
Rules come from `docs/metrics_plan.md` and the proposed sample in the root README:

- Public repositories with Python as their primary language; exclude forks,
  tutorials, and coursework.
- **200-20,000 current stars**, created **on or before November 1, 2023**, and
  existing at the start of the feature window (midnight UTC for the default).
- At least **30 human non-merge commits** and **1 human contributor** during
  the feature window, from the recorded default branch.
- Default cutoff: **2024-11-01 UTC**. Features cover **2023-11-01 through
  2024-10-31**, followed by an **8-month** outcome ending **2025-06-30**:
  20 months total. Eligible outcome arrivals cover **2024-11-01 through
  2025-03-31**, reserving at least 90 days of follow-up.
- Preferably **10 human-opened issues and PRs combined** in that arrival cohort;
  **5 is the hard minimum**, with the complete selected outcome period elapsed.

These are project sampling choices, not scientifically established cutoffs.
Tutorial/coursework detection uses case-insensitive keywords in the name,
description, and topics; manually review candidates and rejections because
metadata can be missing or misleading. A single contributor is allowed.
The 80% neglect threshold is an outcome label, **not** an eligibility filter.

## Run from the repository root (PowerShell)

```powershell
python -m pip install -r .\test\requirements.txt
# Add GITHUB_TOKEN to the repository .env (never commit it).
python .\test\github-extract.py
# Small pilot instead of the default 200-eligible target:
python .\test\github-extract.py --target 10 --limit 50
python .\test\github-extract-v2.py --repo pallets/flask --repo psf/requests
# Optional separate 18-month experiment: 12 feature months + 6 outcome months.
python .\test\github-extract.py --target 10 --limit 50 --outcome-months 6
python -m unittest discover -s .\test -p "test_*.py"
```

Screening defaults to GraphQL for repository metadata, default-branch commits, and the date-bounded outcome request cohort. Candidate discovery uses REST search. Use `--transport rest` for the original REST screening path. Screening still writes the same `repo.json`, `commits_*.json`, and `issues_*.json` layout for the collector. Use a fresh output directory for each screening run. The report lists REST requests, GraphQL requests, and GraphQL points separately.

The scripts read `GITHUB_TOKEN` from the process environment first, then the
repository-root `.env`, then `test\.env` as a fallback. File lookup is relative
to the scripts, not the current working directory. Quoted values are supported;
unrelated settings are not added to the process environment.
Use `--cutoff YYYY-MM-DD` (first day of a month) to change t0,
`--outcome-months 6|8` to select one horizon for the entire batch, and `--output DIRECTORY` to choose
the output directory. Default output is a unique directory under the gitignored
`data/raw/screening/`, containing raw endpoint pages and these files:

- `report.json`: every screened repo, including rejected, insufficient-evidence,
  and error results; target, achieved count, shortfall, and run status.
- `eligible_repos.json`: only eligible repo records, with the study windows,
  sampling rules, target status, and limitations.
- `eligible_repos.txt`: only eligible `owner/repo` names, one per line,
  suitable for handing to the full-collection queue workflow.

Automatic discovery defaults to `--target 200 --limit 1000`: it continues past
rejected candidates until it finds 200 distinct eligible repositories or reaches
the candidate budget/search exhaustion. `--limit` caps candidates, not eligible
repos, and must be at least the target. Search pages are fetched as needed.
Explicit `--repo` batches screen all supplied names unless `--target` is supplied.
Repository names are deduplicated case-insensitively, including canonical names
returned after redirects.

Files are replaced atomically individually after each completed repo. Ctrl+C
preserves finished results, but does not resume automatically; a new invocation
uses a new output directory by default. Exit codes: `0` for success, `1` for API
or discovery errors, `2` for a target shortfall (also invalid CLI arguments), and
`130` for interruption. A shortfall is never filled with unqualified repos.
Check both `run_complete` and `target_reached`; an exhausted search can complete
without meeting the target. No actual 200-repo list exists until screening runs.

No database connection or admin credentials are used.

For the optional 6-month horizon, the outcome ends at **2025-05-01 exclusive**.
Arrivals must be before **2025-01-31 UTC**: three calendar months can be fewer
than 90 days, so the exact-day guard trims the cohort. Reports record the cutoff,
feature length, label horizon, cohort boundary, and follow-up requirement.
Do not mix 6-month and 8-month outcomes as interchangeable labels.

Reports distinguish `eligible`, `ineligible`, `insufficient_evidence`, and
`error`, with reasons, feature commit/contributor counts, and separate issue/PR
counts. `preferred_outcome_evidence` marks 10+ qualifying requests; 5-9 still
qualify toward the target and are marked minimum-only. The flag is informational,
not a selection ranking. Errors produce a nonzero
exit code; incomplete pages never become zero activity. Pagination follows
GitHub's next links. Requests are serial, with bounded rate-limit/server retries.
Search returns a stars-ranked batch of up to 1,000 candidates, not an exhaustive
or representative sample; use explicit repos for case studies outside discovery.
The same eligibility rules still apply to explicit repos.
The minimum outcome-request count restricts the study to repositories with
measurable demand; it does not produce a representative sample of all Python
repositories or select a healthy/stagnant class.

**Eligible means a candidate for full collection, not ready for modeling or healthy.**
The screener collects feature-window default-branch commits for the activity check,
excluding merges, bots, and unlinked/unknown authors. Contributor counts use
linked GitHub account IDs; no names or emails are treated as verified humans.
It follows every commit page rather than stopping at 30, and saves raw pages.
It does not collect comments, reviews, lifecycle events, or all other history.
Full dataset completeness must be verified before computing features or neglect labels.
Unknown/deleted opener identities are excluded, not assumed human. Current
archive status is recorded but never used to reject a repository or infer its
historical outcome. Current stars describe sampling time, not historical
popularity. No existing database label or SQL definition is changed.

## Collect and load the selected repositories

The next-stage `github_pipeline.py` reuses screening data and fetches only the
additional endpoint data required by the study. It does not train a model.

```powershell
python -m pip install -r .\test\requirements.txt
$screening = (Get-ChildItem .\data\raw\screening -Directory |
    Sort-Object Name -Descending | Select-Object -First 1).FullName

# Five varied eligible repos; replace names if they are absent from your list.
python .\test\github_pipeline.py --screening-dir $screening --migrate `
    --repo ActivityWatch/activitywatch --repo nginx-proxy/nginx-proxy `
    --repo confident-ai/deepeval --repo pallets/click --repo getpelican/pelican

# After validating the pilot, process every repo in eligible_repos.json.
python .\test\github_pipeline.py --screening-dir $screening

# Repeat loading/building from completed datasets without calling GitHub.
python .\test\github_pipeline.py --screening-dir $screening --load-only
```

Configure `GHPH_DATABASE_URL` with the loader role and TLS. `--migrate` additionally
requires `GHPH_ADMIN_DATABASE_URL` and only applies missing migrations 005-006;
migrations 001-004 must already exist. Credentials are never printed. The
pipeline uses a direct Postgres connection, not the public Supabase REST API.

`--collect-only` saves datasets without connecting to Postgres. `--limit N`
processes a smaller subset. `--max-db-mb` can lower the default 450 MiB safety
threshold but cannot raise it. API calls are serial, rate-limit-aware, and cached
by their complete request parameters. GraphQL review batches paginate every
nested connection; partial/error responses never count as complete.

The collector reuses all feature commit pages and outcome request pages. It
adds pre-cutoff updated issues plus old open backlog, repository-wide comments,
and GraphQL review metadata/merge timestamps for relevant PRs. Study events are
filtered to the half-open feature/outcome intervals. It does not fetch optional
post-cutoff commits, releases/tags, timeline events, or inline review comments.
The metrics plan defines interaction using conversation comments and submitted
reviews; exact historical close/reopen status remains an explicit approximation.

Outputs under the screening run's `collection` directory:

- `http_cache`: successful raw API response envelopes with pagination information;
  no authorization headers or credentials.
- `<owner>__<repo>\dataset.json`: completed, reduced-field dataset and coverage.
- `pipeline_progress.json`: per-repo status/counts, invocation API cost, timing,
  database size, and label counts.
- `training.csv`: SQL-generated numeric predictors and **separately named outcome
  columns**, only where coverage and label sample size are sufficient.
- `features.csv` and `labels.csv`: separate model-input and target files joined
  by `repo_id`; do not use that ID as a predictor.
- `training_manifest.json`: the predictor allowlist, target definition,
  grouping column, and study bounds.
- `monthly.csv`: 20-month activity/backlog chart data. Months without commit
  coverage contain NULL/empty commit values, never invented zeros.

Per-repo transactions upsert by GitHub keys, preserve manual canonical/bot
corrections, enforce parent-child relationships, and update queue/coverage logs.
Repeated loading does not duplicate rows. Run the same command after interruption
to reuse completed requests/datasets; it can reload already completed repos
safely. Only selected eligible repos are imported, not rejected screening caches.

Migration 005 keeps legacy labels unchanged and creates `study_features`,
`maintenance_outcomes`, `v_maintenance_training`, and `study_monthly`. Unknown
accounts are never guessed human. Rates with no denominator are NULL, and
missing endpoint coverage invalidates a feature/label rather than becoming
healthy or zero risk.

For training, use only pre-cutoff numerical feature columns: exclude repository
IDs/names, version strings, **all outcome eligible/neglected counts and rates**,
`maintenance_neglected`, and sensitivity labels from predictors. Keep labels
separate, split by repo, and inspect class counts before claiming model quality.

## Clean the current analyst dataset

`github_cleaning.py` implements the validation/join stage described in the
analyst handoff against current Supabase records, rather than the handoff's
older 200-repository CSV snapshot. Bot/unknown-identity filtering, explicit
canonical identity handling, merge exclusion, and pre-cutoff event filtering
already happen in the loader and SQL migrations 005-006.

```powershell
python .\test\github_cleaning.py `
    --screening-dir .\data\raw\screening\20261206T000613958311Z `
    --screening-dir .\data\raw\screening\enrichment_70
python -m unittest discover -s .\test -p "test_github_cleaning.py"
```

Reading the source measurements uses a consistent read-only transaction.
After validation, the default command persists an immutable cleaned snapshot
and its manifest in Supabase (migrations 007/008 must already be applied).
Invalid IDs, duplicates, incomplete
coverage, unexpected feature keys, nonfinite/nonnumeric values, inconsistent
counts/rates, or incorrect labels stop the operation instead of silently dropping
rows. Valid unavailable features remain NULL; zeros and legitimate negative
backlog growth remain unchanged. No global imputation, scaling, outlier removal,
identity guessing, database label changes, or model fitting occurs.

With optional `--output DIRECTORY`, CSV exports are also written:
`ghph_cleaned.csv` (one repo per row), `features.csv`, `labels.csv`,
`ghph_outcome_audit.csv`, and `cleaning_manifest.json`. Only the manifest's
41 `predictor_columns` are model inputs, not IDs, names, dates, outcome evidence,
or sample provenance. The default threshold is **70%**, without modifying the
original stored **80%** labels. Use `--threshold-percent 80` for a separate
sensitivity snapshot, not for the 70% ML trainer.
`--csv-only --output DIRECTORY` retains the historical read-only export mode.
The manifest identifies the target threshold and the audit
retains both thresholds for comparison. Outcome-selected enrichment membership
is also in the audit: the combined sample is not an unbiased evaluation set.
Fit any needed imputers/scalers on training repositories only after splitting.

## Descriptive outcome-period activity

```powershell
python .\test\github_activity.py --screening-dir .\data\raw\screening\YOUR_RUN
```

This separately fetches missing outcome-period commits for every selected repo,
following all pages on the recorded default branch. It counts linked human
authors, excludes merges/bots/unknown identities, and uses **committer timestamps**
to align with GitHub's history date filter. It does not update Supabase or alter
the maintenance-neglect labels.

The user-approved descriptive categories use average commits per 90 days across
the entire outcome interval: **very low <5, moderate >=5 and <90, high >=90**.
For November 2024-June 2025 (242 days), those correspond to **0-13, 14-241,
and 242+** human non-merge commits. These are activity proxies, not validated
staleness/abandonment labels or activity specifically in the final 90 days.

`activity\activity_report.json` records definitions, per-repo monthly counts,
coverage, excluded counts, API cost, and category totals; `activity\activity.csv`
is the flat per-repo summary. Successful requests and completed repo results are
cached for resumption. Errors remain unknown, never zero activity. Archive status
is reported separately at the original screening snapshot, not inferred for
the historical outcome period. History that was subsequently rewritten or
deleted cannot be recovered by this collector.

## Outcome-selected enrichment sample

```powershell
python .\test\github_enrichment.py --exclude-screening-dir .\data\raw\screening\ORIGINAL_RUN --output .\data\raw\screening\enrichment_70 --target 50
```

This searches for **new** repositories meeting the existing eligibility rules
and **at least 70%** neglected requests. It excludes original repository IDs and
names, uses the original study dates, and retains the five-request minimum.
Searches prioritize repos last pushed near the outcome period, then search
older and newer pushes; oversized search shards are split to avoid GitHub's
1,000-result cap. Metadata exclusions still require manual review.

Closed/merged-at-day-90 counts provide a cheap upper bound: impossible positives
are rejected without downloading their full feature histories or interactions.
Possible positives get the existing feature-activity check and paginated
conversation comments plus GraphQL reviews. Bot/self/late responses do not
count. Missing pages remain errors; every accepted repo has request-level
evidence in `neglect_evidence.json`. Historical reopening is still approximate.

Run the identical command to resume cached requests and completed candidates.
The default `--transport auto` alternates REST and GraphQL eligibility checks
while both budgets are available, and selects the available budget when one is
waiting for reset. `--transport graphql` explicitly uses GraphQL for repository
metadata, separate issue/PR searches, default-branch feature commits, conversation
comments, and reviews. Repository discovery uses the separate REST search budget.
GraphQL searches paginate and split date ranges above 1,000 matches; missing nodes,
nonadvancing cursors, and count mismatches are errors, never zero activity.
Transport does not change the eligibility or outcome definitions. Reports expose
per-resource request counts separately from GraphQL points, and prior invocations
remain in the progress history. Cached rate-limit snapshots are never reused.
Before full screening, a single GraphQL query checks historical cohort issue/PR
counts for up to **10 repos** (`--prefilter-batch-size 10`, or `0` to disable).
These totals include all opener types: fewer than five total requests proves
that five human requests are impossible. Five or more is **not** a pass; every
survivor still receives full metadata, identity, feature and neglect checks.
Missing/partial batch data falls back to full screening, never zero requests.
If GraphQL is waiting for reset, this optimization is bypassed so REST can
continue. Prefilter-only rejections explicitly retain unknown human counts and
incomplete cohort coverage; `demand_prefilter_rejections` tracks them separately.
Accepted automated positives are independently recounted from saved commit,
request, comment and review evidence before inclusion and again on resumption.
Optional `manual_review.json` uses a `reviews` object keyed by lowercase
`owner/repo`, with `decision` (`approved` or `excluded`) and `reason`. Excluded
educational candidates are removed and replenished; the report separately
records `manually_reviewed_eligible_count`. New candidates remain pending manual
type review, so automated completion alone is not final sample acceptance.

`report.json` records all decisions and progress; `eligible_repos.json` and
`eligible_repos.txt` contain verified positives only. Reaching 50 is not
guaranteed if the eligible search universe has too few; no rule is relaxed to
fill the list. This does **not** upload to Supabase or overwrite the original
80% target. Full feature collection is separate from verifying this outcome.

**This is outcome-selected enrichment, not a representative sample.** Use one
consistent target definition across the eventual model dataset. Retain an
independently sampled evaluation set; do not infer population neglect prevalence
or report unbiased performance from a deliberately enriched holdout.
