-- GitHub Project Health, Team 4345
-- 002_pitch_feedback: changes requested after the midpoint pitch
--   1. More than two models          -> models registry, predictions no longer limited to A/B
--   2. Compare 3/6/9/12/18/24 months -> window length is part of every key, window_metrics() function
--   3. Monthly view, heatmaps        -> mv_repo_month (one row per repo per month, zeros included)
--   4. Contributor inactivity impact -> mv_author_month, core_departures() function
--   5. Unmerged PRs, issue solve rate over time -> open PR and issue counts at each month end
--   6. Work vs any interaction, busy repos falsely flagged -> three label definitions, comments and reviews tables
--   7. Several people collecting     -> ingest_queue so each teammate claims repos with their own token

-- 1. Models registry ----------------------------------------------------------

create table ghph.models (
    model_id    text primary key,
    algorithm   text not null,               -- logistic_regression, random_forest, ...
    feature_set text not null,
    description text
);
insert into ghph.models (model_id, algorithm, feature_set, description) values
    ('A', 'logistic_regression', 'basic', 'Stars, forks, age, open issues, days since last commit'),
    ('B', 'logistic_regression', 'basic + concentration', 'A plus contributors, top share, bus factor, Gini, responsiveness, releases');

alter table ghph.predictions drop constraint predictions_model_check;
alter table ghph.predictions add constraint predictions_model_fk
    foreign key (model) references ghph.models(model_id);

-- 2. Window length becomes part of every key ----------------------------------

alter table ghph.repo_features rename column feature_window_days to feature_window_months;
alter table ghph.repo_features alter column feature_window_months type smallint;
alter table ghph.repo_features add constraint repo_features_window_check check (feature_window_months > 0);
alter table ghph.repo_features drop constraint repo_features_pkey;
alter table ghph.repo_features add primary key (repo_id, t0, feature_window_months);
alter table ghph.repo_features add constraint repo_features_t0_month_start check (t0 = date_trunc('month', t0)::date);

alter table ghph.repo_features
    add column gini_contribution  real check (gini_contribution between 0 and 1),
    add column retention_rate     real check (retention_rate between 0 and 1),     -- authors active in first half still active in second half
    add column core_inactive_share real check (core_inactive_share between 0 and 1), -- core authors from first half silent in last 3 months of window
    add column commit_cv          real,                                             -- burstiness: std / mean of monthly commits
    add column prs_open_at_t0     integer,
    add column distinct_reviewers integer;

alter table ghph.repo_labels drop constraint repo_labels_pkey;
alter table ghph.repo_labels add primary key (repo_id, t0, label_window_months);
alter table ghph.repo_labels add constraint repo_labels_t0_month_start check (t0 = date_trunc('month', t0)::date);

alter table ghph.predictions
    add column feature_window_months smallint not null,
    add column label_window_months   smallint not null;
alter table ghph.predictions drop constraint predictions_pkey;
alter table ghph.predictions add primary key (repo_id, t0, feature_window_months, label_window_months, model, run_id);

-- 6. Three stagnation definitions -------------------------------------------
-- stagnant             : no WORK (fewer than 5 human commits and no release) or archived. Unchanged from 001.
-- stagnant_interaction : no work AND almost no community interaction (new issues, PRs, comments).
-- overloaded           : lots of demand but little gets handled. Busy, not dead. Thresholds are a first proposal.

alter table ghph.repo_labels
    add column issues_prs_opened    integer not null,
    add column comments             integer not null,
    add column inbound_handled_rate real check (inbound_handled_rate between 0 and 1), -- issues closed plus PRs merged or closed, over opened
    add column distinct_reviewers   integer;

alter table ghph.repo_labels
    add column stagnant_interaction boolean generated always as
        ((human_commits < 5 and not had_release and (issues_prs_opened + comments) < 10) or archived_in_window) stored,
    add column overloaded boolean generated always as
        (issues_prs_opened >= 24 and coalesce(inbound_handled_rate, 0) < 0.25 and not archived_in_window) stored;

-- New raw tables needed for interaction and review counts -----------------

-- Repo wide comments endpoint: one call per 100 comments, not one call per issue.
create table ghph.issue_comments (
    repo_id      bigint not null references ghph.repos(repo_id) on delete cascade,
    comment_id   bigint not null,
    issue_number integer not null,
    author_id    bigint references ghph.authors(author_id),
    created_at   timestamptz not null,
    primary key (repo_id, comment_id)
);
create index issue_comments_issue_idx  on ghph.issue_comments (repo_id, issue_number, created_at);
create index issue_comments_time_idx   on ghph.issue_comments (repo_id, created_at);
create index issue_comments_author_idx on ghph.issue_comments (author_id);

-- "Not enough people to approve PRs": reviewers per month. Cheapest via GraphQL.
create table ghph.pr_reviews (
    repo_id      bigint not null references ghph.repos(repo_id) on delete cascade,
    review_id    bigint not null,
    pr_number    integer not null,
    reviewer_id  bigint references ghph.authors(author_id),
    state        text not null check (state in ('APPROVED', 'CHANGES_REQUESTED', 'COMMENTED', 'DISMISSED', 'PENDING')),
    submitted_at timestamptz,
    primary key (repo_id, review_id)
);
create index pr_reviews_time_idx     on ghph.pr_reviews (repo_id, submitted_at);
create index pr_reviews_reviewer_idx on ghph.pr_reviews (reviewer_id);

-- 7. Work queue so several teammates can collect in parallel -----------------

create table ghph.ingest_queue (
    full_name   text primary key,                 -- owner/name
    assigned_to text,                             -- teammate name, filled when claimed
    status      text not null default 'todo' check (status in ('todo', 'claimed', 'done', 'failed')),
    claimed_at  timestamptz,
    finished_at timestamptz,
    note        text
);
create index ingest_queue_status_idx on ghph.ingest_queue (status);

-- 3 and 4. Monthly rollups ----------------------------------------------------

-- Human, non merge commits per author per month.
create materialized view ghph.mv_author_month as
select c.repo_id,
       c.author_id,
       date_trunc('month', c.authored_at at time zone 'UTC')::date as month,
       count(*)::int as commits
from ghph.commits c
join ghph.authors a on a.author_id = c.author_id
where not a.is_bot and not c.is_merge
group by 1, 2, 3;
create unique index mv_author_month_key on ghph.mv_author_month (repo_id, month, author_id);

-- One row per repo per month for the last 36 months, including months with zero activity.
create materialized view ghph.mv_repo_month as
with months as (
    select r.repo_id,
           gs::date as month,
           (gs::timestamp at time zone 'UTC') as ms,
           ((gs + interval '1 month')::timestamp at time zone 'UTC') as me
    from ghph.repos r
    cross join lateral generate_series(
        date_trunc('month', greatest(r.created_at, now() - interval '36 months') at time zone 'UTC'),
        date_trunc('month', now() at time zone 'UTC'),
        interval '1 month') gs
),
ranked as (
    select repo_id, month, author_id, commits,
           sum(commits) over (partition by repo_id, month order by commits desc, author_id rows unbounded preceding) as cum,
           sum(commits) over (partition by repo_id, month) as total,
           row_number() over (partition by repo_id, month order by commits desc, author_id) as rk
    from ghph.mv_author_month
),
bus as (
    select repo_id, month,
           max(total)::int as human_commits,
           count(*)::int as active_authors,
           min(rk) filter (where cum >= 0.5 * total)::int as bus_factor_50,
           (max(commits)::real / max(total)) as top_share
    from ranked
    group by 1, 2
)
select m.repo_id,
       m.month,
       coalesce(ca.commits_all, 0)       as commits_all,
       coalesce(b.human_commits, 0)      as human_commits,
       coalesce(b.active_authors, 0)     as active_authors,
       b.bus_factor_50,
       b.top_share,
       coalesce(i.issues_opened, 0)      as issues_opened,
       coalesce(i.issues_closed, 0)      as issues_closed,
       coalesce(i.issues_open_eom, 0)    as issues_open_eom,
       coalesce(i.prs_opened, 0)         as prs_opened,
       coalesce(i.prs_merged, 0)         as prs_merged,
       coalesce(i.prs_closed_unmerged, 0) as prs_closed_unmerged,
       coalesce(i.prs_open_eom, 0)       as prs_open_eom,
       i.median_first_response_hrs,
       coalesce(cm.comments, 0)          as comments,
       coalesce(cm.commenters, 0)        as commenters,
       coalesce(rv.reviews, 0)           as reviews,
       coalesce(rv.reviewers, 0)         as reviewers,
       coalesce(rl.releases, 0)          as releases
from months m
left join bus b on b.repo_id = m.repo_id and b.month = m.month
left join lateral (
    select count(*)::int as commits_all
    from ghph.commits c
    where c.repo_id = m.repo_id and c.authored_at >= m.ms and c.authored_at < m.me
) ca on true
left join lateral (
    select count(*) filter (where not is_pr and created_at >= m.ms and created_at < m.me)::int as issues_opened,
           count(*) filter (where not is_pr and closed_at  >= m.ms and closed_at  < m.me)::int as issues_closed,
           count(*) filter (where not is_pr and (closed_at is null or closed_at >= m.me))::int as issues_open_eom,
           count(*) filter (where is_pr and created_at >= m.ms and created_at < m.me)::int as prs_opened,
           count(*) filter (where is_pr and merged_at  >= m.ms and merged_at  < m.me)::int as prs_merged,
           count(*) filter (where is_pr and merged_at is null and closed_at >= m.ms and closed_at < m.me)::int as prs_closed_unmerged,
           count(*) filter (where is_pr and (closed_at is null or closed_at >= m.me))::int as prs_open_eom,
           (percentile_cont(0.5) within group (order by extract(epoch from first_response_at - created_at) / 3600.0)
                filter (where created_at >= m.ms and created_at < m.me and first_response_at is not null))::real
                as median_first_response_hrs
    from ghph.issues i
    where i.repo_id = m.repo_id and i.created_at < m.me
) i on true
left join lateral (
    select count(*)::int as comments, count(distinct author_id)::int as commenters
    from ghph.issue_comments c
    where c.repo_id = m.repo_id and c.created_at >= m.ms and c.created_at < m.me
) cm on true
left join lateral (
    select count(*)::int as reviews, count(distinct reviewer_id)::int as reviewers
    from ghph.pr_reviews r
    where r.repo_id = m.repo_id and r.submitted_at >= m.ms and r.submitted_at < m.me
) rv on true
left join lateral (
    select count(*)::int as releases
    from ghph.releases r
    where r.repo_id = m.repo_id and r.published_at >= m.ms and r.published_at < m.me
) rl on true;
create unique index mv_repo_month_key on ghph.mv_repo_month (repo_id, month);

-- Writers refresh the rollups after each load. Runs as the owner, so writers need no extra rights.
create function ghph.refresh_rollups()
returns void
language plpgsql
security definer
set search_path = ghph, pg_temp
set statement_timeout = '15min'
as $$
begin
    refresh materialized view ghph.mv_author_month;
    refresh materialized view ghph.mv_repo_month;
end
$$;
revoke all on function ghph.refresh_rollups() from public;
grant execute on function ghph.refresh_rollups() to ghph_writer;

-- 2. Metrics over any window ending at t0: window_metrics('2024-11-01', 6) ---
-- Window is the p_months full months before t0. t0 must be the first of a month.
create function ghph.window_metrics(p_t0 date, p_months int)
returns table (
    repo_id              bigint,
    t0                   date,
    window_months        int,
    human_commits        bigint,
    active_authors       bigint,
    bus_factor_50        int,
    top_share            real,
    gini_contribution    real,
    months_with_commits  int,
    commit_cv            real,
    prs_opened           bigint,
    prs_merged           bigint,
    prs_open_at_t0       int,
    issues_opened        bigint,
    issues_closed        bigint,
    issue_close_rate     real,
    median_first_response_hrs real,
    reviewers_max_month  int,
    releases             bigint
)
language sql
stable
set search_path = ghph, pg_temp
as $$
    with bounds as (
        select p_t0 as t0, (p_t0 - make_interval(months => p_months))::date as w0
        where p_t0 = date_trunc('month', p_t0)::date and p_months > 0
    ),
    authors_in as (
        select am.repo_id, am.author_id, sum(am.commits) as commits
        from mv_author_month am, bounds b
        where am.month >= b.w0 and am.month < b.t0
        group by 1, 2
    ),
    ranked as (
        select repo_id, commits,
               sum(commits) over (partition by repo_id order by commits desc, author_id rows unbounded preceding) as cum,
               sum(commits) over (partition by repo_id) as total,
               row_number() over (partition by repo_id order by commits desc, author_id) as rk_desc,
               row_number() over (partition by repo_id order by commits asc, author_id) as rk_asc,
               count(*)     over (partition by repo_id) as n
        from authors_in
    ),
    conc as (
        select repo_id,
               max(total)::bigint as human_commits,
               max(n)::bigint as active_authors,
               min(rk_desc) filter (where cum >= 0.5 * total)::int as bus_factor_50,
               (max(commits)::real / nullif(max(total), 0))::real as top_share,
               (sum((2 * rk_asc - n - 1) * commits)::real / nullif(max(n) * max(total), 0))::real as gini_contribution
        from ranked
        group by repo_id
    ),
    monthly as (
        select rm.repo_id,
               count(*) filter (where rm.human_commits > 0)::int as months_with_commits,
               (stddev_pop(rm.human_commits) / nullif(avg(rm.human_commits), 0))::real as commit_cv,
               sum(rm.prs_opened)::bigint as prs_opened,
               sum(rm.prs_merged)::bigint as prs_merged,
               sum(rm.issues_opened)::bigint as issues_opened,
               sum(rm.issues_closed)::bigint as issues_closed,
               max(rm.reviewers)::int as reviewers_max_month,
               sum(rm.releases)::bigint as releases,
               (array_agg(rm.prs_open_eom order by rm.month desc))[1] as prs_open_at_t0,
               (percentile_cont(0.5) within group (order by rm.median_first_response_hrs))::real as median_first_response_hrs
        from mv_repo_month rm, bounds b
        where rm.month >= b.w0 and rm.month < b.t0
        group by rm.repo_id
    )
    select mo.repo_id,
           p_t0,
           p_months,
           coalesce(c.human_commits, 0),
           coalesce(c.active_authors, 0),
           c.bus_factor_50,
           c.top_share,
           c.gini_contribution,
           mo.months_with_commits,
           mo.commit_cv,
           mo.prs_opened,
           mo.prs_merged,
           mo.prs_open_at_t0,
           mo.issues_opened,
           mo.issues_closed,
           (mo.issues_closed::real / nullif(mo.issues_opened, 0))::real,
           mo.median_first_response_hrs,
           mo.reviewers_max_month,
           mo.releases
    from monthly mo
    left join conc c on c.repo_id = mo.repo_id
$$;

-- 4. Core contributor departure: core = fewest authors covering 50 percent of human
-- commits in the p_before months before t0. Departed = zero commits in the p_after months after t0.
create function ghph.core_departures(p_t0 date, p_before int default 12, p_after int default 12)
returns table (
    repo_id                  bigint,
    core_authors             int,
    core_departed            int,
    departed_commit_share    real   -- share of pre t0 human commits written by core authors who then went silent
)
language sql
stable
set search_path = ghph, pg_temp
as $$
    with before as (
        select repo_id, author_id, sum(commits) as commits
        from mv_author_month
        where month >= (p_t0 - make_interval(months => p_before))::date and month < p_t0
        group by 1, 2
    ),
    ranked as (
        select repo_id, author_id, commits,
               sum(commits) over (partition by repo_id order by commits desc, author_id rows unbounded preceding) as cum,
               sum(commits) over (partition by repo_id) as total
        from before
    ),
    core as (
        select repo_id, author_id, commits, total
        from ranked
        where cum - commits < 0.5 * total          -- author needed to reach 50 percent
    ),
    after as (
        select distinct repo_id, author_id
        from mv_author_month
        where month >= p_t0 and month < (p_t0 + make_interval(months => p_after))::date
    )
    select c.repo_id,
           count(*)::int,
           count(*) filter (where a.author_id is null)::int,
           (sum(c.commits) filter (where a.author_id is null)::real / max(c.total))::real
    from core c
    left join after a on a.repo_id = c.repo_id and a.author_id = c.author_id
    group by c.repo_id
$$;

-- Dashboard view, long format: one row per repo, t0, windows and model (latest run) --
drop view ghph.v_dashboard;
create view ghph.v_dashboard with (security_invoker = true) as
with latest as (
    select distinct on (repo_id, t0, feature_window_months, label_window_months, model)
           repo_id, t0, feature_window_months, label_window_months, model, run_id, split, probability, predicted_label
    from ghph.predictions
    order by repo_id, t0, feature_window_months, label_window_months, model, created_at desc
)
select r.repo_id, r.full_name, r.primary_language, r.stars, r.forks, r.archived,
       f.t0, f.feature_window_months, l.label_window_months,
       f.contributors_window, f.top_contributor_share, f.bus_factor_50, f.gini_contribution,
       f.retention_rate, f.core_inactive_share, f.commit_cv, f.days_since_last_commit,
       f.prs_open_at_t0, f.releases_prior_12m,
       l.stagnant, l.stagnant_interaction, l.overloaded,
       p.model, m.algorithm, p.run_id, p.split, p.probability, p.predicted_label
from ghph.repos r
join ghph.repo_features f on f.repo_id = r.repo_id
left join ghph.repo_labels l on l.repo_id = f.repo_id and l.t0 = f.t0
left join latest p on p.repo_id = f.repo_id and p.t0 = f.t0
                  and p.feature_window_months = f.feature_window_months
                  and p.label_window_months = l.label_window_months
left join ghph.models m on m.model_id = p.model;

-- Access for everything new -----------------------------------------------
grant select, insert, update, delete on ghph.models, ghph.issue_comments, ghph.pr_reviews, ghph.ingest_queue to ghph_writer;
grant select on ghph.models, ghph.issue_comments, ghph.pr_reviews, ghph.ingest_queue,
                ghph.mv_author_month, ghph.mv_repo_month, ghph.v_dashboard to ghph_reader, ghph_writer;
revoke insert, update, delete on ghph.mv_author_month, ghph.mv_repo_month from ghph_writer;
grant execute on function ghph.window_metrics(date, int), ghph.core_departures(date, int, int) to ghph_reader, ghph_writer;
revoke all on function ghph.window_metrics(date, int), ghph.core_departures(date, int, int) from public;
