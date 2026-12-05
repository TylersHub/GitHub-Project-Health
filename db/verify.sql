-- Read-only inspection after setup. Run as postgres in the Supabase SQL Editor.
select table_name, table_type
from information_schema.tables
where table_schema = 'ghph'
order by table_name;

select conrelid::regclass as child_table,
       conname as relationship,
       pg_get_constraintdef(oid) as definition
from pg_constraint
where connamespace = 'ghph'::regnamespace and contype = 'f'
order by conrelid::regclass::text, conname;

select to_regclass('ghph.issue_comments') is not null as comments_exist,
       to_regclass('ghph.pr_reviews') is not null as reviews_exist,
       exists (
           select 1 from pg_constraint
           where conrelid = 'ghph.pr_reviews'::regclass and conname = 'pr_reviews_pr_fk'
       ) as review_parent_enforced,
       has_sequence_privilege('ghph_loader', 'ghph.authors_author_id_seq', 'USAGE')
           as loader_can_generate_author_ids,
       has_table_privilege('ghph_tableau', 'ghph.repos', 'SELECT') as reader_can_read,
       not has_table_privilege('ghph_tableau', 'ghph.repos', 'INSERT') as reader_cannot_insert;
