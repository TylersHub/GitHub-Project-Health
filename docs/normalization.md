# Database normalization: second normal form (2NF)

The warehouse is the `ghph` schema in Supabase Postgres, built by `db/migrations/001` to `007` (the same files Docker applies to the local `warehouse` container). This page checks every base table against second normal form.

**Result:** every table the pipeline, models and dashboards use is in 2NF. One legacy table, `ghph.predictions`, has a partial dependency, and its replacement tables from migration 007 remove it. Materialized views (`mv_repo_month`, `mv_author_month`) and views (`v_dashboard`, `v_maintenance_training`, `human_identities`) are derived from base tables and are not stored facts, so normal forms do not apply to them.

## What 2NF requires

A table is in 2NF when it is in first normal form and no nonkey column depends on only part of a candidate key. A table whose key is a single column is in 2NF automatically. Only tables with multicolumn keys need checking: for each, every nonkey column must need the whole key to be determined.

## Tables with a single column key (2NF automatically)

| Table | Key | What a row is |
| --- | --- | --- |
| `repos` | `repo_id` (GitHub's id; `full_name` is also unique) | One repository |
| `authors` | `author_id` (`author_key` and `github_user_id` are also unique) | One identity that wrote code, issues or reviews |
| `models` | `model_id` | One model definition (algorithm, feature set) |
| `ingest_queue` | `full_name` | One repository waiting to be collected |
| `model_dev_runs` | `run_id` | One training run (cutoff, feature and label windows, target definition) |

## Tables with a multicolumn key

| Table | Key | Nonkey columns | Why each needs the whole key |
| --- | --- | --- | --- |
| `commits` | `repo_id, sha` | `author_id`, `authored_at`, `committed_at`, `parent_count`, `is_merge` | The same commit sha can exist in several repositories (forks), so a commit's facts are only fixed by repository and sha together. |
| `releases` | `repo_id, tag_name` | `source`, `published_at`, `is_prerelease` | Tag names such as `v1.0` repeat across repositories. |
| `issues` | `repo_id, number` | `is_pr`, `author_id`, `state`, `created_at`, `closed_at`, `merged_at`, `first_response_at`, `comment_count` | Issue numbers restart at 1 in every repository. |
| `issue_comments` | `repo_id, comment_id` | `issue_number`, `author_id`, `created_at` | GitHub comment ids are unique on their own, so `comment_id` alone is the candidate key and every column depends on all of it. `repo_id` stays in the key to match the foreign key to `issues (repo_id, number)`. |
| `pr_reviews` | `repo_id, review_id` | `pr_number`, `reviewer_id`, `state`, `submitted_at` | Same reasoning as comments: `review_id` alone determines the row. |
| `ingest_log` | `repo_id, endpoint` | `status`, `pages`, `rows`, `message`, `fetched_at` | Each fact is about one endpoint's download for one repository. |
| `study_features` | `repo_id, t0, feature_window_months` | `coverage_complete`, `metrics`, `computed_at`, `definition_version`, `historical_status_method` | Features describe one repository over one window ending at one cutoff; change any of the three and the numbers change. |
| `maintenance_outcomes` | `repo_id, t0, label_window_months` | `coverage_complete`, `eligible_*`, `neglected_*`, `neglected_rate`, `maintenance_neglected`, `computed_at`, `target_definition`, `historical_status_method` | Outcome counts are for one repository, one cutoff and one follow up window. `neglected_rate` and `maintenance_neglected` are generated from the counts in the same row. |
| `repo_features`, `repo_labels` | `repo_id, t0, window` | earlier feature and label columns | Same reasoning as `study_features` and `maintenance_outcomes`, which replaced them. |
| `model_dev_folds` | `run_id, repo_id` | `fold_id` | A repository's fold is fixed per run. |
| `model_dev_results` | `run_id, model_id` | `decision_threshold`, `accuracy`, `precision_pos`, `recall_pos`, `average_precision`, `roc_auc`, confusion counts | Results belong to one model in one run. |
| `model_dev_scores` | `run_id, model_id, repo_id` | `score` | A score is one model's output for one repository in one run. The fold is not repeated here: it lives once in `model_dev_folds`. |

## The one exception, and how 007 fixes it

`predictions` (migration 001, key `repo_id, t0, feature_window_months, label_window_months, model, run_id`) stores `split` on every row. A repository's train or test split is set by the run, not by the model, so `split` depends on `repo_id, t0, run_id` without `model`: a partial dependency. Migration 007 splits these facts so each is stored once: the fold moves to `model_dev_folds (run_id, repo_id, fold_id)` and scores to `model_dev_scores (run_id, model_id, repo_id)`. The model results the project reports and the Tableau sources in `db/tableau/` read the 007 tables, not `predictions`.

## Notes for questions

- **Version columns.** `definition_version`, `target_definition` and `historical_status_method` currently hold one allowed value each (check constraints). They are stored per row so a future definition can sit beside the current one under the same key, at which point they describe that row's computation.
- **First normal form.** `study_features.metrics` holds the feature vector as one JSONB document, written and read as a single value. `v_maintenance_training` exposes each feature as its own column for modeling and Tableau.
- **Beyond 2NF.** Some derived values are stored for speed (`issues.first_response_at`, `issues.comment_count`, `repos.owner_login`). These are third normal form questions, not 2NF violations, and the project claims 2NF only.
