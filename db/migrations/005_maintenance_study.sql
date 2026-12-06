-- Versioned, coverage-gated study measurements; legacy labels remain unchanged.
begin;

alter table ghph.authors add column is_human boolean not null default false;
update ghph.authors set is_human = true
where github_user_id is not null and not is_bot;
comment on column ghph.authors.is_human is
    'API positively identified a User account; unlinked/email/deleted identities are not presumed human';

create view ghph.human_identities as
select a.author_id, coalesce(a.canonical_author_id, a.author_id) as person_id
from ghph.authors a
left join ghph.authors canonical on canonical.author_id = a.canonical_author_id
where a.is_human and not a.is_bot
  and (canonical.author_id is null or (canonical.is_human and not canonical.is_bot));

create function ghph.study_coverage(
    p_repo bigint, p_endpoints text[], p_start timestamptz, p_end timestamptz)
returns boolean
language sql stable
set search_path = ghph, pg_temp
as $$
    select not exists (
        select 1 from unnest(p_endpoints) required(endpoint)
        where not exists (
            select 1 from ghph.ingest_log l
            where l.repo_id = p_repo and l.endpoint = required.endpoint
              and l.status = 'ok' and l.pagination_complete
              and l.coverage_from <= p_start and l.coverage_until >= p_end
        )
    );
$$;

create table ghph.study_features (
    repo_id bigint not null references ghph.repos(repo_id) on delete cascade,
    t0 date not null check (t0 = date_trunc('month', t0)::date),
    feature_window_months smallint not null check (feature_window_months = 12),
    definition_version text not null default 'metrics-plan-v1'
        check (definition_version = 'metrics-plan-v1'),
    coverage_complete boolean not null,
    metrics jsonb,
    historical_status_method text not null default 'latest_closure_approximation',
    computed_at timestamptz not null default now(),
    primary key (repo_id, t0, feature_window_months),
    check (coverage_complete = (metrics is not null))
);

create table ghph.maintenance_outcomes (
    repo_id bigint not null references ghph.repos(repo_id) on delete cascade,
    t0 date not null check (t0 = date_trunc('month', t0)::date),
    label_window_months smallint not null check (label_window_months in (6,8)),
    target_definition text not null default 'maintenance-neglect-v1'
        check (target_definition = 'maintenance-neglect-v1'),
    coverage_complete boolean not null,
    eligible_issues integer,
    neglected_issues integer,
    eligible_prs integer,
    neglected_prs integer,
    neglected_rate real generated always as (
        (neglected_issues + neglected_prs)::real / nullif(eligible_issues + eligible_prs, 0)
    ) stored,
    maintenance_neglected boolean generated always as (
        case when coverage_complete and eligible_issues + eligible_prs >= 5
        then (neglected_issues + neglected_prs)::bigint * 100
             >= (eligible_issues + eligible_prs)::bigint * 80 end
    ) stored,
    historical_status_method text not null default 'latest_closure_approximation',
    computed_at timestamptz not null default now(),
    primary key (repo_id, t0, label_window_months),
    check (eligible_issues >= 0 and neglected_issues between 0 and eligible_issues
       and eligible_prs >= 0 and neglected_prs between 0 and eligible_prs),
    check (coverage_complete = (
        eligible_issues is not null and neglected_issues is not null
        and eligible_prs is not null and neglected_prs is not null))
);

create function ghph.build_study_features(p_t0 date, p_repo_ids bigint[] default null)
returns integer
language plpgsql
set search_path = ghph, pg_temp
as $$
declare
    r record;
    start_at timestamptz;
    cutoff timestamptz;
    complete boolean;
    result jsonb;
    written integer := 0;
begin
    perform ghph.check_month_start(p_t0, 12);
    cutoff := p_t0::timestamp at time zone 'UTC';
    start_at := (p_t0 - interval '12 months')::timestamp at time zone 'UTC';
    for r in select * from ghph.repos
             where p_repo_ids is null or repo_id = any(p_repo_ids)
    loop
        complete := r.created_at <= start_at and r.snapshot_at >= cutoff
            and ghph.study_coverage(r.repo_id, array['commits_features'], start_at, cutoff)
            and ghph.study_coverage(r.repo_id, array['issues','comments','reviews'], start_at, cutoff);
        result := null;
        if complete then
            with c as materialized (
                select h.person_id, c.authored_at
                from ghph.commits c
                join ghph.human_identities h on h.author_id = c.author_id
                where c.repo_id = r.repo_id and not c.is_merge
                  and c.authored_at >= start_at and c.authored_at < cutoff
            ),
            ac as (
                select person_id, count(*) as n from c group by 1
            ),
            ranked as (
                select *, sum(n) over () as total,
                       sum(n) over (order by n desc, person_id rows unbounded preceding) as cum,
                       row_number() over (order by n desc, person_id) as rk
                from ac
            ),
            activity as (
                select count(*) as human_commits,
                       count(distinct person_id) filter (
                           where authored_at >= cutoff - interval '90 days') as active_contributors_90d,
                       count(distinct person_id) filter (
                           where authored_at >= cutoff - interval '180 days'
                             and authored_at < cutoff - interval '90 days') as earlier_contributors_90d,
                       extract(epoch from cutoff - max(authored_at)) / 86400.0 as days_since_last_commit
                from c
            ),
            retained as (
                select count(*) as n from (
                    select person_id from c
                    where authored_at >= cutoff - interval '180 days'
                    group by person_id
                    having bool_or(authored_at < cutoff - interval '90 days')
                       and bool_or(authored_at >= cutoff - interval '90 days')
                ) x
            ),
            fi as materialized (
                select i.*, h.person_id as opener
                from ghph.issues i
                join ghph.human_identities h on h.author_id = i.author_id
                where i.repo_id = r.repo_id and i.created_at < cutoff
            ),
            events as (
                select c.issue_number as number, h.person_id, c.created_at as at, false as review
                from ghph.issue_comments c
                join ghph.human_identities h on h.author_id = c.author_id
                where c.repo_id = r.repo_id and c.created_at >= start_at and c.created_at < cutoff
                union all
                select v.pr_number, h.person_id, v.submitted_at, true
                from ghph.pr_reviews v
                join ghph.human_identities h on h.author_id = v.reviewer_id
                where v.repo_id = r.repo_id and v.state <> 'PENDING'
                  and v.submitted_at >= start_at and v.submitted_at < cutoff
            ),
            first_events as (
                select i.number, min(e.at) as response_at,
                       min(e.at) filter (where e.review) as review_at
                from fi i join events e on e.number = i.number and e.person_id <> i.opener
                    and e.at >= i.created_at
                where i.created_at >= start_at
                group by i.number
            ),
            wi as materialized (
                select i.*, e.response_at, e.review_at
                from fi i left join first_events e using (number)
                where i.created_at >= start_at
            ),
            issue_stats as (
                select count(*) as issues_opened,
                       count(*) filter (where closed_at < cutoff) as issues_closed,
                       count(*) filter (where closed_at is null or closed_at >= cutoff) as issues_unresolved,
                       count(*) filter (where created_at <= cutoff - interval '30 days') as issue_response_sample,
                       count(*) filter (where created_at <= cutoff - interval '30 days'
                           and (response_at is null or response_at > created_at + interval '30 days'))
                           as issues_unanswered_30d,
                       percentile_cont(0.5) within group (
                           order by extract(epoch from closed_at - created_at) / 86400.0
                       ) filter (where closed_at < cutoff) as issue_closure_median_days
                from wi where not is_pr
            ),
            pr_stats as (
                select count(*) as prs_opened,
                       count(*) filter (where merged_at < cutoff) as prs_merged,
                       count(*) filter (where (closed_at is null or closed_at >= cutoff)
                           and (merged_at is null or merged_at >= cutoff)) as prs_unresolved,
                       count(*) filter (where created_at <= cutoff - interval '30 days') as pr_response_sample,
                       count(*) filter (where created_at <= cutoff - interval '30 days'
                           and (response_at is null or response_at > created_at + interval '30 days'))
                           as prs_unanswered_30d,
                       count(*) filter (where created_at <= cutoff - interval '30 days'
                           and (review_at is null or review_at > created_at + interval '30 days'))
                           as prs_unreviewed_30d,
                       percentile_cont(0.5) within group (
                           order by extract(epoch from merged_at - created_at) / 86400.0
                       ) filter (where merged_at < cutoff) as pr_merge_median_days
                from wi where is_pr
            ),
            backlog as (
                select count(*) filter (where not is_pr) as open_issues,
                       count(*) filter (where is_pr) as open_prs,
                       count(*) filter (where not is_pr and created_at < cutoff - interval '90 days')
                           as aged_open_issues,
                       count(*) filter (where is_pr and created_at < cutoff - interval '90 days')
                           as aged_open_prs,
                       percentile_cont(0.5) within group (
                           order by extract(epoch from cutoff - created_at) / 86400.0
                       ) filter (where not is_pr) as open_issue_age_median_days
                from fi
                where (closed_at is null or closed_at >= cutoff)
                  and (merged_at is null or merged_at >= cutoff)
            ),
            initial_backlog as (
                select count(*) filter (where not is_pr) as open_issues,
                       count(*) filter (where is_pr) as open_prs
                from fi
                where created_at < start_at and (closed_at is null or closed_at >= start_at)
                  and (merged_at is null or merged_at >= start_at)
            ),
            pairs as (
                select distinct v.pr_number, h.person_id
                from ghph.pr_reviews v
                join ghph.human_identities h on h.author_id = v.reviewer_id
                join fi i on i.number = v.pr_number and i.is_pr and i.opener <> h.person_id
                where v.repo_id = r.repo_id and v.state <> 'PENDING'
                  and v.submitted_at >= i.created_at
                  and v.submitted_at >= start_at and v.submitted_at < cutoff
            ),
            reviewer_counts as (
                select person_id, count(*) as n from pairs group by 1
            ),
            reviewer_rank as (
                select *, sum(n) over () as total,
                       sum(n) over (order by n desc, person_id rows unbounded preceding) as cum,
                       row_number() over (order by n desc, person_id) as rk
                from reviewer_counts
            )
            select jsonb_build_object(
                'human_commits', a.human_commits, 'human_contributors', (select count(*) from ac),
                'bf80', (select min(rk) from ranked where cum >= 0.8 * total),
                'top_contributor_share', (select max(n)::real / nullif(max(total),0) from ranked),
                'active_contributors_90d', a.active_contributors_90d,
                'earlier_contributors_90d', a.earlier_contributors_90d,
                'retained_contributors_90d', retained.n,
                'contributor_retention_90d', retained.n::real / nullif(a.earlier_contributors_90d,0),
                'days_since_last_commit', a.days_since_last_commit,
                'repo_age_days', extract(epoch from cutoff - r.created_at) / 86400.0
            ) || jsonb_build_object(
                'issues_opened', i.issues_opened, 'issues_closed', i.issues_closed,
                'issues_unresolved', i.issues_unresolved,
                'issue_closure_median_days', i.issue_closure_median_days,
                'issue_closure_fraction', i.issues_closed::real / nullif(i.issues_opened,0),
                'issue_response_sample', i.issue_response_sample,
                'issues_unanswered_30d', i.issues_unanswered_30d,
                'issue_no_response_30d_fraction', i.issues_unanswered_30d::real / nullif(i.issue_response_sample,0),
                'open_issues', b.open_issues, 'aged_open_issues', b.aged_open_issues,
                'open_issue_age_median_days', b.open_issue_age_median_days,
                'aged_open_issue_fraction', b.aged_open_issues::real / nullif(b.open_issues,0),
                'issue_backlog_growth', b.open_issues - ib.open_issues
            ) || jsonb_build_object(
                'prs_opened', p.prs_opened, 'prs_merged', p.prs_merged,
                'prs_unresolved', p.prs_unresolved,
                'pr_merge_median_days', p.pr_merge_median_days,
                'pr_merge_fraction', p.prs_merged::real / nullif(p.prs_opened,0),
                'pr_response_sample', p.pr_response_sample,
                'prs_unanswered_30d', p.prs_unanswered_30d,
                'pr_no_response_30d_fraction', p.prs_unanswered_30d::real / nullif(p.pr_response_sample,0),
                'prs_unreviewed_30d', p.prs_unreviewed_30d,
                'pr_no_review_30d_fraction', p.prs_unreviewed_30d::real / nullif(p.pr_response_sample,0),
                'open_prs', b.open_prs, 'aged_open_prs', b.aged_open_prs,
                'aged_open_pr_fraction', b.aged_open_prs::real / nullif(b.open_prs,0),
                'pr_backlog_growth', b.open_prs - ib.open_prs,
                'active_reviewers', (select count(*) from reviewer_counts),
                'reviewer_pr_pairs', (select count(*) from pairs),
                'top_reviewer_share', (select max(n)::real / nullif(max(total),0) from reviewer_rank),
                'reviewer_concentration_80', (select min(rk) from reviewer_rank where cum >= 0.8 * total)
            )
            into result
            from activity a cross join retained cross join issue_stats i cross join pr_stats p
            cross join backlog b cross join initial_backlog ib;
        end if;
        insert into ghph.study_features(repo_id,t0,feature_window_months,coverage_complete,metrics)
        values(r.repo_id,p_t0,12,complete,result)
        on conflict(repo_id,t0,feature_window_months) do update
        set coverage_complete=excluded.coverage_complete,metrics=excluded.metrics,computed_at=now();
        written := written + 1;
    end loop;
    return written;
end
$$;

create function ghph.build_maintenance_outcomes(
    p_t0 date, p_months integer default 8, p_repo_ids bigint[] default null)
returns integer
language plpgsql
set search_path = ghph, pg_temp
as $$
declare
    r record;
    cutoff timestamptz;
    end_at timestamptz;
    cohort_end timestamptz;
    complete boolean;
    ei integer; ni integer; ep integer; np integer;
    written integer := 0;
begin
    perform ghph.check_month_start(p_t0, p_months);
    if p_months not in (6,8) then raise exception 'outcome horizon must be 6 or 8 months'; end if;
    cutoff := p_t0::timestamp at time zone 'UTC';
    end_at := (p_t0 + make_interval(months => p_months))::timestamp at time zone 'UTC';
    cohort_end := least(
        (p_t0 + make_interval(months => p_months - 3))::timestamp at time zone 'UTC',
        end_at - interval '90 days');
    for r in select * from ghph.repos where p_repo_ids is null or repo_id = any(p_repo_ids)
    loop
        complete := r.snapshot_at >= end_at
            and ghph.study_coverage(r.repo_id,array['issues','comments','reviews'],cutoff,end_at);
        ei := null; ni := null; ep := null; np := null;
        if complete then
            with candidates as (
                select i.*, h.person_id as opener,
                       i.created_at + interval '90 days' as deadline
                from ghph.issues i
                join ghph.human_identities h on h.author_id=i.author_id
                where i.repo_id=r.repo_id and i.created_at >= cutoff and i.created_at < cohort_end
            ),
            requests as (
                select i.*,
                    (i.closed_at is null or i.closed_at > i.deadline)
                    and (i.merged_at is null or i.merged_at > i.deadline)
                    and not exists (
                        select 1 from ghph.issue_comments c
                        join ghph.human_identities h on h.author_id=c.author_id
                        where c.repo_id=i.repo_id and c.issue_number=i.number
                          and h.person_id <> i.opener and c.created_at >= i.created_at
                          and c.created_at <= i.created_at + interval '30 days'
                    )
                    and not exists (
                        select 1 from ghph.pr_reviews v
                        join ghph.human_identities h on h.author_id=v.reviewer_id
                        where i.is_pr and v.repo_id=i.repo_id and v.pr_number=i.number
                          and v.state <> 'PENDING' and h.person_id <> i.opener
                          and v.submitted_at >= i.created_at
                          and v.submitted_at <= i.created_at + interval '30 days'
                    ) as neglected
                from candidates i
            )
            select count(*) filter(where not is_pr), count(*) filter(where not is_pr and neglected),
                   count(*) filter(where is_pr), count(*) filter(where is_pr and neglected)
            into ei,ni,ep,np from requests;
        end if;
        insert into ghph.maintenance_outcomes(
            repo_id,t0,label_window_months,coverage_complete,
            eligible_issues,neglected_issues,eligible_prs,neglected_prs)
        values(r.repo_id,p_t0,p_months,complete,ei,ni,ep,np)
        on conflict(repo_id,t0,label_window_months) do update
        set coverage_complete=excluded.coverage_complete,
            eligible_issues=excluded.eligible_issues,neglected_issues=excluded.neglected_issues,
            eligible_prs=excluded.eligible_prs,neglected_prs=excluded.neglected_prs,computed_at=now();
        written := written + 1;
    end loop;
    return written;
end
$$;

create view ghph.v_maintenance_training with (security_invoker = true) as
select f.repo_id,r.full_name,f.t0,f.feature_window_months,l.label_window_months,
       f.definition_version,l.target_definition,m.*,
       l.eligible_issues,l.eligible_prs,l.neglected_issues,l.neglected_prs,l.neglected_rate,
       l.maintenance_neglected,
       l.neglected_rate >= 0.6 as neglected_at_60_percent,
       l.neglected_rate >= 0.9 as neglected_at_90_percent,
       l.historical_status_method
from ghph.study_features f
join ghph.repos r using(repo_id)
join ghph.maintenance_outcomes l using(repo_id,t0)
cross join lateral jsonb_to_record(f.metrics) as m(
    repo_age_days real,human_commits integer,human_contributors integer,bf80 integer,
    top_contributor_share real,active_contributors_90d integer,
    earlier_contributors_90d integer,retained_contributors_90d integer,
    contributor_retention_90d real,days_since_last_commit real,
    issues_opened integer,issues_closed integer,issues_unresolved integer,
    issue_closure_median_days real,issue_closure_fraction real,
    issue_response_sample integer,issues_unanswered_30d integer,issue_no_response_30d_fraction real,
    open_issues integer,aged_open_issues integer,open_issue_age_median_days real,
    aged_open_issue_fraction real,issue_backlog_growth integer,
    prs_opened integer,prs_merged integer,prs_unresolved integer,
    pr_merge_median_days real,pr_merge_fraction real,pr_response_sample integer,
    prs_unanswered_30d integer,pr_no_response_30d_fraction real,
    prs_unreviewed_30d integer,pr_no_review_30d_fraction real,
    open_prs integer,aged_open_prs integer,aged_open_pr_fraction real,pr_backlog_growth integer,
    active_reviewers integer,reviewer_pr_pairs integer,top_reviewer_share real,
    reviewer_concentration_80 integer)
where f.coverage_complete and l.coverage_complete
  and l.maintenance_neglected is not null;

comment on view ghph.v_maintenance_training is
    'Pre-cutoff predictors followed by separately named outcome columns; never train on outcome counts/rates or labels as predictors. Split by repo_id.';

create function ghph.study_monthly(p_repo bigint, p_t0 date, p_months integer default 8)
returns table(month date,human_commits bigint,issues_opened bigint,prs_opened bigint,
              issues_open_eom bigint,prs_open_eom bigint)
language plpgsql stable
set search_path = ghph, pg_temp
as $$
begin
    perform ghph.check_month_start(p_t0,p_months);
    if p_months not in (6,8) then raise exception 'outcome horizon must be 6 or 8 months'; end if;
    return query
    with months as (
        select gs::date as month,gs at time zone 'UTC' as ms,
               (gs + interval '1 month') at time zone 'UTC' as me
        from generate_series((p_t0 - interval '12 months')::timestamp,
             (p_t0 + make_interval(months => p_months - 1))::timestamp,interval '1 month') gs
    )
    select m.month,
        case when ghph.study_coverage(p_repo,array['commits_features'],m.ms,m.me) then (
            select count(*) from ghph.commits c
            join ghph.human_identities h on h.author_id=c.author_id
            where c.repo_id=p_repo and not c.is_merge and c.authored_at >= m.ms and c.authored_at < m.me
        ) end,
        case when ghph.study_coverage(p_repo,array['issues'],m.ms,m.me)
             then i.issues_opened end,
        case when ghph.study_coverage(p_repo,array['issues'],m.ms,m.me)
             then i.prs_opened end,
        case when ghph.study_coverage(p_repo,array['issues'],m.ms,m.me)
             then i.issues_open_eom end,
        case when ghph.study_coverage(p_repo,array['issues'],m.ms,m.me)
             then i.prs_open_eom end
    from months m cross join lateral (
        select count(*) filter(where not x.is_pr and x.created_at >= m.ms) as issues_opened,
               count(*) filter(where x.is_pr and x.created_at >= m.ms) as prs_opened,
               count(*) filter(where not x.is_pr
                   and (x.closed_at is null or x.closed_at >= m.me)) as issues_open_eom,
               count(*) filter(where x.is_pr
                   and (x.closed_at is null or x.closed_at >= m.me)
                   and (x.merged_at is null or x.merged_at >= m.me)) as prs_open_eom
        from ghph.issues x join ghph.human_identities h on h.author_id=x.author_id
        where x.repo_id=p_repo and x.created_at < m.me
    ) i;
end
$$;

grant execute on function ghph.study_coverage(bigint,text[],timestamptz,timestamptz)
    to ghph_writer,ghph_reader;
grant execute on function ghph.study_monthly(bigint,date,integer) to ghph_writer,ghph_reader;
grant execute on function ghph.build_study_features(date,bigint[]) to ghph_writer;
grant execute on function ghph.build_maintenance_outcomes(date,integer,bigint[]) to ghph_writer;

commit;
