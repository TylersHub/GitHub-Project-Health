"""Collect missing study data, load Supabase, and build versioned SQL measurements."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import sys
import time
import uuid

import psycopg
from psycopg import sql

from github_collection import (
    CachedGitHub, collect_repository, collection_specification,
    load_selection, read_json, write_json,
)
from github_screening import UTC, github_token
from supabase_loader import connect, database_size, load_repository, ROOT


def migrate():
    with connect(admin=True) as connection:
        exists = connection.execute(
            "select to_regclass('ghph.study_features') is not null",
        ).fetchone()[0]
        columns = connection.execute("""
            select count(*) from information_schema.columns
            where table_schema='ghph' and table_name='ingest_log'
              and column_name in ('coverage_from','coverage_until','pagination_complete')
        """).fetchone()[0]
        if columns != 3:
            raise RuntimeError("Migrations 001-004 must be applied before migration 005")
        if not exists:
            connection.commit()
            connection.execute((ROOT / "db" / "migrations" / "005_maintenance_study.sql").read_text())
            print("Applied migration 005.", flush=True)
        canonical_fix = connection.execute("""
            select exists(
                select 1 from information_schema.columns
                where table_schema='ghph' and table_name='human_identities'
                  and column_name='canonical_confirmed')
        """).fetchone()[0]
        if not canonical_fix:
            connection.commit()
            connection.execute(
                (ROOT / "db" / "migrations" / "006_verified_canonical_humans.sql").read_text(),
            )
            print("Applied migration 006.", flush=True)


def build_and_export(connection, report, repo_ids, destination):
    if not repo_ids:
        return {}
    cutoff = report["cutoff"][:10]
    months = report["label_window_months"]
    connection.execute("select ghph.build_study_features(%s,%s)", (cutoff, repo_ids))
    connection.execute(
        "select ghph.build_maintenance_outcomes(%s,%s,%s)", (cutoff, months, repo_ids),
    )
    connection.commit()
    parameters = (repo_ids, cutoff, months)
    filters = "repo_id=any(%s) and t0=%s and label_window_months=%s"
    feature_columns = [
        row[0] for row in connection.execute("""
            select distinct jsonb_object_keys(metrics) as name
            from ghph.study_features
            where repo_id=any(%s) and t0=%s and coverage_complete order by name
        """, (repo_ids, cutoff)).fetchall()
    ]
    with connection.cursor() as cursor:
        queries = [
            ("training.csv", "select * from ghph.v_maintenance_training where " + filters),
            ("monthly.csv", """
                select r.repo_id,r.full_name,m.*
                from ghph.repos r
                cross join lateral ghph.study_monthly(r.repo_id,%s,%s) m
                where r.repo_id=any(%s)
            """),
            ("features.csv", sql.SQL("select {} from ghph.v_maintenance_training where " + filters).format(
                sql.SQL(",").join(map(sql.Identifier, ["repo_id", *feature_columns])),
            )),
            ("labels.csv", "select repo_id,maintenance_neglected from ghph.v_maintenance_training where "
             + filters),
        ]
        for name, query in queries:
            target = destination / name
            temporary = target.with_suffix(".csv.tmp")
            args = (cutoff, months, repo_ids) if name == "monthly.csv" else parameters
            with temporary.open("wb") as stream:
                statement = sql.SQL("copy ({}) to stdout with (format csv, header)").format(
                    sql.SQL(query) if isinstance(query, str) else query,
                )
                with cursor.copy(statement, args) as copy:
                    for data in copy:
                        stream.write(data)
            temporary.replace(target)
    write_json(destination / "training_manifest.json", {
        "predictor_columns": feature_columns, "target_column": "maintenance_neglected",
        "repository_group_column": "repo_id", "cutoff": cutoff,
        "feature_window_months": 12, "label_window_months": months,
        "target_definition": "maintenance-neglect-v1",
        "historical_status_method": "latest_closure_approximation",
        "warning": "Do not use repo_id or any outcome counts/rates/sensitivity labels as predictors. Split by repo_id.",
    })
    rows = connection.execute("""
        select coverage_complete,
               case when maintenance_neglected then 'neglected'
                    when maintenance_neglected is false then 'does_not_meet_rule'
                    when coverage_complete then 'insufficient_evidence'
                    else 'unavailable' end as label,
               count(*)
        from ghph.maintenance_outcomes
        where repo_id=any(%s) and t0=%s and label_window_months=%s
        group by 1,2
    """, parameters).fetchall()
    return {row[1]: row[2] for row in rows}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screening-dir", required=True, type=Path)
    parser.add_argument("--repo", action="append", default=[])
    parser.add_argument("--limit", type=int, help="Process only this many selected repos")
    parser.add_argument("--migrate", action="store_true", help="Apply missing migrations 005-006 using the admin URL")
    parser.add_argument("--collect-only", action="store_true", help="No database connection or writes")
    parser.add_argument("--load-only", action="store_true", help="No GitHub calls; require completed datasets")
    parser.add_argument("--max-db-mb", type=int, default=450, help="Safety threshold (default: 450 MiB)")
    args = parser.parse_args(argv)
    if args.collect_only and args.load_only:
        parser.error("--collect-only and --load-only are mutually exclusive")
    if args.collect_only and args.migrate:
        parser.error("--collect-only cannot be combined with --migrate")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    if not 1 <= args.max_db_mb <= 450:
        parser.error("--max-db-mb must be 1-450 to leave free-plan safety headroom")
    report = load_selection(args.screening_dir)
    requested = {name.casefold() for name in args.repo}
    selection = [
        row for row in report["results"]
        if not requested or row["repository"].casefold() in requested
    ]
    if requested - {row["repository"].casefold() for row in selection}:
        parser.error("--repo must name a repo in this eligible selection")
    if args.limit:
        selection = selection[:args.limit]
    if args.migrate:
        migrate()
    token = github_token() if not args.load_only else None
    if not args.load_only and not token:
        parser.error("GITHUB_TOKEN is required for collection")
    output = args.screening_dir / "collection"
    output.mkdir(parents=True, exist_ok=True)
    state_path = output / "pipeline_progress.json"
    state = read_json(state_path) if state_path.exists() else {"repositories": {}}
    state.setdefault("worker_id", "collection-" + uuid.uuid4().hex)
    client = CachedGitHub(token, output / "http_cache") if token else None
    started = time.monotonic()
    connection = None
    failed = False
    loaded_ids = []
    try:
        if not args.collect_only:
            connection = connect()
            print(f"Database size: {database_size(connection) / 1024**2:.1f} MiB", flush=True)
        for index, row in enumerate(selection, 1):
            name = row["repository"]
            print(f"[{index}/{len(selection)}] {name}", flush=True)
            lock_held = False
            if connection:
                lock_held = connection.execute(
                    "select pg_try_advisory_lock(hashtextextended(%s,0))", (name,),
                ).fetchone()[0]
                connection.commit()
                if not lock_held:
                    failed = True
                    print("  Another collector holds this repository lock; skipped.", flush=True)
                    continue
                connection.execute("""
                    insert into ghph.ingest_queue(full_name) values(%s)
                    on conflict(full_name) do nothing
                """, (name,))
                queue = connection.execute("""
                    update ghph.ingest_queue set
                        status='claimed',assigned_to=%s,claimed_at=now(),finished_at=null
                    where full_name=%s and (status <> 'claimed' or assigned_to=%s)
                    returning repo_id
                """, (state["worker_id"], name, state["worker_id"])).fetchone()
                connection.commit()
                if not queue:
                    connection.execute("select pg_advisory_unlock(hashtextextended(%s,0))", (name,))
                    connection.commit()
                    failed = True
                    print("  Queue entry belongs to another collector; skipped.", flush=True)
                    continue
            entry = {"started_at": datetime.now(UTC).isoformat(), "status": "collecting"}
            state["repositories"][name] = entry
            write_json(state_path, state)
            try:
                if args.load_only:
                    bundle = read_json(output / name.replace("/", "__") / "dataset.json")
                    if bundle["specification"] != collection_specification(report, name):
                        raise ValueError("Dataset specification differs from selection")
                else:
                    bundle = collect_repository(client, args.screening_dir, report, row)
                counts = {key: len(bundle[key]) for key in ("commits","issues","comments","reviews")}
                entry.update(status="collected", counts=counts)
                if connection:
                    load_repository(connection, bundle, args.max_db_mb * 1024**2)
                    loaded_ids.append(bundle["repository"]["id"])
                    entry["status"] = "loaded"
                    entry["database_bytes"] = database_size(connection)
                    connection.commit()
                entry["finished_at"] = datetime.now(UTC).isoformat()
                print("  " + json.dumps(counts), flush=True)
            except (RuntimeError, ValueError, KeyError, OSError, psycopg.Error) as error:
                if connection:
                    connection.rollback()
                    connection.execute("""
                        update ghph.ingest_queue set status='failed',finished_at=now(),
                            note='Collection/load failed; see local pipeline progress'
                        where full_name=%s and assigned_to=%s
                    """, (name, state["worker_id"]))
                    connection.commit()
                failed = True
                # Database exceptions can include connection details: save only their class/code.
                message = (
                    f"Postgres {type(error).__name__} SQLSTATE={error.sqlstate}"
                    if isinstance(error, psycopg.Error) else str(error)
                )
                entry.update(status="error", error=message)
                print("  ERROR: " + message, flush=True)
                if "safety threshold" in message.lower():
                    break
            finally:
                if connection and lock_held:
                    connection.execute(
                        "select pg_advisory_unlock(hashtextextended(%s,0))", (name,),
                    )
                    connection.commit()
                state.update(
                    updated_at=datetime.now(UTC).isoformat(),
                    invocation_elapsed_seconds=round(time.monotonic() - started, 2),
                    invocation_api_calls=client.calls if client else 0,
                    invocation_graphql_points=client.graphql_points if client else 0,
                )
                write_json(state_path, state)
        if connection and loaded_ids:
            print("Building SQL features, outcomes, and monthly export.", flush=True)
            labels = build_and_export(connection, report, loaded_ids, output)
            state["label_counts"] = labels
            print("Label counts: " + json.dumps(labels), flush=True)
        state["last_invocation_complete"] = not failed
        write_json(state_path, state)
    except KeyboardInterrupt:
        state["last_invocation_complete"] = False
        write_json(state_path, state)
        print("Interrupted. Saved requests will be reused on the next run.", flush=True)
        return 130
    finally:
        if connection:
            connection.close()
    print(f"Saved progress: {state_path}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except psycopg.Error as error:
        print(f"Postgres operation failed: {type(error).__name__}, SQLSTATE={error.sqlstate}",
              file=sys.stderr)
        raise SystemExit(1)
