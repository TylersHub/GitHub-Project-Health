-- GitHub Project Health, Team 4345
-- 003_audit_fixes: fixes from a critical review of 001 and 002
--
--  1. Monthly rollup only covered the last 36 months before NOW, so 18 and 24 month
--     feature windows before a Nov 2024 t0 were silently truncated. Months now run from the
--     start of pulled history (repos.history_from) to the last COMPLETE month before the snapshot.
--  2. The rollup ended at the current month, so months after the data pull showed up as zero
--     activity (fake stagnation). Fixed by item 1.
--  3. Leakage: first response and close times in window metrics included responses that happened
--     AFTER t0. Responsiveness is now computed from issues directly with every timestamp before t0.
--  4. issue_close_rate could exceed 1 (closing old backlog) and break the 0..1 check. Rates are now
--     "share of items opened in the window that were closed or merged before t0".
--  5. Label thresholds were absolute, so a 3 month label used the same 5 commit bar as a 24 month
--     label. Thresholds now scale with label_window_months (stated per 12 months).
--  6. Features and labels were meant to be computed in Python, duplicating the SQL logic.
--     build_features() and build_labels() now fill those tables from one definition.
--  7. Label and departure windows could extend past the data snapshot. build_labels() skips repos
--     whose label window is not complete; core_departures() reports after_window_complete.
--  8. Bad arguments (t0 not on the 1st, zero months) returned empty results silently; now they raise.
--  9. One person split across a linked account and an unlinked email counted as two contributors.
--     authors.canonical_author_id merges identities in every rollup.
-- 10. Bot detection depended entirely on the loader. A trigger now flags [bot] logins and known
--     automation accounts.
-- 11. Merge detection depended on the loader remembering a boolean. commits.parent_count is stored
--     and is_merge is derived from it. commits.author_id is now required.
-- 12. first_response_at depended on the loader. It is now derived from issue_comments and
--     pr_reviews (first response by a different, non bot person) during refresh_rollups().
-- 13. v_dashboard showed no predictions for repos without labels (for example scoring current repos
--     for the demo). Predictions now join to features; labels join on the prediction's label window.
-- 14. predictions had no link to the feature row it was scored from, and its model foreign key had
--     no index. Both added.
-- 15. New functions were executable by PUBLIC by default. Default revoked; explicit grants only.

alter default privileges in schema ghph revoke execute on functions from public;

-- Drop dependents that are rebuilt below --------------------------------------
drop view ghph.v_dashboard;
drop function ghph.window_metrics(date, int);
drop function ghph.core_departures(date, int, int);
drop materialized view ghph.mv_repo_month;
drop materialized view ghph.mv_author_month;

-- Helper ------------------------------------------------------------------------
create function ghph.check_month_start(p_t0 date, p_months int)
returns void
language plpgsql
immutable
set search_path = ghph, pg_temp
as $$
begin
    if p_t0 is null or p_t0 <> date_trunc('month', p_t0)::date then
        raise exception 't0 must be the first day of a month, got %', p_t0;
    end if;
    if p_months is null or p_months < 1 or p_months > 60 then
        raise exception 'window must be between 1 and 60 months, got %', p_months;
    end if;
end
$$;

-- 1. Repos: record where pulled history starts ----------------------------------
alter table ghph.repos add column history_from date;
comment on column ghph.repos.history_from is 'first day of the history the loader pulled (the since date); months before it are not trusted';

-- 9 and 10. Authors: identity merge and automatic bot flag ---------------------------
alter table ghph.authors
    add column canonical_author_id bigint references ghph.authors(author_id),
    add constraint authors_canonical_not_self check (canonical_author_id is distinct from author_id);
create index authors_canonical_idx on ghph.authors (canonical_author_id);
comment on column ghph.authors.canonical_author_id is 'set when this identity is the same person as another author row; rollups count the canonical row';

create function ghph.flag_bot()
returns trigger
language plpgsql
set search_path = ghph, pg_temp
as $$
begin
    if new.login is not null and (
           new.login ~* '\[bot\]$'
        or lower(new.login) in ('dependabot', 'dependabot-preview', 'renovate', 'renovate-bot',
                                'github-actions', 'pre-commit-ci', 'codecov', 'imgbot', 'greenkeeper',
                                'pyup-bot', 'allcontributors', 'snyk-bot', 'mergify', 'web-flow')) then
        new.is_bot := true;
    end if;
    return new;
end
$$;
create trigger authors_flag_bot
    before insert or update of login, is_bot on ghph.authors
    for each row execute function ghph.flag_bot();

-- 11. Commits: store parent count, derive merge flag, require an author -----------------
alter table ghph.commits drop column is_merge;
alter table ghph.commits add column parent_count smallint not null default 1 check (parent_count >= 0);
alter table ghph.commits add column is_merge boolean generated always as (parent_count > 1) stored;
alter table ghph.commits alter column author_id set not null;

-- 5. Labels scale with window length --------------------------------------------------
alter table ghph.repo_labels drop column stagnant, drop column stagnant_interaction, drop column overloaded;
alter table ghph.repo_labels
    add column stagnant boolean generated always as
        ((human_commits * 12 < 5 * label_window_months and not had_release) or archived_in_window) stored,
    add column stagnant_interaction boolean generated always as
        ((human_commits * 12 < 5 * label_window_months and not had_release
          and (issues_prs_opened + comments) * 12 < 10 * label_window_months) or archived_in_window) stored,
    add column overloaded boolean generated always as
        (issues_prs_opened * 12 >= 24 * label_window_months
         and coalesce(inbound_handled_rate, 0) < 0.25 and not archived_in_window) stored;
comment on column ghph.repo_labels.stagnant is 'per 12 months: fewer than 5 human commits and no release, or archived';
comment on column ghph.repo_labels.stagnant_interaction is 'per 12 months: stagnant and fewer than 10 new issues, PRs and comments, or archived';
comment on column ghph.repo_labels.overloaded is 'per 12 months: 24 or more new issues and PRs, under 25 percent of them handled in the window';
comment on column ghph.repo_labels.archived_in_window is 'archived at snapshot time; GitHub does not expose the archive date';

-- 14. Predictions link to their feature row; index the model key ----------------------
alter table ghph.predictions add constraint predictions_features_fk
    foreign key (repo_id, t0, feature_window_months)
    references ghph.repo_features (repo_id, t0, feature_window_months) on delete cascade;
create index predictions_model_idx on ghph.predictions (model);

alter table ghph.ingest_queue add column repo_id bigint;

-- 1, 2, 9. Rebuilt monthly rollups ----------------------------------------------------

create materialized view ghph.mv_author_month as
select c.repo_id,
       coalesce(a.canonical_author_id, a.author_id) as author_id,
       date_trunc('month', c.authored_at at time zone 'UTC')::date as month,
       count(*)::int as commits
from ghph.commits c
join ghph.authors a on a.author_id = c.author_id
where not a.is_bot and not c.is_merge
group by 1, 2, 3;
create unique index mv_author_month_key on ghph.mv_author_month (repo_id, month, author_id);

create materialized view ghph.mv_repo_month as
with act as (
    select repo_id, min(first_at) as first_at
    from (
        select repo_id, min(authored_at) as first_at from ghph.commits group by 1
        union all select repo_id, min(created_at) from ghph.issues group by 1
        union all select repo_id, min(created_at) from ghph.issue_comments group by 1
        union all select repo_id, min(published_at) from ghph.releases group by 1
    ) u
    group by 1
),
bounds as (
    select r.repo_id,
           greatest(
               date_trunc('month', coalesce(r.history_from::timestamptz, a.first_at, r.created_at) at time zone 'UTC'),
               date_trunc('month', r.created_at at time zone 'UTC')) as m0,
           date_trunc('month', r.snapshot_at at time zone 'UTC') - interval '1 month' as m1   -- last complete month
    from ghph.repos r
    left join act a on a.repo_id = r.repo_id
),
months as (
    select b.repo_id,
           gs::date as month,
           gs at time zone 'UTC' as ms,
           (gs + interval '1 month') at time zone 'UTC' as me
    from bounds b
    cross join lateral generate_series(b.m0, b.m1, interval '1 month') gs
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
       coalesce(ca.commits_all, 0)        as commits_all,
       coalesce(b.human_commits, 0)       as human_commits,
       coalesce(b.active_authors, 0)      as active_authors,
       b.bus_factor_50,
       b.top_share,
       coalesce(i.issues_opened, 0)       as issues_opened,
       coalesce(i.issues_closed, 0)       as issues_closed,
       coalesce(i.issues_open_eom, 0)     as issues_open_eom,
       coalesce(i.prs_opened, 0)          as prs_opened,
       coalesce(i.prs_merged, 0)          as prs_merged,
       coalesce(i.prs_closed_unmerged, 0) as prs_closed_unmerged,
       coalesce(i.prs_open_eom, 0)        as prs_open_eom,
       i.median_first_response_hrs,
       coalesce(cm.comments, 0)           as comments,
       coalesce(cm.commenters, 0)         as commenters,
       coalesce(rv.reviews, 0)            as reviews,
       coalesce(rv.reviewers, 0)          as reviewers,
       coalesce(rl.releases, 0)           as releases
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
comment on materialized view ghph.mv_repo_month is 'one row per repo per month, from pulled history start to the last complete month before the snapshot; for charts, not for features';

-- 12. First response derived from comments and reviews ---------------------------------
create function ghph.derive_first_response()
returns integer
language plpgsql
set search_path = ghph, pg_temp
as $$
declare n integer;
begin
    update ghph.issues i
    set first_response_at = x.first_at
    from (
        select i2.repo_id, i2.number, min(e.at) as first_at
        from ghph.issues i2
        left join ghph.authors ia on ia.author_id = i2.author_id
        join lateral (
            select c.created_at as at, c.author_id
            from ghph.issue_comments c
            where c.repo_id = i2.repo_id and c.issue_number = i2.number
            union all
            select r.submitted_at, r.reviewer_id
            from ghph.pr_reviews r
            where i2.is_pr and r.repo_id = i2.repo_id and r.pr_number = i2.number and r.submitted_at is not null
        ) e on true
        join ghph.authors ea on ea.author_id = e.author_id
        where i2.first_response_at is null
          and not ea.is_bot
          and e.at >= i2.created_at
          and coalesce(ea.canonical_author_id, ea.author_id)
              is distinct from coalesce(ia.canonical_author_id, ia.author_id)
        group by i2.repo_id, i2.number
    ) x
    where i.repo_id = x.repo_id and i.number = x.number and i.first_response_at is null;
    get diagnostics n = row_count;
    return n;
end
$$;

create or replace function ghph.refresh_rollups()
returns void
language plpgsql
security definer
set search_path = ghph, pg_temp
set statement_timeout = '15min'
as $$
begin
    perform ghph.derive_first_response();
    refresh materialized view ghph.mv_author_month;
    refresh materialized view ghph.mv_repo_month;
end
$$;

-- 3, 4, 8. Window metrics, leakage safe -------------------------------------------------
create function ghph.window_metrics(p_t0 date, p_months int)
returns table (
    repo_id                   bigint,
    t0                        date,
    window_months             int,
    months_covered            int,
    window_complete           boolean,
    human_commits             bigint,
    active_authors            bigint,
    bus_factor_50             int,
    top_share                 real,
    gini_contribution         real,
    retention_rate            real,
    core_inactive_share       real,
    months_with_commits       int,
    commit_cv                 real,
    last_commit_at            timestamptz,
    days_since_last_commit    int,
    prs_opened                bigint,
    pr_merge_rate             real,
    prs_open_at_t0            int,
    issues_opened             bigint,
    issue_close_rate          real,
    issues_open_at_t0         int,
    median_first_response_hrs real,
    median_close_hrs          real,
    reviewers_window          bigint,
    releases_window           bigint,
    releases_prior_12m        bigint
)
language plpgsql
stable
set search_path = ghph, pg_temp
as $$
#variable_conflict use_column
declare
    v_w0    date;
    v_mid   date;
    v_tail  date;
    v_t0ts  timestamptz;
    v_w0ts  timestamptz;
begin
    perform ghph.check_month_start(p_t0, p_months);
    v_w0   := (p_t0 - make_interval(months => p_months))::date;
    v_mid  := (v_w0 + make_interval(months => p_months / 2))::date;
    v_tail := (p_t0 - make_interval(months => greatest(1, ceil(p_months / 4.0)::int)))::date;
    v_t0ts := p_t0::timestamp at time zone 'UTC';
    v_w0ts := v_w0::timestamp at time zone 'UTC';

    return query
    with am as (
        select a.repo_id, a.author_id, a.month, a.commits
        from ghph.mv_author_month a
        where a.month >= v_w0 and a.month < p_t0
    ),
    authors_in as (
        select am.repo_id, am.author_id, sum(am.commits)::bigint as commits
        from am group by 1, 2
    ),
    ranked as (
        select ai.repo_id, ai.author_id, ai.commits,
               sum(ai.commits) over (partition by ai.repo_id order by ai.commits desc, ai.author_id rows unbounded preceding) as cum,
               sum(ai.commits) over (partition by ai.repo_id) as total,
               row_number() over (partition by ai.repo_id order by ai.commits desc, ai.author_id) as rk_desc,
               row_number() over (partition by ai.repo_id order by ai.commits asc, ai.author_id) as rk_asc,
               count(*)     over (partition by ai.repo_id) as n
        from authors_in ai
    ),
    conc as (
        select rk.repo_id,
               max(rk.total)::bigint as human_commits,
               max(rk.n)::bigint as active_authors,
               min(rk.rk_desc) filter (where rk.cum >= 0.5 * rk.total)::int as bus_factor_50,
               (max(rk.commits)::real / nullif(max(rk.total), 0))::real as top_share,
               (sum((2 * rk.rk_asc - rk.n - 1) * rk.commits)::real / nullif(max(rk.n) * max(rk.total), 0))::real as gini_contribution
        from ranked rk
        group by rk.repo_id
    ),
    per_author as (
        select am.repo_id, am.author_id,
               bool_or(am.month < v_mid) as in_first,
               bool_or(am.month >= v_mid) as in_second
        from am group by 1, 2
    ),
    ret as (
        select pa.repo_id,
               ((count(*) filter (where pa.in_first and pa.in_second))::real
                 / nullif(count(*) filter (where pa.in_first), 0))::real as retention_rate
        from per_author pa group by 1
    ),
    core as (
        select rk.repo_id, rk.author_id from ranked rk where rk.cum - rk.commits < 0.5 * rk.total
    ),
    tail as (
        select distinct am.repo_id, am.author_id from am where am.month >= v_tail
    ),
    ci as (
        select c.repo_id,
               ((count(*) filter (where t.author_id is null))::real / count(*))::real as core_inactive_share
        from core c
        left join tail t on t.repo_id = c.repo_id and t.author_id = c.author_id
        group by 1
    ),
    monthly as (
        select rm.repo_id,
               count(*)::int as months_covered,
               count(*) filter (where rm.human_commits > 0)::int as months_with_commits,
               (stddev_pop(rm.human_commits) / nullif(avg(rm.human_commits), 0))::real as commit_cv,
               sum(rm.prs_opened)::bigint as prs_opened,
               sum(rm.issues_opened)::bigint as issues_opened,
               max(rm.prs_open_eom) filter (where rm.month = (p_t0 - interval '1 month')::date)::int as prs_open_at_t0,
               max(rm.issues_open_eom) filter (where rm.month = (p_t0 - interval '1 month')::date)::int as issues_open_at_t0,
               sum(rm.releases)::bigint as releases_window
        from ghph.mv_repo_month rm
        where rm.month >= v_w0 and rm.month < p_t0
        group by rm.repo_id
    ),
    iss as (
        -- only items opened in the window, only outcomes observed before t0
        select i.repo_id,
               ((count(*) filter (where not i.is_pr and i.closed_at < v_t0ts))::real
                 / nullif(count(*) filter (where not i.is_pr), 0))::real as issue_close_rate,
               ((count(*) filter (where i.is_pr and i.merged_at < v_t0ts))::real
                 / nullif(count(*) filter (where i.is_pr), 0))::real as pr_merge_rate,
               (percentile_cont(0.5) within group (order by extract(epoch from i.first_response_at - i.created_at) / 3600.0)
                    filter (where i.first_response_at < v_t0ts))::real as median_first_response_hrs,
               (percentile_cont(0.5) within group (order by extract(epoch from i.closed_at - i.created_at) / 3600.0)
                    filter (where not i.is_pr and i.closed_at < v_t0ts))::real as median_close_hrs
        from ghph.issues i
        where i.created_at >= v_w0ts and i.created_at < v_t0ts
        group by i.repo_id
    ),
    rev as (
        select r.repo_id, count(distinct coalesce(a.canonical_author_id, a.author_id))::bigint as reviewers_window
        from ghph.pr_reviews r
        join ghph.authors a on a.author_id = r.reviewer_id
        where r.submitted_at >= v_w0ts and r.submitted_at < v_t0ts and not a.is_bot
        group by r.repo_id
    ),
    lc as (
        select c.repo_id, max(c.authored_at) as last_commit_at
        from ghph.commits c
        join ghph.authors a on a.author_id = c.author_id
        where c.authored_at < v_t0ts and not a.is_bot and not c.is_merge
        group by c.repo_id
    ),
    rel12 as (
        select r.repo_id, count(*)::bigint as releases_prior_12m
        from ghph.releases r
        where r.published_at >= (p_t0 - interval '12 months')::timestamp at time zone 'UTC'
          and r.published_at < v_t0ts
        group by r.repo_id
    )
    select mo.repo_id,
           p_t0,
           p_months,
           mo.months_covered,
           mo.months_covered = p_months,
           coalesce(c.human_commits, 0),
           coalesce(c.active_authors, 0),
           c.bus_factor_50,
           c.top_share,
           c.gini_contribution,
           ret.retention_rate,
           ci.core_inactive_share,
           mo.months_with_commits,
           mo.commit_cv,
           lc.last_commit_at,
           (p_t0 - (lc.last_commit_at at time zone 'UTC')::date)::int,
           mo.prs_opened,
           iss.pr_merge_rate,
           mo.prs_open_at_t0,
           mo.issues_opened,
           iss.issue_close_rate,
           mo.issues_open_at_t0,
           iss.median_first_response_hrs,
           iss.median_close_hrs,
           coalesce(rev.reviewers_window, 0),
           mo.releases_window,
           coalesce(rel12.releases_prior_12m, 0)
    from monthly mo
    left join conc  c   on c.repo_id   = mo.repo_id
    left join ret       on ret.repo_id = mo.repo_id
    left join ci        on ci.repo_id  = mo.repo_id
    left join iss       on iss.repo_id = mo.repo_id
    left join rev       on rev.repo_id = mo.repo_id
    left join lc        on lc.repo_id  = mo.repo_id
    left join rel12     on rel12.repo_id = mo.repo_id;
end
$$;

-- 7, 8. Core departures with coverage flag ------------------------------------------------
create function ghph.core_departures(p_t0 date, p_before int default 12, p_after int default 12)
returns table (
    repo_id               bigint,
    core_authors          int,
    core_departed         int,
    departed_commit_share real,
    after_window_complete boolean
)
language plpgsql
stable
set search_path = ghph, pg_temp
as $$
#variable_conflict use_column
begin
    perform ghph.check_month_start(p_t0, p_before);
    perform ghph.check_month_start(p_t0, p_after);
    return query
    with before as (
        select a.repo_id, a.author_id, sum(a.commits) as commits
        from ghph.mv_author_month a
        where a.month >= (p_t0 - make_interval(months => p_before))::date and a.month < p_t0
        group by 1, 2
    ),
    ranked as (
        select b.repo_id, b.author_id, b.commits,
               sum(b.commits) over (partition by b.repo_id order by b.commits desc, b.author_id rows unbounded preceding) as cum,
               sum(b.commits) over (partition by b.repo_id) as total
        from before b
    ),
    core as (
        select rk.repo_id, rk.author_id, rk.commits, rk.total
        from ranked rk
        where rk.cum - rk.commits < 0.5 * rk.total
    ),
    after as (
        select distinct a.repo_id, a.author_id
        from ghph.mv_author_month a
        where a.month >= p_t0 and a.month < (p_t0 + make_interval(months => p_after))::date
    ),
    coverage as (
        select rm.repo_id, max(rm.month) as last_month
        from ghph.mv_repo_month rm group by 1
    )
    select c.repo_id,
           count(*)::int,
           count(*) filter (where af.author_id is null)::int,
           (sum(c.commits) filter (where af.author_id is null)::real / max(c.total))::real,
           coalesce(bool_and(cov.last_month >= (p_t0 + make_interval(months => p_after - 1))::date), false)
    from core c
    left join after af on af.repo_id = c.repo_id and af.author_id = c.author_id
    left join coverage cov on cov.repo_id = c.repo_id
    group by c.repo_id;
end
$$;

-- 6. One definition for features and labels ------------------------------------------------
create function ghph.build_features(p_t0 date, p_months int)
returns integer
language plpgsql
set search_path = ghph, pg_temp
as $$
declare n integer;
begin
    perform ghph.check_month_start(p_t0, p_months);
    insert into ghph.repo_features as f (
        repo_id, t0, feature_window_months,
        log_stars, log_forks, repo_age_days, open_issues_at_t0, days_since_last_commit,
        contributors_window, top_contributor_share, bus_factor_50, gini_contribution,
        retention_rate, core_inactive_share, commit_cv,
        median_first_response_hrs, median_close_hrs, issue_close_rate, pr_merge_rate,
        prs_open_at_t0, distinct_reviewers, releases_prior_12m, computed_at)
    select w.repo_id, p_t0, p_months,
           ln(1 + coalesce(r.stars, 0)), ln(1 + coalesce(r.forks, 0)),
           (p_t0 - (r.created_at at time zone 'UTC')::date), w.issues_open_at_t0, w.days_since_last_commit,
           w.active_authors, w.top_share, w.bus_factor_50, w.gini_contribution,
           w.retention_rate, w.core_inactive_share, w.commit_cv,
           w.median_first_response_hrs, w.median_close_hrs, w.issue_close_rate, w.pr_merge_rate,
           w.prs_open_at_t0, w.reviewers_window, w.releases_prior_12m, now()
    from ghph.window_metrics(p_t0, p_months) w
    join ghph.repos r on r.repo_id = w.repo_id
    where w.window_complete
      and r.created_at < (p_t0 - make_interval(months => p_months))::timestamp at time zone 'UTC'
    on conflict (repo_id, t0, feature_window_months) do update set
        log_stars = excluded.log_stars, log_forks = excluded.log_forks,
        repo_age_days = excluded.repo_age_days, open_issues_at_t0 = excluded.open_issues_at_t0,
        days_since_last_commit = excluded.days_since_last_commit,
        contributors_window = excluded.contributors_window, top_contributor_share = excluded.top_contributor_share,
        bus_factor_50 = excluded.bus_factor_50, gini_contribution = excluded.gini_contribution,
        retention_rate = excluded.retention_rate, core_inactive_share = excluded.core_inactive_share,
        commit_cv = excluded.commit_cv, median_first_response_hrs = excluded.median_first_response_hrs,
        median_close_hrs = excluded.median_close_hrs, issue_close_rate = excluded.issue_close_rate,
        pr_merge_rate = excluded.pr_merge_rate, prs_open_at_t0 = excluded.prs_open_at_t0,
        distinct_reviewers = excluded.distinct_reviewers, releases_prior_12m = excluded.releases_prior_12m,
        computed_at = excluded.computed_at;
    get diagnostics n = row_count;
    return n;
end
$$;
comment on function ghph.build_features(date, int) is 'fills repo_features for one t0 and window; skips repos whose window is not fully covered or that are younger than the window';

create function ghph.build_labels(p_t0 date, p_months int)
returns integer
language plpgsql
set search_path = ghph, pg_temp
as $$
declare
    n      integer;
    v_t1   date;
    v_t0ts timestamptz;
    v_t1ts timestamptz;
begin
    perform ghph.check_month_start(p_t0, p_months);
    v_t1   := (p_t0 + make_interval(months => p_months))::date;
    v_t0ts := p_t0::timestamp at time zone 'UTC';
    v_t1ts := v_t1::timestamp at time zone 'UTC';

    insert into ghph.repo_labels as l (
        repo_id, t0, label_window_months, human_commits, had_release, archived_in_window,
        issues_prs_opened, comments, inbound_handled_rate, distinct_reviewers, computed_at)
    select r.repo_id, p_t0, p_months,
           coalesce(hc.n, 0),
           coalesce(rl.n, 0) > 0,
           r.archived,
           coalesce(io.opened, 0),
           coalesce(cm.n, 0),
           io.handled_rate,
           coalesce(rv.n, 0),
           now()
    from ghph.repos r
    left join lateral (
        select sum(a.commits)::int as n from ghph.mv_author_month a
        where a.repo_id = r.repo_id and a.month >= p_t0 and a.month < v_t1
    ) hc on true
    left join lateral (
        select count(*)::int as n from ghph.releases x
        where x.repo_id = r.repo_id and x.published_at >= v_t0ts and x.published_at < v_t1ts
    ) rl on true
    left join lateral (
        select count(*)::int as opened,
               ((count(*) filter (where x.closed_at < v_t1ts))::real / nullif(count(*), 0))::real as handled_rate
        from ghph.issues x
        where x.repo_id = r.repo_id and x.created_at >= v_t0ts and x.created_at < v_t1ts
    ) io on true
    left join lateral (
        select count(*)::int as n from ghph.issue_comments x
        where x.repo_id = r.repo_id and x.created_at >= v_t0ts and x.created_at < v_t1ts
    ) cm on true
    left join lateral (
        select count(distinct coalesce(a.canonical_author_id, a.author_id))::int as n
        from ghph.pr_reviews x join ghph.authors a on a.author_id = x.reviewer_id
        where x.repo_id = r.repo_id and x.submitted_at >= v_t0ts and x.submitted_at < v_t1ts and not a.is_bot
    ) rv on true
    where r.created_at < v_t0ts
      and date_trunc('month', r.snapshot_at at time zone 'UTC')::date >= v_t1   -- label window fully observed
    on conflict (repo_id, t0, label_window_months) do update set
        human_commits = excluded.human_commits, had_release = excluded.had_release,
        archived_in_window = excluded.archived_in_window, issues_prs_opened = excluded.issues_prs_opened,
        comments = excluded.comments, inbound_handled_rate = excluded.inbound_handled_rate,
        distinct_reviewers = excluded.distinct_reviewers, computed_at = excluded.computed_at;
    get diagnostics n = row_count;
    return n;
end
$$;
comment on function ghph.build_labels(date, int) is 'fills repo_labels for one t0 and label window; skips repos whose label window ends after the data snapshot';

-- 13. Dashboard views ----------------------------------------------------------------
create view ghph.v_dashboard with (security_invoker = true) as
with latest as (
    select distinct on (repo_id, t0, feature_window_months, label_window_months, model)
           repo_id, t0, feature_window_months, label_window_months, model, run_id, split, probability, predicted_label
    from ghph.predictions
    order by repo_id, t0, feature_window_months, label_window_months, model, created_at desc
)
select r.repo_id, r.full_name, r.primary_language, r.stars, r.forks, r.archived,
       f.t0, f.feature_window_months, p.label_window_months,
       f.contributors_window, f.top_contributor_share, f.bus_factor_50, f.gini_contribution,
       f.retention_rate, f.core_inactive_share, f.commit_cv, f.days_since_last_commit,
       f.prs_open_at_t0, f.releases_prior_12m,
       l.stagnant, l.stagnant_interaction, l.overloaded,
       p.model, m.algorithm, p.run_id, p.split, p.probability, p.predicted_label
from ghph.repo_features f
join ghph.repos r on r.repo_id = f.repo_id
left join latest p on p.repo_id = f.repo_id and p.t0 = f.t0 and p.feature_window_months = f.feature_window_months
left join ghph.repo_labels l on l.repo_id = f.repo_id and l.t0 = f.t0 and l.label_window_months = p.label_window_months
left join ghph.models m on m.model_id = p.model;

-- Features next to every label window, for analysis before any model exists.
create view ghph.v_features_labels with (security_invoker = true) as
select f.*, l.label_window_months, l.human_commits as label_human_commits, l.had_release,
       l.issues_prs_opened, l.comments, l.inbound_handled_rate, l.archived_in_window,
       l.stagnant, l.stagnant_interaction, l.overloaded
from ghph.repo_features f
join ghph.repo_labels l on l.repo_id = f.repo_id and l.t0 = f.t0;

-- 15. Access -------------------------------------------------------------------------
revoke all on function ghph.check_month_start(date, int), ghph.flag_bot(), ghph.derive_first_response(),
                       ghph.window_metrics(date, int), ghph.core_departures(date, int, int),
                       ghph.build_features(date, int), ghph.build_labels(date, int) from public;
grant execute on function ghph.check_month_start(date, int), ghph.window_metrics(date, int),
                          ghph.core_departures(date, int, int) to ghph_reader, ghph_writer;
grant execute on function ghph.flag_bot(), ghph.derive_first_response(),
                          ghph.build_features(date, int), ghph.build_labels(date, int) to ghph_writer;
grant select on ghph.mv_author_month, ghph.mv_repo_month, ghph.v_dashboard, ghph.v_features_labels
      to ghph_reader, ghph_writer;
revoke insert, update, delete on ghph.mv_author_month, ghph.mv_repo_month,
                                 ghph.v_dashboard, ghph.v_features_labels from ghph_writer;
