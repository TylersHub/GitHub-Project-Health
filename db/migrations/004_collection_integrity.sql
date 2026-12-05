-- 004_collection_integrity: parent relationships, collection coverage, loader grants.
-- Apply after 001-003. Existing orphan rows must be corrected, not silently deleted.

begin;

alter table ghph.issue_comments
    add constraint issue_comments_issue_fk
    foreign key (repo_id, issue_number)
    references ghph.issues (repo_id, number) on delete cascade;

-- A review must reference a PR, not merely an issue with the same number.
alter table ghph.issues
    add constraint issues_kind_key unique (repo_id, number, is_pr),
    add constraint issues_merge_requires_pr check (merged_at is null or is_pr),
    add constraint issues_closed_after_creation check (closed_at is null or closed_at >= created_at),
    add constraint issues_merged_after_creation check (merged_at is null or merged_at >= created_at),
    add constraint issues_comments_nonnegative check (comment_count >= 0),
    add column is_draft boolean;

comment on column ghph.issues.is_draft is
    'PR draft status at collection time, not historical ready-for-review status; NULL when unknown';

alter table ghph.pr_reviews
    add column is_pr boolean generated always as (true) stored,
    add constraint pr_reviews_pr_fk
    foreign key (repo_id, pr_number, is_pr)
    references ghph.issues (repo_id, number, is_pr) on delete cascade;

create index pr_reviews_pr_idx on ghph.pr_reviews (repo_id, pr_number);

alter table ghph.ingest_log
    add constraint ingest_log_repo_fk
    foreign key (repo_id) references ghph.repos (repo_id) on delete cascade,
    add column coverage_from timestamptz,
    add column coverage_until timestamptz,
    add column pagination_complete boolean not null default false,
    add constraint ingest_log_coverage_order check (
        coverage_from is null or coverage_until is null or coverage_from < coverage_until),
    add constraint ingest_log_complete_status check (
        not pagination_complete or status = 'ok'),
    add constraint ingest_log_nonnegative_counts check (
        (pages is null or pages >= 0) and (rows is null or rows >= 0));

comment on column ghph.ingest_log.coverage_from is
    'inclusive event-time lower bound fully collected for this endpoint; NULL when not established';
comment on column ghph.ingest_log.coverage_until is
    'exclusive event-time upper bound fully collected for this endpoint; NULL when not established';
comment on column ghph.ingest_log.pagination_complete is
    'loader attestation that all required pages, including nested review pages, were saved and loaded';

alter table ghph.ingest_queue
    add constraint ingest_queue_repo_fk
    foreign key (repo_id) references ghph.repos (repo_id) on delete set null;
create index ingest_queue_repo_idx on ghph.ingest_queue (repo_id);

alter table ghph.repo_labels
    add constraint repo_labels_window_check check (label_window_months between 1 and 60),
    add constraint repo_labels_counts_nonnegative check (
        human_commits >= 0 and issues_prs_opened >= 0 and comments >= 0
        and (distinct_reviewers is null or distinct_reviewers >= 0));

alter table ghph.predictions
    add constraint predictions_label_window_check check (label_window_months between 1 and 60);

grant usage, select on all sequences in schema ghph to ghph_writer;
alter default privileges in schema ghph grant usage, select on sequences to ghph_writer;

commit;
