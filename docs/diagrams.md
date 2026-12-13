# Diagrams

GitHub renders these diagrams directly.

## 1. Workflow: from the GitHub API to Tableau

```mermaid
flowchart LR
    API["GitHub REST and GraphQL APIs"] --> SCREEN["Python screening<br/>test/github_screening.py<br/>test/github_enrichment.py"]
    SCREEN --> CACHE[("Raw JSON cache<br/>every response saved")]
    CACHE --> LOAD["Python collector and loader<br/>test/github_pipeline.py"]
    LOAD --> RAW
    subgraph WH ["Supabase Postgres warehouse (schema ghph)"]
        RAW["Raw tables<br/>repos, authors, commits, issues,<br/>issue_comments, pr_reviews"] --> STUDY["Study tables<br/>study_features<br/>maintenance_outcomes"]
        STUDY --> VIEW["v_maintenance_training<br/>study_monthly"]
        SNAP["Versioned training snapshots<br/>cleaned_datasets, cleaned_repositories"]
        RESULTS["Model tables<br/>model_dev_runs, folds,<br/>results, scores"]
    end
    STUDY --> CLEAN["Validate features, labels and cohorts<br/>test/github_cleaning.py"]
    CLEAN --> SNAP
    SNAP --> ML["Train from the snapshot<br/>ml/train.py"]
    ML --> RESULTS
    RESULTS --> AB["Compare scores with the run's snapshot labels<br/>ml/ab_test.py"]
    VIEW --> TAB["Tableau Desktop<br/>live connection"]
    SNAP --> TAB
    RESULTS --> TAB
    API --> HEALTH["Health check for any repo<br/>ml/health.py"]
```

## 2. Data model (second normal form)

Core warehouse tables. Every non-key column depends on its table's whole primary key. Legacy tables from migrations 001 to 003 (`repo_features`, `repo_labels`, `predictions`, `models`) are left out.

```mermaid
erDiagram
    repos ||--o{ commits : has
    repos ||--o{ issues : has
    repos ||--o{ releases : has
    repos ||--o{ study_features : "measured by"
    repos ||--o{ maintenance_outcomes : "labeled by"
    repos ||--o{ ingest_log : "collection status"
    repos ||--o{ model_dev_folds : "assigned to"
    repos ||--o{ cleaned_repositories : "measured in"
    cleaned_datasets ||--|{ cleaned_repositories : contains
    cleaned_datasets ||--o{ model_dev_runs : "used for training"
    authors ||--o{ commits : writes
    authors ||--o{ issues : opens
    authors ||--o{ issue_comments : writes
    authors ||--o{ pr_reviews : submits
    issues ||--o{ issue_comments : receives
    issues ||--o{ pr_reviews : receives
    model_dev_runs ||--o{ model_dev_folds : contains
    model_dev_runs ||--o{ model_dev_results : produces
    model_dev_results ||--o{ model_dev_scores : "scores per model"
    model_dev_folds ||--o{ model_dev_scores : "scores per repo"

    repos {
        bigint repo_id PK
        text full_name
        timestamptz created_at
        timestamptz snapshot_at
    }
    authors {
        bigint author_id PK
        text author_key
        boolean is_bot
        boolean is_human
    }
    commits {
        bigint repo_id PK
        text sha PK
        bigint author_id FK
        timestamptz authored_at
        smallint parent_count
    }
    issues {
        bigint repo_id PK
        integer number PK
        boolean is_pr
        bigint author_id FK
        timestamptz created_at
        timestamptz closed_at
        timestamptz merged_at
    }
    issue_comments {
        bigint repo_id PK
        bigint comment_id PK
        integer issue_number FK
        bigint author_id FK
        timestamptz created_at
    }
    pr_reviews {
        bigint repo_id PK
        bigint review_id PK
        integer pr_number FK
        bigint reviewer_id FK
        text state
        timestamptz submitted_at
    }
    releases {
        bigint repo_id PK
        text tag_name PK
        timestamptz published_at
    }
    ingest_log {
        bigint repo_id PK
        text endpoint PK
        text status
    }
    study_features {
        bigint repo_id PK
        date t0 PK
        smallint feature_window_months PK
        jsonb metrics
        boolean coverage_complete
    }
    maintenance_outcomes {
        bigint repo_id PK
        date t0 PK
        smallint label_window_months PK
        integer eligible_issues
        integer neglected_issues
        real neglected_rate
        boolean maintenance_neglected
    }
    model_dev_runs {
        text run_id PK
        date t0
        smallint label_window_months
        text target_definition
    }
    model_dev_folds {
        text run_id PK
        bigint repo_id PK
        smallint fold_id
    }
    model_dev_results {
        text run_id PK
        text model_id PK
        double decision_threshold
        double roc_auc
        double recall_pos
    }
    model_dev_scores {
        text run_id PK
        text model_id PK
        bigint repo_id PK
        double score
    }
```

## 3. Use cases

```mermaid
flowchart LR
    CEO(["Engineering leader or investor"])
    DEV(["Developer choosing a library"])
    FUND(["Maintainer or funder"])
    TEAM(["Data team"])

    UC1["Check any public repository<br/>by name (health check)"]
    UC2["Explore risk scores and<br/>top picks in Tableau"]
    UC3["Review the monthly activity<br/>of a dependency"]
    UC4["Compare Model A and Model B"]
    UC5["Refresh data from the GitHub API<br/>into the warehouse"]
    UC6["Retrain and evaluate the models"]

    DEV --> UC1
    DEV --> UC2
    CEO --> UC2
    CEO --> UC4
    FUND --> UC2
    FUND --> UC3
    TEAM --> UC5
    TEAM --> UC6
    UC5 --> UC2
    UC6 --> UC4
```
