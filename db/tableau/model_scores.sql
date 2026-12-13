-- Original-repository out-of-fold scores and their snapshot's actual label.
select s.repo_id,r.t0,r.feature_window_months,r.label_window_months,
       r.target_definition,s.run_id,s.model_id,r.prediction_type,f.fold_id,
       s.score as score_class_1,m.decision_threshold,
       (s.score>=m.decision_threshold)::int as predicted_class,
       v.full_name,v.maintenance_neglected as actual_neglected
from ghph.v_latest_model_run latest
join ghph.model_dev_runs r on r.run_id=latest.run_id
join ghph.model_dev_scores s on s.run_id=r.run_id
join ghph.model_dev_folds f on f.run_id=s.run_id and f.repo_id=s.repo_id
join ghph.model_dev_results m on m.run_id=s.run_id and m.model_id=s.model_id
join ghph.v_cleaned_training v on v.dataset_id=r.dataset_id and v.repo_id=s.repo_id
