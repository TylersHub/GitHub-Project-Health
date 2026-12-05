# Project health: metrics and feasibility

## What we are studying

**Research question:** does concentrated contribution and review activity predict future maintenance neglect or growing backlog in public Python repositories?

A bus factor of 1 does not automatically mean a project is unhealthy. A solo maintainer can respond quickly and maintain a useful, stable library. Measure dependency risk alongside development activity, responsiveness, and unresolved demand.

**GitHub's API provides the core data needed for this project.** Our database already has tables for the required inputs, but several calculations still need SQL implementation. Complete collection and enough labeled examples must be verified before claiming that a predictive model is reliable.

This document is a proposed measurement guide, not a database migration. The existing SQL labels and pitch-feedback notes still describe the earlier commit/release-based definition. Do not silently interpret the existing `stagnant` column as the new outcome proposed below.

## Measurement rules

Start with one cutoff and one main window for the deadline version:

| Setting | Recommendation |
|---|---|
| Cutoff `t0` | Proposed November 1, 2024, midnight UTC |
| Main feature window | The 12 calendar months before `t0`, excluding `t0` |
| Recent activity window | The 90 days before `t0` |
| Retention comparison | The recent 90 days versus the immediately preceding 90 days |
| Outcome window | The 12 calendar months beginning at `t0` |

Use only events before `t0` for predictors. A later response, closure, review, or merge cannot improve a pre-cutoff feature. Outcomes must have complete follow-up.

Exclude known bots from human counts, exclude merge commits from contribution counts, and combine known duplicate author identities. Use default-branch commit history consistently and record the branch collected. Squash merges compress contributions, so commit counts are not a complete measure of effort.

Store sample sizes beside rates and medians. A ratio with an empty denominator is unavailable (`NULL`), not zero risk. A genuinely empty active-contributor count is zero. Unknown author identities must not automatically be classified as human.

## 1. Contribution concentration and activity

Use the main feature window unless a different window is specified.

| Metric | Exact definition | Why measure it? |
|---|---|---|
| **BF80** | Rank human authors by non-merge commit count; take the fewest authors whose cumulative commits reach at least 80% of all qualifying commits. | Measures contribution concentration, not actual knowledge or replaceability. |
| **Top contributor share** | Largest author's qualifying commit count divided by all qualifying commits. | Measures reliance on the busiest contributor. |
| **Active contributors, 90 days** | Distinct human authors of non-merge commits in the recent 90 days. | Measures the recently active team. |
| **Contributor retention** | Authors active in both consecutive 90-day periods divided by authors active in the earlier period. | Measures contributor continuity. |
| **Days since last commit** | Days between `t0` and the latest human non-merge commit before it. | Measures inactivity, not necessarily abandonment. |

BF80 and top share are unavailable when there are no qualifying commits. If no earlier commit was collected, commit recency is unknown; do not invent a large value.

## 2. Issues, backlog, and maintenance responsiveness

Use human-opened items. Keep issues and PRs separate: GitHub's issues API returns both.

| Metric | Definition at `t0` | Interpretation |
|---|---|---|
| **Open issue count** | Issues created before `t0` that were still open at `t0`. | Unresolved demand; raw size alone does not establish poor health. |
| **Open issue age** | Median days since creation among open issues; also report the fraction older than 90 days. | Distinguishes new requests from longstanding backlog. |
| **Issue closure time** | Median creation-to-closure duration for issues opened in the feature window and closed before `t0`. | Speed for completed requests. |
| **Issue closure fraction** | Issues opened in the feature window and closed before `t0`, divided by all issues opened in that window. | Context for closure-time medians. |
| **No human response within 30 days** | Share of eligible items receiving no comment or submitted review from another human within 30 days of creation. | Observable lack of interaction. |
| **Backlog growth** | Open count at period end minus open count at period start; show monthly trends. | Whether unresolved demand is accumulating. |

For the 30-day rate, include only items opened in the feature window at least 30 days before `t0`. Report issues and PRs separately. Items too new to evaluate must not count as unanswered.

Always pair completed-only medians with completion fractions and unresolved counts. Quickly closing two easy issues must not hide 100 unresolved ones. Closure also does not necessarily mean a bug was fixed.

Another human's response is not proof of a maintainer response: historical maintainer membership and permissions are not stored. Longstanding feature requests can be intentionally open. Interpret aged backlog together with responses and throughput.

## 3. PR flow and review bottlenecks

| Metric | Definition | Interpretation |
|---|---|---|
| **PR merge time** | Median creation-to-merge duration for human-opened PRs created in the feature window and merged before `t0`. | End-to-end processing time, not pure reviewer waiting time. |
| **PR merge fraction** | Human-opened PRs created in the feature window and merged before `t0`, divided by all human-opened PRs created in that window. | Context for merge-time medians. |
| **Aged open PR fraction** | Share of open human-opened PRs at `t0` created more than 90 days earlier. | Contributions waiting a long time. |
| **Active reviewers** | Distinct humans submitting reviews during the feature window on another person's PR. | Available observed review participation. |
| **Top reviewer share** | Largest reviewer's distinct-PR count divided by the total number of reviewer-PR pairs in the feature window. | Concentration of review work. |
| **Reviewer concentration 80** | Fewest reviewers accounting for at least 80% of qualifying reviewer-PR pairs. | A review-capacity concentration proxy. |
| **No human review within 30 days** | Share of eligible human-opened PRs receiving no submitted review from another human within 30 days of creation. Require 30 days of follow-up before `t0`. | Contributions receiving no formal review. |
| **Approval concentration, optional** | Repeat the pair-based top-share calculation using review records returned as `APPROVED`. | Descriptive concentration of observed approvals. |

For review concentration, count each reviewer-PR pair once, even if the person submits multiple reviews. Exclude bots, self-reviews, and pending/unsubmitted reviews. If a PR has three reviewers, it contributes three pairs. This denominator makes reviewer shares sum to 100%; it is not the number of distinct reviewed PRs.

Concentration alone is not a bottleneck. Concentration plus a high unreviewed-PR fraction or growing aged backlog suggests a possible bottleneck. Some projects merge without formal reviews, and rejecting a PR is not automatically poor maintenance.

Approval does not establish permission to merge. Review states can later be dismissed, so fetched approval states do not fully reconstruct effective approvals at a historical cutoff. Prioritize submitted review participation; defer exact historical approval-state reconstruction.

## 4. Recommended outcome after the cutoff

Keep concentration out of the outcome definition. Otherwise, testing whether bus factor predicts stagnation becomes partly circular.

**Measure maintenance neglect rather than claiming to identify every abandoned project.**

1. Select human-opened issues and PRs created during the first nine calendar months after `t0`.
2. A request is neglected if it receives no comment or submitted review from another human within 30 days **and** remains open and unmerged at its 90-day deadline.
3. **Neglected request rate = neglected requests / eligible requests.** Report issues and PRs separately as well as combined.
4. Proposed binary label: `maintenance_neglected` when there are at least **5 eligible requests** and at least **80% are neglected**. Below 5 requests, mark **insufficient evidence**, not healthy.

Nine months of arrivals leaves at least 90 days of follow-up within the 12-month outcome window. Missing endpoint pages or incomplete follow-up means unavailable, not a negative label.

The thresholds are practical project choices, not established scientific cutoffs. Report the continuous rate and check whether conclusions change at 60%, 80%, and 90%. Do not tune thresholds against test-set performance. A negative label only means the repo does not meet this rule.

Limitations: this misses low-demand silent abandonment, another user's reply may not represent maintainer attention, and bot closures can count as handled because closure actors are not stored. Historical open status is approximate without lifecycle events, as explained below.

## 5. Can we access the correct data?

**Yes for the core measurements, with qualifications for exact historical state.** These public-repository endpoints expose the needed identities and timestamps.

| Dataset | GitHub API source | Required fields / existing tables |
|---|---|---|
| Commits | `GET /repos/{owner}/{repo}/commits` | SHA, linked author or hashed email identity, author/committer timestamps, parents; `commits`, `authors`. |
| Issues and PRs | `GET /repos/{owner}/{repo}/issues?state=all` | Number, opener, creation/closure times, PR marker; `issues`. |
| PR merge timestamps | Issues response's `pull_request.merged_at`; use `GET /repos/{owner}/{repo}/pulls?state=all` if needed. | `merged_at` in `issues`; verify against a known merged PR. |
| Conversation comments | `GET /repos/{owner}/{repo}/issues/comments` | Item number, author, creation time; `issue_comments`. Includes PR conversation comments. |
| Reviews | `GET /repos/{owner}/{repo}/pulls/{pull_number}/reviews`, or GraphQL PR/review connections. | Review ID, PR number, reviewer, state, submission time; `pr_reviews`. |
| Repository metadata | `GET /repos/{owner}/{repo}` | Creation time, default branch, current stars/forks/archive status; `repos`. |
| Optional lifecycle events | `GET /repos/{owner}/{repo}/issues/{issue_number}/timeline` | Closure/reopening and relevant review events; needs new storage and loader work. |

Authenticate, handle rate limits, and follow every REST pagination link. GraphQL must paginate both PRs and each nested reviews connection: `reviews(first: 20)` alone will truncate data. REST review collection is a simpler fallback but costs requests per PR.

The issues endpoint's `since` filter uses **update time**, not creation time. Pull recently updated items plus all currently open items with no `since`, then deduplicate. Apply creation-time cohort filters locally. Do not use the repository metadata's combined open-issue count as an issue-only count.

Save raw JSON first and load from those files. Store metadata rather than bodies or diffs in Postgres. Record completion per endpoint: `history_from` and `snapshot_at` do not prove every page was fetched. A failed review/comment pull must not be interpreted as no activity.

### Accuracy limits

- **Close/reopen history:** creation time and the latest closure time do not capture every lifecycle transition. Existing historical backlog and the proposed 90-day status are approximations without events. Timeline collection improves this but is optional for the deadline version if the limitation is explicit.
- **Historical popularity and archive timing:** current stars, forks, and archived status describe collection time. Exclude current popularity from historical prediction features; do not automatically label a past outcome from current archive status.
- **Review authority:** submitted review activity is observable, but our tables do not establish historical merge permissions or required approvals.
- **Incomplete activity:** deleted comments/accounts, inaccessible repos, rewritten Git history, identity mismatches, and bot-detection errors can leave gaps. Current-state data is not a perfect historical snapshot.
- **Draft PRs:** migration 004 adds optional current-snapshot draft status, but historical ready-for-review timing still needs events. Without that history, PR merge time includes author preparation as well as review delay.
- **Causation and usefulness:** GitHub metadata cannot prove that a contributor caused neglect or that a quiet library is no longer useful.

## 6. What is already implemented?

Based on migrations `001` through `004` (verify what is applied in the target database):

| Status | Metrics / work |
|---|---|
| Existing calculations | BF50, top contributor share, configurable calendar-month contributor counts, retention across halves of a feature window, commit recency, issue closure median, issue/PR completion rates, backlog counts, and reviewer counts. |
| New SQL calculations needed | BF80, exact 90-day activity and retention, issue age, PR merge median, reviewer-pair concentration, 30-day response/review rates, and the proposed outcome. |
| Filters to align | Existing issue/PR metrics need human-opener filtering; existing reviewer counts need self-review exclusion to match this guide. |
| Collection integrity in migration 004 | Parent issue/PR foreign keys, optional current draft status, and endpoint coverage/completion fields. Existing builders do not yet enforce the new coverage fields. |
| Optional extra collection/storage | Lifecycle events for accurate close/reopen and approval-state reconstruction; draft/readiness history if studying pure review delays. |

The current first-response derivation is a starting point, not proof of completeness. Validate it against the raw event timestamps, especially after partial loads or identity corrections. Keep new metric and label definitions centralized in SQL through a new migration.

## 7. Deadline priorities

1. **Pilot 5-10 varied repositories.** Check a known merged PR, submitted review, human response, bot, and open issue against GitHub's UI. Confirm pagination and endpoint-completion logs.
2. **Collect one complete pre/post-cutoff dataset.** Measure pilot runtime, API calls, and storage before promising the full 200+ repo sample. Large repositories and review pagination can dominate cost.
3. **Build the core report.** Prioritize concentration, activity, response/completion rates, and aged backlog. Defer exact historical approval states and multiple window comparisons.
4. **Implement and inspect the outcome.** Use a new migration, preserve old labels, show eligible request counts, and manually inspect a few positive and negative examples.
5. **Model only if the sample supports it.** Compare a baseline using age, activity, and pre-cutoff backlog/responsiveness against the same model plus concentration features. Split by repository, not repo-window rows. Use the same feature sets when comparing model algorithms.
6. **Report uncertainty.** Show class counts, PR AUC, precision, and recall. If too few eligible repos or positive labels remain, deliver descriptive analysis and case studies rather than claiming reliable prediction. Add time-held-out evaluation when enough periods are available.

**Bottom line:** a focused college project is feasible with GitHub data. The main risks are incomplete collection, approximate historical states, and too little labeled data, not missing core API fields. This document does not establish that the collection pipeline or live database is ready.

## Sources

Repository context: [database guide](../db/README.md), [collection plan](data_collection.md), and [current audit migration](../db/migrations/003_audit_fixes.sql).

Official GitHub documentation checked for this guide:

- [List commits](https://docs.github.com/en/rest/commits/commits#list-commits)
- [List repository issues](https://docs.github.com/en/rest/issues/issues#list-repository-issues)
- [List pull requests](https://docs.github.com/en/rest/pulls/pulls#list-pull-requests)
- [List repository issue comments](https://docs.github.com/en/rest/issues/comments#list-issue-comments-for-a-repository)
- [List PR reviews](https://docs.github.com/en/rest/pulls/reviews#list-reviews-for-a-pull-request)
- [Issue timeline events](https://docs.github.com/en/rest/issues/timeline#list-timeline-events-for-an-issue)
- [GraphQL rate and query limits](https://docs.github.com/en/graphql/overview/rate-limits-and-query-limits-for-the-graphql-api)
