import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import test from 'node:test';
import { PGlite } from '@electric-sql/pglite';

test('maintenance measurements are human-only, leakage-safe and coverage-gated', async (t) => {
    const db = new PGlite();
    t.after(() => db.close());
    await db.exec('create role anon; create role authenticated;');
    const directory = new URL('../migrations/', import.meta.url);
    for (const name of (await readdir(directory)).filter(n => n.endsWith('.sql')).sort()) {
        await db.exec(await readFile(new URL(name, directory), 'utf8'));
    }
    await db.exec(`
        insert into ghph.repos
            (repo_id,full_name,owner_login,created_at,history_from,snapshot_at)
        values (10,'test/complete','test','2020-01-01Z','2023-11-01','2026-01-01Z'),
               (11,'test/small','test','2020-01-01Z','2023-11-01','2026-01-01Z');
        insert into ghph.authors(author_id,author_key,github_user_id,login,is_human,is_bot)
        overriding system value values
            (1,'gh:1',1,'opener',true,false),
            (2,'gh:2',2,'reviewer',true,false),
            (3,'gh:3',3,'reviewer-alias',true,false),
            (4,'gh:4',4,'automation[bot]',true,true),
            (5,'email:unknown',null,null,false,false),
            (6,'gh:6',6,'another-reviewer',true,false);
        update ghph.authors set canonical_author_id=2 where author_id=3;
        insert into ghph.commits(repo_id,sha,author_id,authored_at,committed_at,parent_count)
        select 10,lpad(n::text,40,'0'),1,'2024-01-01Z','2024-01-01Z',1
        from generate_series(1,8) n;
        insert into ghph.commits(repo_id,sha,author_id,authored_at,committed_at,parent_count)
        values (10,lpad('9',40,'0'),2,'2024-07-01Z','2024-07-01Z',1),
               (10,lpad('10',40,'0'),3,'2024-10-01Z','2024-10-01Z',1),
               (10,lpad('11',40,'0'),1,'2024-10-01Z','2024-10-01Z',2),
               (10,lpad('12',40,'0'),4,'2024-10-01Z','2024-10-01Z',1),
               (10,lpad('13',40,'0'),5,'2024-10-01Z','2024-10-01Z',1);
        insert into ghph.issues(repo_id,number,is_pr,author_id,state,created_at,closed_at)
        values (10,1,true,1,'open','2024-01-01Z',null),
               (10,2,false,1,'open','2024-10-15Z',null),
               (10,3,false,1,'closed','2024-01-01Z','2024-11-10Z'),
               (10,4,false,1,'closed','2024-01-01Z','2024-01-11Z'),
               (10,5,false,4,'open','2024-01-01Z',null);
        insert into ghph.pr_reviews(repo_id,review_id,pr_number,reviewer_id,state,submitted_at)
        values (10,1,1,2,'COMMENTED','2024-01-02Z'),
               (10,2,1,3,'APPROVED','2024-01-03Z'),
               (10,3,1,6,'COMMENTED','2024-01-04Z'),
               (10,4,1,1,'COMMENTED','2024-01-05Z'),
               (10,5,1,4,'COMMENTED','2024-01-06Z'),
               (10,6,1,5,'COMMENTED','2024-01-07Z'),
               (10,7,1,6,'PENDING','2024-01-08Z');
        insert into ghph.issue_comments(repo_id,comment_id,issue_number,author_id,created_at)
        values (10,1,3,2,'2024-11-02Z');
        insert into ghph.issues(repo_id,number,is_pr,author_id,state,created_at)
        select 10,n,n=105,1,'open','2024-11-02Z'
        from generate_series(101,105) n;
        insert into ghph.issue_comments(repo_id,comment_id,issue_number,author_id,created_at)
        values (10,2,101,2,'2024-12-02Z'),
               (10,3,102,1,'2024-11-03Z'),
               (10,4,103,4,'2024-11-03Z'),
               (10,5,104,5,'2024-11-03Z');
        insert into ghph.issues(repo_id,number,is_pr,author_id,state,created_at)
        values (10,106,false,4,'open','2024-11-02Z'),
               (10,107,false,5,'open','2024-11-02Z'),
               (10,108,false,1,'open','2025-04-01Z');
        insert into ghph.issues(repo_id,number,is_pr,author_id,state,created_at)
        select 11,n,false,1,'open','2024-11-02Z' from generate_series(1,4) n;
        insert into ghph.ingest_log
            (repo_id,endpoint,status,coverage_from,coverage_until,pagination_complete)
        select r,e,'ok','2023-11-01Z',
               case when e='commits_features' then '2024-11-01Z'::timestamptz
                    else '2025-07-01Z'::timestamptz end,true
        from unnest(array[10,11]) r
        cross join unnest(array['commits_features','issues','comments','reviews']) e;
        select ghph.build_study_features('2024-11-01');
        select ghph.build_maintenance_outcomes('2024-11-01',8);
    `);

    await t.test('canonical people, merge/bot exclusions, BF80 and exact retention', async () => {
        const { rows } = await db.query('select metrics from ghph.study_features where repo_id=10');
        const m = rows[0].metrics;
        assert.equal(m.human_commits, 10);
        assert.equal(m.human_contributors, 2);
        assert.equal(m.bf80, 1);
        assert.ok(Math.abs(m.top_contributor_share - 0.8) < 0.00001);
        assert.equal(m.earlier_contributors_90d, 1);
        assert.equal(m.active_contributors_90d, 1);
        assert.equal(m.retained_contributors_90d, 1);
        assert.equal(m.contributor_retention_90d, 1);
        assert.equal(m.days_since_last_commit, 31);
    });

    await t.test('feature rates ignore later closes/responses and exclude immature requests', async () => {
        const { rows } = await db.query('select metrics from ghph.study_features where repo_id=10');
        const m = rows[0].metrics;
        assert.equal(m.issues_opened, 3);
        assert.equal(m.issues_closed, 1);
        assert.equal(m.issue_closure_median_days, 10);
        assert.ok(Math.abs(m.issue_closure_fraction - 1 / 3) < 0.00001);
        assert.equal(m.issue_response_sample, 2);
        assert.equal(m.issues_unanswered_30d, 2);
        assert.equal(m.issue_no_response_30d_fraction, 1);
        assert.equal(m.open_issues, 2);
        assert.equal(m.pr_response_sample, 1);
        assert.equal(m.pr_no_response_30d_fraction, 0);
    });

    await t.test('reviewer-PR pairs deduplicate aliases/repeated reviews and exclude self-reviews', async () => {
        const { rows } = await db.query('select metrics from ghph.study_features where repo_id=10');
        const m = rows[0].metrics;
        assert.equal(m.active_reviewers, 2);
        assert.equal(m.reviewer_pr_pairs, 2);
        assert.equal(m.top_reviewer_share, 0.5);
        assert.equal(m.reviewer_concentration_80, 2);
    });

    await t.test('outcome requires another human, includes day 30 and excludes later arrivals', async () => {
        const { rows } = await db.query('select * from ghph.maintenance_outcomes where repo_id=10');
        const l = rows[0];
        assert.equal(l.eligible_issues, 4);
        assert.equal(l.eligible_prs, 1);
        assert.equal(l.neglected_issues, 3);
        assert.equal(l.neglected_prs, 1);
        assert.equal(l.maintenance_neglected, true);
        const training = await db.query('select * from ghph.v_maintenance_training');
        assert.equal(training.rows.length, 1);
        assert.equal(training.rows[0].neglected_at_60_percent, true);
        assert.equal(training.rows[0].neglected_at_90_percent, false);
        assert.equal(training.rows[0].target_definition, 'maintenance-neglect-v1');
        assert.equal('stars' in training.rows[0], false);
    });

    await t.test('empty denominators stay NULL and below-five outcomes are not healthy', async () => {
        const f = await db.query('select metrics from ghph.study_features where repo_id=11');
        assert.equal(f.rows[0].metrics.human_commits, 0);
        assert.equal(f.rows[0].metrics.bf80, null);
        assert.equal(f.rows[0].metrics.issue_closure_fraction, null);
        assert.equal(f.rows[0].metrics.contributor_retention_90d, null);
        const l = await db.query('select * from ghph.maintenance_outcomes where repo_id=11');
        assert.equal(l.rows[0].eligible_issues, 4);
        assert.equal(l.rows[0].maintenance_neglected, null);
    });

    await t.test('explicit canonical verification resolves unknown email identities', async () => {
        await db.exec(`
            insert into ghph.authors(author_id,author_key,is_human,canonical_author_id)
            overriding system value values (7,'email:verified-duplicate',false,2);
            insert into ghph.commits(repo_id,sha,author_id,authored_at,committed_at,parent_count)
            values (10,lpad('14',40,'0'),7,'2024-07-02Z','2024-07-02Z',1);
            select ghph.build_study_features('2024-11-01',array[10::bigint]);
        `);
        const { rows } = await db.query('select metrics from ghph.study_features where repo_id=10');
        assert.equal(rows[0].metrics.human_commits, 11);
        assert.equal(rows[0].metrics.human_contributors, 2);
    });

    await t.test('closing exactly at the 90-day deadline is handled', async () => {
        await db.exec(`
            update ghph.issues set closed_at=created_at+interval '90 days',state='closed'
            where repo_id=10 and number=102;
            select ghph.build_maintenance_outcomes('2024-11-01',8,array[10::bigint]);
        `);
        const { rows } = await db.query('select neglected_issues,maintenance_neglected from ghph.maintenance_outcomes where repo_id=10');
        assert.equal(rows[0].neglected_issues, 2);
        assert.equal(rows[0].maintenance_neglected, false);
    });

    await t.test('missing coverage invalidates previous results instead of retaining a label', async () => {
        await db.exec(`
            update ghph.ingest_log set status='partial',pagination_complete=false
            where repo_id=10 and endpoint='reviews';
            select ghph.build_study_features('2024-11-01',array[10::bigint]);
            select ghph.build_maintenance_outcomes('2024-11-01',8,array[10::bigint]);
        `);
        const f = await db.query('select coverage_complete,metrics from ghph.study_features where repo_id=10');
        assert.equal(f.rows[0].coverage_complete, false);
        assert.equal(f.rows[0].metrics, null);
        const l = await db.query('select coverage_complete,maintenance_neglected from ghph.maintenance_outcomes where repo_id=10');
        assert.equal(l.rows[0].coverage_complete, false);
        assert.equal(l.rows[0].maintenance_neglected, null);
        assert.equal((await db.query('select * from ghph.v_maintenance_training')).rows.length, 0);
    });

    await t.test('monthly charts do not invent zero commits beyond collected history', async () => {
        const { rows } = await db.query(`
            select to_char(month,'YYYY-MM-DD') as month,human_commits
            from ghph.study_monthly(10,'2024-11-01',8)
        `);
        assert.equal(rows.length, 20);
        assert.equal(rows.find(r => r.month === '2024-01-01').human_commits, 8);
        assert.equal(rows.find(r => r.month === '2025-01-01').human_commits, null);
    });

    await t.test('unsupported horizons fail and legacy labels remain separate', async () => {
        await assert.rejects(db.exec("select ghph.build_maintenance_outcomes('2024-11-01',7)"));
        assert.equal((await db.query('select count(*)::int as n from ghph.repo_labels')).rows[0].n, 0);
    });
});
