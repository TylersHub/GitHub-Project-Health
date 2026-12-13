-- GitHub Project Health, Team 4345
-- 007_model_results: store development model results in the warehouse, so
-- Tableau reads them over its live Postgres connection instead of a CSV file.
-- Rows come from ml/train.py output; db/seed/ loads the verified run 483a22c11137.
--
-- Second normal form: every non-key column depends on its table's whole key.
--   model_dev_runs     run settings          key: run_id
--   model_dev_folds    fold of each repo     key: run_id, repo_id
--   model_dev_results  metrics per model     key: run_id, model_id
--   model_dev_scores   score per repo        key: run_id, model_id, repo_id

begin;

create table ghph.model_dev_runs (
    run_id                text primary key,
    t0                    date not null,
    feature_window_months smallint not null,
    label_window_months   smallint not null,
    target_definition     text not null,
    prediction_type       text not null
);

create table ghph.model_dev_folds (
    run_id  text not null references ghph.model_dev_runs (run_id) on delete cascade,
    repo_id bigint not null references ghph.repos (repo_id) on delete cascade,
    fold_id smallint not null,
    primary key (run_id, repo_id)
);

create table ghph.model_dev_results (
    run_id             text not null references ghph.model_dev_runs (run_id) on delete cascade,
    model_id           text not null,
    decision_threshold double precision not null check (decision_threshold between 0 and 1),
    accuracy           double precision,
    precision_pos      double precision,
    recall_pos         double precision,
    average_precision  double precision,
    roc_auc            double precision,
    true_negative      integer,
    false_positive     integer,
    false_negative     integer,
    true_positive      integer,
    primary key (run_id, model_id)
);

create table ghph.model_dev_scores (
    run_id   text not null,
    model_id text not null,
    repo_id  bigint not null,
    score    double precision not null check (score between 0 and 1),
    primary key (run_id, model_id, repo_id),
    foreign key (run_id, model_id) references ghph.model_dev_results (run_id, model_id) on delete cascade,
    foreign key (run_id, repo_id) references ghph.model_dev_folds (run_id, repo_id) on delete cascade
);

comment on table ghph.model_dev_scores is
    'Out of fold development score per run, model and original repository. Predicted class = score >= the model''s decision_threshold.';

grant select on ghph.model_dev_runs, ghph.model_dev_folds, ghph.model_dev_results, ghph.model_dev_scores
    to ghph_reader, ghph_writer;
grant insert, update, delete on ghph.model_dev_runs, ghph.model_dev_folds, ghph.model_dev_results, ghph.model_dev_scores
    to ghph_writer;

alter table ghph.model_dev_runs enable row level security;
alter table ghph.model_dev_folds enable row level security;
alter table ghph.model_dev_results enable row level security;
alter table ghph.model_dev_scores enable row level security;
create policy model_runs_reader on ghph.model_dev_runs for select to ghph_reader using (true);
create policy model_runs_writer on ghph.model_dev_runs for all to ghph_writer using (true) with check (true);
create policy model_folds_reader on ghph.model_dev_folds for select to ghph_reader using (true);
create policy model_folds_writer on ghph.model_dev_folds for all to ghph_writer using (true) with check (true);
create policy model_results_reader on ghph.model_dev_results for select to ghph_reader using (true);
create policy model_results_writer on ghph.model_dev_results for all to ghph_writer using (true) with check (true);
create policy model_scores_reader on ghph.model_dev_scores for select to ghph_reader using (true);
create policy model_scores_writer on ghph.model_dev_scores for all to ghph_writer using (true) with check (true);
revoke all on ghph.model_dev_runs,ghph.model_dev_folds,ghph.model_dev_results,ghph.model_dev_scores
    from public,anon,authenticated;

commit;
