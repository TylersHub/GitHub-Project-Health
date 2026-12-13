-- Twenty study months; unavailable post-cutoff commit history remains NULL.
select v.repo_id,v.full_name,v.full_name as repository,m.month,
       case when m.month<v.t0 then 'Before cutoff' else 'After cutoff' end as period,
       m.human_commits,m.issues_opened,m.prs_opened,m.issues_open_eom,m.prs_open_eom,
       case when v.sample_cohort='original' then 'Original sample' else 'Hand-picked' end as sample_group
from ghph.v_latest_model_run latest
join ghph.v_cleaned_training v on v.dataset_id=latest.dataset_id
cross join lateral ghph.study_monthly(v.repo_id,v.t0,v.label_window_months) m
