// Provide a temporary local PostgreSQL connection for the existing Python loader.
import { readFile, readdir } from 'node:fs/promises';
import { PGlite } from '@electric-sql/pglite';
import { PGLiteSocketServer } from '@electric-sql/pglite-socket';

const db = await PGlite.create();
const server = new PGLiteSocketServer({ db, host: '127.0.0.1', port: 0 });
try {
    await db.exec('create role anon; create role authenticated;');
    const migrations = new URL('./migrations/', import.meta.url);
    for (const file of (await readdir(migrations)).filter(name => name.endsWith('.sql')).sort()) {
        await db.exec(await readFile(new URL(file, migrations), 'utf8'));
    }
    await server.start();
    console.log(server.getServerConn());
    // End the listener when the Python process closes its end of stdin.
    for await (const _ of process.stdin) { /* keep stdin open until EOF */ }
} finally {
    try {
        await server.stop();
    } finally {
        await db.close();
    }
}
