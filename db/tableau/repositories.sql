-- Tableau custom SQL: one row per repository, live from Supabase.
-- Column names and 0/1 values match analyst_cleaned_250/ghph_cleaned.csv and
-- ghph_outcome_audit.csv, so "Replace Data Source" keeps every existing field.
-- maintenance_neglected is the team's 70 percent label (as in the CSV files);
-- stored_maintenance_neglected_80 is the stored 80 percent label.
select v.repo_id, v.full_name, v.t0, v.feature_window_months, v.label_window_months,
       v.active_contributors_90d, v.active_reviewers, v.aged_open_issue_fraction,
       v.aged_open_issues, v.aged_open_pr_fraction, v.aged_open_prs, v.bf80,
       v.contributor_retention_90d, v.days_since_last_commit,
       v.earlier_contributors_90d, v.human_commits, v.human_contributors,
       v.issue_backlog_growth, v.issue_closure_fraction, v.issue_closure_median_days,
       v.issue_no_response_30d_fraction, v.issue_response_sample, v.issues_closed,
       v.issues_opened, v.issues_unanswered_30d, v.issues_unresolved,
       v.open_issue_age_median_days, v.open_issues, v.open_prs, v.pr_backlog_growth,
       v.pr_merge_fraction, v.pr_merge_median_days, v.pr_no_response_30d_fraction,
       v.pr_no_review_30d_fraction, v.pr_response_sample, v.prs_merged, v.prs_opened,
       v.prs_unanswered_30d, v.prs_unresolved, v.prs_unreviewed_30d, v.repo_age_days,
       v.retained_contributors_90d, v.reviewer_concentration_80, v.reviewer_pr_pairs,
       v.top_contributor_share, v.top_reviewer_share,
       v.eligible_issues, v.neglected_issues, v.eligible_prs, v.neglected_prs,
       v.eligible_issues + v.eligible_prs as total_eligible_requests,
       v.neglected_issues + v.neglected_prs as total_neglected_requests,
       v.neglected_rate,
       ((v.neglected_issues + v.neglected_prs) * 100
           >= (v.eligible_issues + v.eligible_prs) * 70)::int as maintenance_neglected,
       v.maintenance_neglected::int as stored_maintenance_neglected_80,
       ((v.neglected_issues + v.neglected_prs) * 100
           >= (v.eligible_issues + v.eligible_prs) * 70)::int as neglected_at_70_percent,
       (v.eligible_issues + v.eligible_prs < 10)::int as low_evidence_fewer_than_10,
       num_nulls(v.active_contributors_90d, v.active_reviewers, v.aged_open_issue_fraction, v.aged_open_issues, v.aged_open_pr_fraction, v.aged_open_prs, v.bf80, v.contributor_retention_90d, v.days_since_last_commit, v.earlier_contributors_90d, v.human_commits, v.human_contributors, v.issue_backlog_growth, v.issue_closure_fraction, v.issue_closure_median_days, v.issue_no_response_30d_fraction, v.issue_response_sample, v.issues_closed, v.issues_opened, v.issues_unanswered_30d, v.issues_unresolved, v.open_issue_age_median_days, v.open_issues, v.open_prs, v.pr_backlog_growth, v.pr_merge_fraction, v.pr_merge_median_days, v.pr_no_response_30d_fraction, v.pr_no_review_30d_fraction, v.pr_response_sample, v.prs_merged, v.prs_opened, v.prs_unanswered_30d, v.prs_unresolved, v.prs_unreviewed_30d, v.repo_age_days, v.retained_contributors_90d, v.reviewer_concentration_80, v.reviewer_pr_pairs, v.top_contributor_share, v.top_reviewer_share) as missing_feature_count,
       v.historical_status_method,
       c.sample_cohort,
       case when c.sample_cohort = 'original' then 'Original sample' else 'Hand-picked' end as sample_group,
       case when v.bf80 = 1 then '1 Single contributor'
            when v.bf80 <= 3 then '2 Low (2 to 3)'
            when v.bf80 <= 5 then '3 Moderate (4 to 5)'
            else '4 High (6+)' end as bus_factor_group,
       a.score as model_a_score,
       b.score as model_b_score
from ghph.v_maintenance_training v
cross join lateral (
    select case when v.repo_id in (
        1202362, 2747590, 3626679, 4067434, 4087724, 7106250, 10247874, 19144308,
        24589695, 32483713, 44421756, 47918643, 96454557, 118709540, 159194638,
        201946404, 205875548, 237342680, 248248401, 249261267, 261086130, 266846732,
        278003645, 301903883, 308327270, 342388745, 375359042, 379487346, 384568260,
        385275507, 440814573, 469296549, 470222777, 532524391, 588477692, 622587492,
        632244130, 640608942, 642176497, 647131716, 651961311, 652406324, 661919338,
        680997559, 681075491, 684881857, 697100198, 697569167, 708655533, 712526447)
           then 'outcome_selected_enrichment' else 'original' end as sample_cohort) c
left join ghph.model_dev_scores a
       on a.repo_id = v.repo_id and a.model_id = 'model_a' and a.run_id = '483a22c11137'
left join ghph.model_dev_scores b
       on b.repo_id = v.repo_id and b.model_id = 'model_b' and b.run_id = '483a22c11137'
where v.t0 = date '2024-11-01' and v.label_window_months = 8
