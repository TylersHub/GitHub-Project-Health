# Midpoint pitch feedback

Notes taken during the professor's feedback after the midpoint pitch, grouped by topic, with what we changed.

This is a historical pitch record. The current [metrics plan](metrics_plan.md) uses 12 feature months plus 8 outcome months; its proposed neglect label and new metrics are not all implemented by the SQL described below.

## 1. Use monthly granularity

> Cut by month: over 12 months, how much of a bus factor problem was there each month. Show heatmaps: is commit traffic gradual, or 100 at once and then nothing?

**Done in the database:** `mv_repo_month` has one row per repo per month, including months with zero activity, with commits, active authors, bus factor, top share, open issues and unmerged PRs at month end, first response time, reviewers and releases. `commit_cv` (standard deviation over mean of monthly commits) measures burstiness as a single feature.

**Charts this enables:** repo by month commit heatmap; monthly bus factor line; open PR backlog over time.

## 2. Compare several time windows

> Compare 3, 6, 9, 12, 18 and 24 months, and periods within the 12 months and across 1 to 2 years.

**Done:** window length is part of the key of features, labels and predictions. `ghph.window_metrics(t0, months)` computes the metrics for any window, so one query per window length produces the comparison.

## 3. More than two models

> We need more than two models to compare.

**Done:** a `models` table; predictions accept any registered model.

**Suggested set (team to decide):**

| Model | Algorithm | Features | Why |
|---|---|---|---|
| Naive | rule: days since last commit above a threshold | 1 | the bar every model must beat |
| A | logistic regression | basic (stars, forks, age, open issues, recency) | baseline |
| B | logistic regression | A plus concentration and responsiveness | the main hypothesis |
| C | random forest | same as B | nonlinear effects, feature importance |
| D | gradient boosting | same as B | usually the strongest on tabular data |

Comparing B, C and D on the same features separates "are these features useful" from "is logistic regression the right model".

## 4. Contributor inactivity impact

> If certain contributors become inactive, how much does it affect the project?

**Done:** `ghph.core_departures(t0, before, after)` finds the authors who together wrote half of the human commits before t0, counts how many went silent after t0, and reports the share of earlier work they did. Joining this to the monthly table shows what happened to issue close rates and PR backlog afterward.

## 5. PRs, commits and issue resolution over time

> How many PRs are left unmerged, commits made, how the rate of issues being solved changes.

**Done:** monthly `prs_open_eom`, `prs_merged`, `prs_closed_unmerged`, `issues_opened`, `issues_closed`, `issues_open_eom`.

## 6. Define stagnation (work vs any interaction, busy repos)

> Is stagnation the actual work being done, or any interaction? If a repo grows and there are not enough people to approve PRs and address issues, that could be a false flag.

**Done:** three labels stored side by side, computed by the database so everyone uses the same definition:

| Label | Meaning |
|---|---|
| `stagnant` | no work: fewer than 5 human commits per 12 months and no release, or archived |
| `stagnant_interaction` | no work and almost no community activity (under 10 new issues, PRs and comments per 12 months) |
| `overloaded` | 24 or more new issues and PRs per 12 months but under 25 percent handled: busy, not dead |

Thresholds scale with the label window, so a 6 month label uses half of each bar.

A repo that is `stagnant` but also `overloaded` is the false flag the professor described. Reviewer counts (`pr_reviews`) show whether the bottleneck is approvals.

**Thresholds are a first proposal.** The team must confirm them and run a sensitivity check (for example 3, 5 and 10 commits).

## 7. Data collection: pagination, bulk APIs, Python wrapper, more people

> You do not need a call per commit; fetch up to 100 per request with per_page. Check for a bulk API and a Python wrapper. More than one person should collect data. Start storing now.

**Answer:** see [data_collection.md](data_collection.md). Short version: REST with `per_page=100` and date filters is enough; GraphQL only for PR reviews; GH Archive is not usable for commit details after October 2025; PyGithub is the maintained wrapper. Each teammate collects with their own token through `ghph.ingest_queue`.

## 8. Data cleaning

> How are we cleaning the data?

**Rules (to expand in the cleaning notebook):**

1. Bots: the database flags `[bot]` logins and known automation accounts in `authors.is_bot` on insert; excluded from every human count.
2. Identities: commits without a linked account are keyed by a hash of the lowercased email; when an email and an account are the same person, `canonical_author_id` merges them in every count.
3. Merge commits: derived from the stored parent count and excluded from contributor counts.
4. Squash merges: one commit may represent many; PR counts are reported alongside commit counts.
5. History is pulled from 24 months before t0 to the pull date, plus every issue still open; months outside the pulled range are never used.
6. Snapshot fields (current stars and forks) are not values at t0; treated as such in modeling.
