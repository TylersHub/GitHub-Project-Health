-- Tableau custom SQL: development scores for the 200 original repositories.
-- Columns match predictions.csv, plus full_name and the actual 70 percent label.
select s.repo_id, r.t0, r.feature_window_months, r.label_window_months,
       r.target_definition, s.run_id, s.model_id, r.prediction_type, f.fold_id,
       s.score as score_class_1, m.decision_threshold,
       (s.score >= m.decision_threshold)::int as predicted_class,
       v.full_name,
       ((v.neglected_issues + v.neglected_prs) * 100
           >= (v.eligible_issues + v.eligible_prs) * 70)::int as actual_neglected
from ghph.model_dev_scores s
join ghph.model_dev_runs r on r.run_id = s.run_id
join ghph.model_dev_folds f on f.run_id = s.run_id and f.repo_id = s.repo_id
join ghph.model_dev_results m on m.run_id = s.run_id and m.model_id = s.model_id
join ghph.v_maintenance_training v
  on v.repo_id = s.repo_id and v.t0 = r.t0 and v.label_window_months = r.label_window_months
where s.run_id = '483a22c11137'
