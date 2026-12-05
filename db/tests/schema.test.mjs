import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import test from 'node:test';
import { PGlite } from '@electric-sql/pglite';

test('fresh database setup and collection relationships', async (t) => {
    const db = new PGlite();
    t.after(() => db.close());

    // Supabase supplies these roles; the standalone test database does not.
    await db.exec('create role anon; create role authenticated;');
    const migrations = new URL('../migrations/', import.meta.url);
    for (const file of (await readdir(migrations)).filter((name) => name.endsWith('.sql')).sort()) {
        await db.exec(await readFile(new URL(file, migrations), 'utf8'));
    }

    await db.exec(`
        insert into ghph.repos
            (repo_id, full_name, owner_login, created_at, history_from, snapshot_at)
        values
            (1, 'sample/one', 'sample', '2020-01-01Z', '2023-11-01', '2025-11-01Z'),
            (2, 'sample/two', 'sample', '2020-01-01Z', '2023-11-01', '2025-11-01Z');
        insert into ghph.authors (author_key, login) values ('gh:1', 'human');
        insert into ghph.issues (repo_id, number, is_pr, state, created_at)
        values (1, 1, false, 'open', '2024-01-01Z'),
               (1, 2, true, 'open', '2024-01-01Z'),
               (2, 1, true, 'open', '2024-01-01Z');
    `);

    await t.test('rejects orphan comments and reviews attached to ordinary issues', async () => {
        await assert.rejects(db.exec(`
            insert into ghph.issue_comments
                (repo_id, comment_id, issue_number, created_at)
            values (1, 1, 999, '2024-01-02Z');
        `), { code: '23503' });
        await assert.rejects(db.exec(`
            insert into ghph.pr_reviews (repo_id, review_id, pr_number, state)
            values (1, 1, 1, 'APPROVED');
        `), { code: '23503' });
        await assert.rejects(db.exec(`
            insert into ghph.issue_comments
                (repo_id, comment_id, issue_number, created_at)
            values (2, 2, 2, '2024-01-02Z');
        `), { code: '23503' });
        await db.exec(`
            insert into ghph.issue_comments
                (repo_id, comment_id, issue_number, created_at)
            values (1, 1, 2, '2024-01-02Z');
            insert into ghph.pr_reviews (repo_id, review_id, pr_number, state)
            values (1, 1, 2, 'APPROVED');
        `);
    });

    await t.test('rejects impossible item timestamps and issue merges', async () => {
        await assert.rejects(db.exec(`
            update ghph.issues set merged_at = '2024-01-02Z'
            where repo_id = 1 and number = 1;
        `), { code: '23514' });
        await assert.rejects(db.exec(`
            update ghph.issues set closed_at = '2023-01-01Z'
            where repo_id = 1 and number = 1;
        `), { code: '23514' });
    });

    await t.test('PR parent cannot become an issue and deleting it removes its children', async () => {
        await assert.rejects(db.exec(`
            update ghph.issues set is_pr = false where repo_id = 1 and number = 2;
        `), { code: '23503' });
        await db.exec('delete from ghph.issues where repo_id = 1 and number = 2;');
        for (const table of ['issue_comments', 'pr_reviews']) {
            const result = await db.query(`select count(*)::int as n from ghph.${table} where repo_id = 1`);
            assert.equal(result.rows[0].n, 0);
        }
    });

    await t.test('requires valid repository links and honest completion status', async () => {
        await assert.rejects(db.exec(`
            insert into ghph.ingest_log (repo_id, endpoint, status)
            values (999, 'commits', 'ok');
        `), { code: '23503' });
        await assert.rejects(db.exec(`
            insert into ghph.ingest_log (repo_id, endpoint, status, pagination_complete)
            values (1, 'reviews', 'partial', true);
        `), { code: '23514' });
        await assert.rejects(db.exec(`
            insert into ghph.ingest_log
                (repo_id, endpoint, status, coverage_from, coverage_until)
            values (1, 'reviews', 'ok', '2025-01-01Z', '2024-01-01Z');
        `), { code: '23514' });
        await db.exec(`
            insert into ghph.ingest_queue (full_name) values ('not-yet/collected');
            insert into ghph.ingest_log
                (repo_id, endpoint, status, coverage_from, coverage_until, pagination_complete)
            values (1, 'reviews', 'ok', '2023-11-01Z', '2025-11-01Z', true);
        `);
    });

    await t.test('loader can insert identities but reader cannot write', async () => {
        await db.exec(`
            set role ghph_loader;
            insert into ghph.authors (author_key, login) values ('gh:2', 'second-human');
            reset role;
        `);
        try {
            await db.exec('set role ghph_tableau;');
            await assert.rejects(db.exec(`
                insert into ghph.authors (author_key) values ('gh:3');
            `), { code: '42501' });
            await db.exec('select * from ghph.repos;');
        } finally {
            await db.exec('reset role;');
        }
    });

    await t.test('repository deletion cascades data but preserves queue history', async () => {
        await db.exec(`
            insert into ghph.issue_comments
                (repo_id, comment_id, issue_number, created_at)
            values (2, 20, 1, '2024-01-02Z');
            insert into ghph.pr_reviews (repo_id, review_id, pr_number, state)
            values (2, 20, 1, 'COMMENTED');
            insert into ghph.ingest_log (repo_id, endpoint, status) values (2, 'issues', 'ok');
            insert into ghph.ingest_queue (full_name, repo_id) values ('sample/two', 2);
            delete from ghph.repos where repo_id = 2;
        `);
        for (const table of ['issues', 'issue_comments', 'pr_reviews', 'ingest_log']) {
            const result = await db.query(`select count(*)::int as n from ghph.${table} where repo_id = 2`);
            assert.equal(result.rows[0].n, 0);
        }
        const queue = await db.query("select repo_id from ghph.ingest_queue where full_name = 'sample/two'");
        assert.equal(queue.rows[0].repo_id, null);
    });

    await t.test('verification queries and existing feature builders remain usable', async () => {
        await db.exec(await readFile(new URL('../verify.sql', import.meta.url), 'utf8'));
        await db.exec(`
            select ghph.refresh_rollups();
            select ghph.build_features('2024-11-01', 12);
            select ghph.build_labels('2024-11-01', 12);
        `);
        const features = await db.query('select count(*)::int as n from ghph.repo_features');
        assert.equal(features.rows[0].n, 1);
        const labels = await db.query('select count(*)::int as n from ghph.repo_labels');
        assert.equal(labels.rows[0].n, 1);
    });
});
