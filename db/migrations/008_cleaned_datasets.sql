-- Immutable training snapshots, separate from the original 80% study label.
begin;

create table ghph.cleaned_datasets (
    dataset_id text primary key,
    t0 date not null check (t0 = date_trunc('month', t0)::date),
    feature_window_months smallint not null check (feature_window_months = 12),
    label_window_months smallint not null check (label_window_months = 8),
    target_definition text not null,
    target_threshold_percent smallint not null check (target_threshold_percent in (70,80)),
    manifest jsonb not null,
    created_at timestamptz not null default now()
);

create table ghph.cleaned_repositories (
    dataset_id text not null references ghph.cleaned_datasets on delete restrict,
    repo_id bigint not null references ghph.repos on delete restrict,
    full_name text not null,
    sample_cohort text not null check (sample_cohort in ('original','outcome_selected_enrichment')),
    metrics jsonb not null check (jsonb_typeof(metrics) = 'object'),
    eligible_issues integer not null check (eligible_issues >= 0),
    neglected_issues integer not null check (neglected_issues between 0 and eligible_issues),
    eligible_prs integer not null check (eligible_prs >= 0),
    neglected_prs integer not null check (neglected_prs between 0 and eligible_prs),
    historical_status_method text not null,
    primary key (dataset_id,repo_id),
    check (eligible_issues::bigint + eligible_prs >= 5)
);

create view ghph.v_cleaned_training with (security_invoker = true) as
select r.dataset_id,r.repo_id,r.full_name,d.t0,d.feature_window_months,d.label_window_months,
       d.target_definition,d.target_threshold_percent,r.sample_cohort,m.*,
       r.eligible_issues,r.neglected_issues,r.eligible_prs,r.neglected_prs,
       r.eligible_issues::bigint + r.eligible_prs as total_eligible_requests,
       r.neglected_issues::bigint + r.neglected_prs as total_neglected_requests,
       (r.neglected_issues::bigint + r.neglected_prs)::double precision
           / (r.eligible_issues::bigint + r.eligible_prs) as neglected_rate,
       ((r.neglected_issues::bigint + r.neglected_prs) * 100
           >= (r.eligible_issues::bigint + r.eligible_prs) * d.target_threshold_percent)::int
           as maintenance_neglected,
       ((r.neglected_issues::bigint + r.neglected_prs) * 100
           >= (r.eligible_issues::bigint + r.eligible_prs) * 80)::int
           as stored_maintenance_neglected_80,
       ((r.neglected_issues::bigint + r.neglected_prs) * 100
           >= (r.eligible_issues::bigint + r.eligible_prs) * 70)::int as neglected_at_70_percent,
       (r.eligible_issues::bigint + r.eligible_prs < 10)::int as low_evidence_fewer_than_10,
       (select count(*)::int from jsonb_each(r.metrics) cell where cell.value = 'null'::jsonb)
           as missing_feature_count,
       r.historical_status_method
from ghph.cleaned_repositories r
join ghph.cleaned_datasets d using(dataset_id)
cross join lateral jsonb_to_record(r.metrics) as m(
    active_contributors_90d double precision,active_reviewers double precision,
    aged_open_issue_fraction double precision,aged_open_issues double precision,
    aged_open_pr_fraction double precision,aged_open_prs double precision,bf80 double precision,
    contributor_retention_90d double precision,days_since_last_commit double precision,
    earlier_contributors_90d double precision,human_commits double precision,
    human_contributors double precision,issue_backlog_growth double precision,
    issue_closure_fraction double precision,issue_closure_median_days double precision,
    issue_no_response_30d_fraction double precision,issue_response_sample double precision,
    issues_closed double precision,issues_opened double precision,
    issues_unanswered_30d double precision,issues_unresolved double precision,
    open_issue_age_median_days double precision,open_issues double precision,open_prs double precision,
    pr_backlog_growth double precision,pr_merge_fraction double precision,pr_merge_median_days double precision,
    pr_no_response_30d_fraction double precision,pr_no_review_30d_fraction double precision,
    pr_response_sample double precision,prs_merged double precision,prs_opened double precision,
    prs_unanswered_30d double precision,prs_unresolved double precision,prs_unreviewed_30d double precision,
    repo_age_days double precision,retained_contributors_90d double precision,
    reviewer_concentration_80 double precision,reviewer_pr_pairs double precision,
    top_contributor_share double precision,top_reviewer_share double precision
);

alter table ghph.model_dev_runs
    add column dataset_id text references ghph.cleaned_datasets on delete restrict,
    add column created_at timestamptz not null default now(),
    add column manifest jsonb;

create view ghph.v_latest_model_run with (security_invoker = true) as
select run_id,dataset_id from ghph.model_dev_runs
where dataset_id is not null
order by created_at desc,run_id desc limit 1;

create table ghph.health_reports (
    check_id text primary key,
    repo_id bigint not null check (repo_id > 0),
    full_name text not null,
    cutoff date not null,
    model_run_id text references ghph.model_dev_runs on delete restrict,
    report jsonb not null check (jsonb_typeof(report) = 'object'),
    created_at timestamptz not null default now()
);

create view ghph.v_latest_health with (security_invoker = true) as
select distinct on (repo_id) * from ghph.health_reports
order by repo_id,created_at desc,check_id desc;

grant select on ghph.cleaned_datasets,ghph.cleaned_repositories,ghph.v_cleaned_training,
    ghph.v_latest_model_run,ghph.health_reports,ghph.v_latest_health to ghph_reader,ghph_writer;
grant insert on ghph.cleaned_datasets,ghph.cleaned_repositories,ghph.health_reports to ghph_writer;
revoke update,delete on ghph.cleaned_datasets,ghph.cleaned_repositories,ghph.health_reports from ghph_writer;

alter table ghph.cleaned_datasets enable row level security;
alter table ghph.cleaned_repositories enable row level security;
alter table ghph.health_reports enable row level security;
create policy cleaned_datasets_reader on ghph.cleaned_datasets for select to ghph_reader using (true);
create policy cleaned_datasets_writer on ghph.cleaned_datasets for insert to ghph_writer with check (true);
create policy cleaned_datasets_loader_read on ghph.cleaned_datasets for select to ghph_writer using (true);
create policy cleaned_repositories_reader on ghph.cleaned_repositories for select to ghph_reader using (true);
create policy cleaned_repositories_writer on ghph.cleaned_repositories for insert to ghph_writer with check (true);
create policy cleaned_repositories_loader_read on ghph.cleaned_repositories for select to ghph_writer using (true);
create policy health_reports_reader on ghph.health_reports for select to ghph_reader using (true);
create policy health_reports_writer on ghph.health_reports for insert to ghph_writer with check (true);
create policy health_reports_loader_read on ghph.health_reports for select to ghph_writer using (true);
revoke all on ghph.cleaned_datasets,ghph.cleaned_repositories,ghph.health_reports,
    ghph.v_cleaned_training,ghph.v_latest_model_run,ghph.v_latest_health from public,anon,authenticated;

commit;
