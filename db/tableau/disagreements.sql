-- Exact field names used by the existing disagreement sheet.
select v.full_name as "Repository",a.score as "Model A Score",b.score as "Model B Score",
       v.maintenance_neglected as "Actual Label",
       case when (a.score>=ma.decision_threshold)::int=v.maintenance_neglected
            then 'Model A' else 'Model B' end as "Correct Model"
from ghph.v_latest_model_run latest
join ghph.v_cleaned_training v on v.dataset_id=latest.dataset_id
join ghph.model_dev_scores a on a.run_id=latest.run_id and a.repo_id=v.repo_id and a.model_id='model_a'
join ghph.model_dev_scores b on b.run_id=latest.run_id and b.repo_id=v.repo_id and b.model_id='model_b'
join ghph.model_dev_results ma on ma.run_id=a.run_id and ma.model_id=a.model_id
join ghph.model_dev_results mb on mb.run_id=b.run_id and mb.model_id=b.model_id
where (a.score>=ma.decision_threshold)<>(b.score>=mb.decision_threshold)
