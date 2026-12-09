-- Tableau custom SQL: 12 feature months plus 8 outcome months per repository.
-- Blank commit months after the cutoff mean not collected, not zero.
select v.repo_id, v.full_name, m.month,
       case when m.month < v.t0 then 'Before cutoff' else 'After cutoff' end as period,
       m.human_commits, m.issues_opened, m.prs_opened, m.issues_open_eom, m.prs_open_eom,
       case when v.repo_id in (1202362,2747590,3626679,4067434,4087724,7106250,10247874,19144308,24589695,32483713,44421756,47918643,96454557,118709540,159194638,201946404,205875548,237342680,248248401,249261267,261086130,266846732,278003645,301903883,308327270,342388745,375359042,379487346,384568260,385275507,440814573,469296549,470222777,532524391,588477692,622587492,632244130,640608942,642176497,647131716,651961311,652406324,661919338,680997559,681075491,684881857,697100198,697569167,708655533,712526447)
            then 'Hand-picked' else 'Original sample' end as sample_group
from ghph.v_maintenance_training v
cross join lateral ghph.study_monthly(v.repo_id, v.t0, v.label_window_months) m
where v.t0 = date '2024-11-01' and v.label_window_months = 8
