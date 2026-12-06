"""Minimal-field, transactional Postgres loading; never logs connection strings."""

import hashlib
import os
from pathlib import Path

from dotenv import dotenv_values
import psycopg
from psycopg import sql

from github_collection import chunks
from github_screening import is_human, KNOWN_BOTS


ROOT = Path(__file__).resolve().parents[1]


def setting(name):
    if os.environ.get(name):
        return os.environ[name]
    return dotenv_values(ROOT / ".env", interpolate=False).get(name)


def connect(admin=False):
    key = "GHPH_ADMIN_DATABASE_URL" if admin else "GHPH_DATABASE_URL"
    connection_string = setting(key)
    if not connection_string:
        raise RuntimeError(f"Configure {key} in the repository .env")
    connection = psycopg.connect(connection_string, connect_timeout=20)
    connection.execute("set timezone = 'UTC'")
    connection.execute("set statement_timeout = '10min'")
    # pg_stat_ssl describes the pooler-to-server hop, not this client connection.
    if not connection.pgconn.ssl_in_use:
        connection.close()
        raise RuntimeError("The Postgres connection must use SSL")
    return connection


def database_size(connection):
    return connection.execute("select pg_database_size(current_database())").fetchone()[0]


def upsert(connection, table, columns, keys, rows):
    if not rows:
        return
    columns = list(columns)
    updates = [c for c in columns if c not in keys]
    query = sql.SQL(
        "insert into ghph.{} ({}) values ({}) on conflict ({}) do update set {}",
    ).format(
        sql.Identifier(table),
        sql.SQL(",").join(map(sql.Identifier, columns)),
        sql.SQL(",").join(sql.Placeholder() for _ in columns),
        sql.SQL(",").join(map(sql.Identifier, keys)),
        sql.SQL(",").join(
            sql.SQL("{}=excluded.{}").format(sql.Identifier(c), sql.Identifier(c))
            for c in updates
        ),
    )
    with connection.cursor() as cursor:
        for batch in chunks(rows, 500):
            cursor.executemany(query, batch)


def author_record(user, commit=None):
    user = user or {}
    if user.get("id"):
        login = user.get("login")
        bot = (
            user.get("type") == "Bot" or (login or "").lower().endswith("[bot]")
            or (login or "").lower() in KNOWN_BOTS
        )
        return (f"gh:{user['id']}", user["id"], login, bot, is_human(user))
    if commit is None:
        return None
    email = commit["commit"]["author"].get("email", "").strip().lower()
    key = (
        "email:" + hashlib.sha256(email.encode()).hexdigest() if email
        else "unknown-commit:" + commit["sha"]
    )
    return key, None, None, False, False


def review_user(review):
    author = review.get("author")
    if not author or not author.get("databaseId"):
        return None
    return {
        "id": author["databaseId"], "login": author["login"],
        "type": author["__typename"],
    }


def load_repository(connection, bundle, max_bytes=450 * 1024 * 1024):
    current_bytes = database_size(connection)
    estimated_bytes = sum(
        len(bundle[key]) * allowance for key, allowance in
        (("commits", 600), ("issues", 1200), ("comments", 400), ("reviews", 500))
    )
    if current_bytes + estimated_bytes >= max_bytes:
        raise RuntimeError("Database safety threshold reached; no further repos loaded")
    repo = bundle["repository"]
    rid = repo["id"]
    start = bundle["specification"]["feature_start"]
    snapshot = bundle["snapshot_at"]
    owner = repo["full_name"].split("/")[0]
    license_id = (repo.get("license") or {}).get("spdx_id")
    if connection.execute(
        "select to_regclass('ghph.study_features') is not null",
    ).fetchone()[0] is not True:
        raise RuntimeError("Apply migration 005 before loading")
    # One transaction per repo; an error rolls back parents, children and coverage together.
    with connection.transaction():
        upsert(connection, "repos", (
            "repo_id", "full_name", "owner_login", "description", "primary_language", "topics",
            "stars", "forks", "open_issues", "is_fork", "license_spdx", "default_branch",
            "created_at", "pushed_at", "archived", "snapshot_at", "history_from",
        ), ("repo_id",), [(
            rid, repo["full_name"], owner, repo.get("description"), repo.get("language"),
            repo.get("topics") or [], repo.get("stargazers_count"), repo.get("forks_count"),
            repo.get("open_issues_count"), repo.get("fork", False), license_id,
            repo.get("default_branch"), repo["created_at"], repo.get("pushed_at"),
            repo.get("archived", False), snapshot, start[:10],
        )])
        records = {}
        for commit in bundle["commits"]:
            record = author_record(commit.get("author"), commit)
            records[record[0]] = record
        for item in bundle["issues"] + bundle["comments"]:
            record = author_record(item.get("user"))
            if record:
                records[record[0]] = record
        for review in bundle["reviews"]:
            record = author_record(review_user(review))
            if record:
                records[record[0]] = record
        # Preserve manually flagged bots and canonical identity links on reruns.
        with connection.cursor() as cursor:
            cursor.executemany("""
                insert into ghph.authors
                    (author_key,github_user_id,login,is_bot,is_human)
                values (%s,%s,%s,%s,%s)
                on conflict(author_key) do update set
                    login=coalesce(excluded.login,authors.login),
                    is_bot=authors.is_bot or excluded.is_bot,
                    is_human=excluded.is_human
            """, list(records.values()))
        author_ids = dict(connection.execute(
            "select author_key,author_id from ghph.authors where author_key=any(%s)",
            (list(records),),
        ).fetchall()) if records else {}

        def aid(user, commit=None):
            record = author_record(user, commit)
            return author_ids[record[0]] if record else None

        upsert(connection, "commits", (
            "repo_id", "sha", "author_id", "authored_at", "committed_at", "parent_count",
        ), ("repo_id", "sha"), [
            (rid, c["sha"], aid(c.get("author"), c), c["commit"]["author"]["date"],
             c["commit"]["committer"]["date"], len(c["parents"]))
            for c in bundle["commits"]
        ])
        upsert(connection, "issues", (
            "repo_id", "number", "is_pr", "author_id", "state", "created_at", "closed_at",
            "merged_at", "comment_count", "is_draft",
        ), ("repo_id", "number"), [
            (rid, i["number"], "pull_request" in i, aid(i.get("user")), i["state"],
             i["created_at"], i.get("closed_at"), (i.get("pull_request") or {}).get("merged_at"),
             i.get("comments", 0), i.get("draft") if "pull_request" in i else None)
            for i in bundle["issues"]
        ])
        upsert(connection, "issue_comments", (
            "repo_id", "comment_id", "issue_number", "author_id", "created_at",
        ), ("repo_id", "comment_id"), [
            (rid, c["id"], c["issue_number"], aid(c.get("user")), c["created_at"])
            for c in bundle["comments"]
        ])
        upsert(connection, "pr_reviews", (
            "repo_id", "review_id", "pr_number", "reviewer_id", "state", "submitted_at",
        ), ("repo_id", "review_id"), [
            (rid, r["databaseId"], r["pr_number"], aid(review_user(r)),
             r["state"], r["submittedAt"])
            for r in bundle["reviews"]
        ])
        counts = {
            "commits_features": len(bundle["commits"]), "issues": len(bundle["issues"]),
            "comments": len(bundle["comments"]), "reviews": len(bundle["reviews"]),
        }
        upsert(connection, "ingest_log", (
            "repo_id", "endpoint", "status", "rows", "message", "fetched_at",
            "coverage_from", "coverage_until", "pagination_complete",
        ), ("repo_id", "endpoint"), [
            (rid, endpoint, "ok", counts[endpoint],
             "Cached screening + complete study collection; historical closure state approximate",
             bundle["collected_at"], bounds[0], bounds[1], True)
            for endpoint, bounds in bundle["coverage"].items()
        ])
        connection.execute("""
            insert into ghph.ingest_queue
                (full_name,repo_id,status,finished_at,note)
            values (%s,%s,'done',now(),%s)
            on conflict(full_name) do update set
                repo_id=excluded.repo_id,status='done',finished_at=now(),note=excluded.note
        """, (repo["full_name"], rid, "Study endpoints complete; lifecycle-state approximation"))
        if database_size(connection) >= max_bytes:
            raise RuntimeError("Database safety threshold reached during load; transaction rolled back")
    connection.commit()
    return counts
