-- One immutable dataset, matched to the latest complete model run.
select v.*,
       case when v.sample_cohort='original' then 'Original sample' else 'Hand-picked' end as sample_group,
       case when v.bf80=1 then '1 Single contributor'
            when v.bf80<=3 then '2 Low (2 to 3)'
            when v.bf80<=5 then '3 Moderate (4 to 5)'
            when v.bf80 is null then 'Unknown'
            else '4 High (6+)' end as bus_factor_group,
       a.score as model_a_score,b.score as model_b_score
from ghph.v_latest_model_run latest
join ghph.v_cleaned_training v on v.dataset_id=latest.dataset_id
left join ghph.model_dev_scores a
    on a.run_id=latest.run_id and a.repo_id=v.repo_id and a.model_id='model_a'
left join ghph.model_dev_scores b
    on b.run_id=latest.run_id and b.repo_id=v.repo_id and b.model_id='model_b'
