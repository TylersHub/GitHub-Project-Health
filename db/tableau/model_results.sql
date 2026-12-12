-- Tableau custom SQL: one row per model. Columns match results.csv.
select m.model_id, m.accuracy, m.precision_pos as precision, m.recall_pos as recall,
       m.average_precision, m.roc_auc, m.true_negative, m.false_positive,
       m.false_negative, m.true_positive,
       min(s.score) as score_min, max(s.score) as score_max
from ghph.model_dev_results m
join ghph.model_dev_scores s on s.run_id = m.run_id and s.model_id = m.model_id
where m.run_id = '483a22c11137'
group by m.model_id, m.accuracy, m.precision_pos, m.recall_pos, m.average_precision,
         m.roc_auc, m.true_negative, m.false_positive, m.false_negative, m.true_positive
