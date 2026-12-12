#!/bin/sh
# Runs once, when the warehouse container starts with an empty data volume.
# Creates the two Supabase roles the migrations expect, then applies every
# migration in db/migrations in order. Any error stops the setup.
set -eu

MIGRATIONS_DIR="${MIGRATIONS_DIR:-/migrations}"

psql_run() {
    psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" "$@"
}

psql_run -c "create role anon nologin; create role authenticated nologin;"

for migration in "$MIGRATIONS_DIR"/*.sql; do
    echo "Applying $(basename "$migration")"
    psql_run -f "$migration"
done

echo "Warehouse schema ready."
