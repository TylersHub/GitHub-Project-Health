-- Preserve the monthly workbook's field names; explicitly verified humans only.
with study as (
    select v.repo_id,v.full_name,v.t0 from ghph.v_latest_model_run latest
    join ghph.v_cleaned_training v on v.dataset_id=latest.dataset_id
), activity as (
    select c.repo_id,date_trunc('month',c.authored_at at time zone 'UTC')::date as month,
           count(*) as total_commits,
           count(*) filter (where h.person_id is not null and not c.is_merge) as human_commits,
           count(distinct h.person_id) filter (where not c.is_merge) as active_contributors
    from study s join ghph.commits c on c.repo_id=s.repo_id
    left join ghph.human_identities h on h.author_id=c.author_id
    where c.authored_at>=((s.t0-interval '12 months')::timestamp at time zone 'UTC')
      and c.authored_at<(s.t0::timestamp at time zone 'UTC')
    group by c.repo_id,2
)
select s.repo_id,s.full_name as repository,m.month::date as month,
       coalesce(a.total_commits,0) as total_commits,coalesce(a.human_commits,0) as human_commits,
       coalesce(a.active_contributors,0) as active_contributors
from study s
cross join lateral generate_series(
    (s.t0-interval '12 months')::timestamp,(s.t0-interval '1 month')::timestamp,
    interval '1 month') m(month)
left join activity a on a.repo_id=s.repo_id and a.month=m.month::date
