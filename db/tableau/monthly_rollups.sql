-- Live counterpart of the old monthly materialized view. Unknown data stays NULL.
with months as (
    select v.repo_id,m.month,m.human_commits,m.issues_opened,m.prs_opened,
           m.issues_open_eom,m.prs_open_eom,
           m.month::timestamp at time zone 'UTC' as ms,
           (m.month+interval '1 month')::timestamp at time zone 'UTC' as me
    from ghph.v_latest_model_run latest
    join ghph.v_cleaned_training v on v.dataset_id=latest.dataset_id
    cross join lateral ghph.study_monthly(v.repo_id,v.t0,v.label_window_months) m
)
select m.repo_id,m.month,
       case when m.human_commits is not null then ca.commits_all end as commits_all,
       m.human_commits,
       case when m.human_commits is not null then people.active_authors end as active_authors,
       case when m.human_commits is not null then people.bus_factor_50 end as bus_factor_50,
       case when m.human_commits is not null then people.top_share end as top_share,
       m.issues_opened,case when m.issues_opened is not null then i.issues_closed end as issues_closed,
       m.issues_open_eom,m.prs_opened,
       case when m.prs_opened is not null then i.prs_merged end as prs_merged,
       case when m.prs_opened is not null then i.prs_closed_unmerged end as prs_closed_unmerged,
       m.prs_open_eom,
       case when m.issues_opened is not null
            and ghph.study_coverage(m.repo_id,array['comments','reviews'],m.ms,m.me)
            then response.median_first_response_hrs end as median_first_response_hrs,
       case when ghph.study_coverage(m.repo_id,array['comments'],m.ms,m.me) then cm.comments end as comments,
       case when ghph.study_coverage(m.repo_id,array['comments'],m.ms,m.me) then cm.commenters end as commenters,
       case when ghph.study_coverage(m.repo_id,array['reviews'],m.ms,m.me) then rv.reviews end as reviews,
       case when ghph.study_coverage(m.repo_id,array['reviews'],m.ms,m.me) then rv.reviewers end as reviewers,
       case when ghph.study_coverage(m.repo_id,array['releases'],m.ms,m.me) then rl.releases end as releases
from months m
cross join lateral (
    select count(*) as commits_all from ghph.commits c
    where c.repo_id=m.repo_id and c.authored_at>=m.ms and c.authored_at<m.me
) ca
cross join lateral (
    with counts as (
        select h.person_id,count(*) as n from ghph.commits c
        join ghph.human_identities h on h.author_id=c.author_id
        where c.repo_id=m.repo_id and not c.is_merge and c.authored_at>=m.ms and c.authored_at<m.me
        group by h.person_id
    ), ranked as (
        select n,sum(n) over () as total,
               sum(n) over (order by n desc,person_id rows unbounded preceding) as cum,
               row_number() over (order by n desc,person_id) as rk from counts
    )
    select count(*) as active_authors,min(rk) filter (where cum>=0.5*total) as bus_factor_50,
           max(n)::double precision/nullif(max(total),0) as top_share from ranked
) people
cross join lateral (
    select count(*) filter (where not is_pr and closed_at>=m.ms and closed_at<m.me) as issues_closed,
           count(*) filter (where is_pr and merged_at>=m.ms and merged_at<m.me) as prs_merged,
           count(*) filter (where is_pr and merged_at is null and closed_at>=m.ms and closed_at<m.me)
               as prs_closed_unmerged
    from ghph.issues i join ghph.human_identities opener on opener.author_id=i.author_id
    where i.repo_id=m.repo_id and i.created_at<m.me
      and ((i.closed_at>=m.ms and i.closed_at<m.me)
           or (i.is_pr and i.merged_at>=m.ms and i.merged_at<m.me))
) i
cross join lateral (
    select percentile_cont(0.5) within group (order by extract(epoch from e.first_at-i.created_at)/3600)
        as median_first_response_hrs
    from ghph.issues i join ghph.human_identities opener on opener.author_id=i.author_id
    cross join lateral (
        select min(event.at) as first_at
        from (
            select c.created_at as at,c.author_id from ghph.issue_comments c
            where c.repo_id=i.repo_id and c.issue_number=i.number
              and c.created_at>=i.created_at and c.created_at<m.me
            union all
            select r.submitted_at,r.reviewer_id from ghph.pr_reviews r
            where i.is_pr and r.repo_id=i.repo_id and r.pr_number=i.number and r.state<>'PENDING'
              and r.submitted_at>=i.created_at and r.submitted_at<m.me
        ) event join ghph.human_identities h on h.author_id=event.author_id
        where h.person_id<>opener.person_id
    ) e
    where i.repo_id=m.repo_id and i.created_at>=m.ms and i.created_at<m.me
) response
cross join lateral (
    select count(*) as comments,count(distinct h.person_id) as commenters
    from ghph.issue_comments c join ghph.human_identities h on h.author_id=c.author_id
    where c.repo_id=m.repo_id and c.created_at>=m.ms and c.created_at<m.me
) cm
cross join lateral (
    select count(*) as reviews,count(distinct h.person_id) as reviewers
    from ghph.pr_reviews r join ghph.human_identities h on h.author_id=r.reviewer_id
    where r.repo_id=m.repo_id and r.state<>'PENDING' and r.submitted_at>=m.ms and r.submitted_at<m.me
) rv
cross join lateral (
    select count(*) as releases from ghph.releases r
    where r.repo_id=m.repo_id and r.published_at>=m.ms and r.published_at<m.me
) rl
