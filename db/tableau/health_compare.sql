-- New-repository scores are exploratory; study scores are out-of-fold.
select 'Study repositories' as "group",v.full_name as repository,
       case when v.maintenance_neglected=1 then 'Neglected' else 'Not neglected' end as neglect,
       a.score as model_a_score,b.score as model_b_score,
       v.bf80,v.days_since_last_commit,v.issue_no_response_30d_fraction,
       latest.run_id as model_run_id,'development_oof' as prediction_type
from ghph.v_latest_model_run latest
join ghph.v_cleaned_training v on v.dataset_id=latest.dataset_id
left join ghph.model_dev_scores a on a.run_id=latest.run_id and a.repo_id=v.repo_id and a.model_id='model_a'
left join ghph.model_dev_scores b on b.run_id=latest.run_id and b.repo_id=v.repo_id and b.model_id='model_b'
union all
select 'New repository',h.full_name,
       case h.report->'health'->>'status' when 'neglect_observed' then 'Neglected'
            when 'below_neglect_threshold' then 'Not neglected' else 'Insufficient evidence' end,
       (h.report->'model'->'scores'->'model_a'->>'score')::double precision,
       (h.report->'model'->'scores'->'model_b'->>'score')::double precision,
       (h.report->'metrics'->>'bf80')::double precision,
       (h.report->'metrics'->>'days_since_last_commit')::double precision,
       (h.report->'metrics'->>'issue_no_response_30d_fraction')::double precision,
       h.model_run_id,'exploratory'
from ghph.v_latest_health h
