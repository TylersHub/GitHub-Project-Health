-- Latest complete run; field names preserve existing Tableau calculations.
select m.model_id,m.accuracy,m.precision_pos as precision,m.recall_pos as recall,
       m.average_precision,m.roc_auc,m.true_negative,m.false_positive,
       m.false_negative,m.true_positive,min(s.score) as score_min,max(s.score) as score_max
from ghph.v_latest_model_run latest
join ghph.model_dev_results m on m.run_id=latest.run_id
join ghph.model_dev_scores s on s.run_id=m.run_id and s.model_id=m.model_id
group by m.run_id,m.model_id,m.accuracy,m.precision_pos,m.recall_pos,
         m.average_precision,m.roc_auc,m.true_negative,m.false_positive,
         m.false_negative,m.true_positive
