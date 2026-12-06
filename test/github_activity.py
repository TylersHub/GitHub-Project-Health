"""Describe outcome-period commit activity without changing study labels or the database."""

import argparse
from collections import Counter
import csv
from datetime import datetime
from pathlib import Path
import time

from github_collection import CachedGitHub, load_selection, read_json, write_json
from github_screening import BASE_URL, UTC, github_token, is_human, parse_date


def activity_category(human_commits, period_days):
    if period_days <= 0 or human_commits < 0:
        raise ValueError("Activity requires a positive period and nonnegative commit count")
    if human_commits * 90 < 5 * period_days:
        return "very_low"
    if human_commits * 90 < 90 * period_days:
        return "moderate"
    return "high"


def collect_activity(client, repository, start, end):
    if end <= start:
        raise ValueError("The activity period must end after it starts")
    name = repository["full_name"]
    branch = repository["default_branch"]
    monthly = {}
    month = start.replace(day=1)
    while month < end:
        monthly[month.strftime("%Y-%m")] = 0
        month = month.replace(year=month.year + 1, month=1) if month.month == 12 else month.replace(
            month=month.month + 1,
        )
    seen = set()
    authors = set()
    human = merges = nonhuman = 0
    latest = None
    pages = 0
    for page in client.rest_pages(f"{BASE_URL}/repos/{name}/commits", {
        "sha": branch, "since": start.isoformat(), "until": end.isoformat(), "per_page": 100,
    }):
        pages += 1
        for commit in page:
            sha = commit["sha"]
            if sha in seen:
                continue
            seen.add(sha)
            # GitHub's history date filter uses committer time, not author time.
            at = parse_date(commit["commit"]["committer"]["date"])
            if not start <= at < end:
                continue
            if len(commit["parents"]) > 1:
                merges += 1
            elif is_human(commit.get("author")):
                human += 1
                authors.add(commit["author"]["id"])
                monthly[at.strftime("%Y-%m")] += 1
                latest = max(latest, at) if latest else at
            else:
                nonhuman += 1
    days = (end - start).total_seconds() / 86400
    return {
        "repository": name, "repo_id": repository["id"], "default_branch": branch,
        "coverage_complete": True, "pages": pages,
        "human_nonmerge_commits": human, "human_contributors": len(authors),
        "human_commits_per_90_days": round(human * 90 / days, 6),
        "activity_category": activity_category(human, days),
        "excluded_merge_commits": merges, "excluded_bot_or_unknown_commits": nonhuman,
        "last_human_commit_in_period": latest.isoformat() if latest else None,
        "monthly_human_commits": monthly,
        "archived_at_screening_snapshot": repository.get("archived"),
        "collected_at": datetime.now(UTC).isoformat(),
    }


def save_report(output, specification, rows, client, started, complete):
    counts = Counter(
        row["activity_category"] for row in rows.values() if row["coverage_complete"]
    )
    write_json(output / "activity_report.json", {
        "specification": specification, "run_complete": complete,
        "classified_repositories": sum(counts.values()),
        "category_counts": {key: counts[key] for key in ("very_low", "moderate", "high")},
        "unknown_repositories": sum(not row["coverage_complete"] for row in rows.values()),
        "archived_at_screening_snapshot": sum(
            row.get("archived_at_screening_snapshot") is True for row in rows.values()
        ),
        "invocation_api_calls": client.calls, "invocation_cache_hits": client.cache_hits,
        "invocation_elapsed_seconds": round(time.monotonic() - started, 2),
        "updated_at": datetime.now(UTC).isoformat(), "results": list(rows.values()),
    })
    columns = [
        "repository", "repo_id", "coverage_complete", "activity_category",
        "human_nonmerge_commits", "human_contributors", "human_commits_per_90_days",
        "last_human_commit_in_period", "archived_at_screening_snapshot", "error",
    ]
    target = output / "activity.csv"
    temporary = target.with_suffix(".csv.tmp")
    with temporary.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows.values())
    temporary.replace(target)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screening-dir", required=True, type=Path)
    args = parser.parse_args(argv)
    selection = load_selection(args.screening_dir)
    start = parse_date(selection["cutoff"])
    end = parse_date(selection["outcome_end"])
    if not start < end <= datetime.now(UTC):
        parser.error("The full activity period must have elapsed")
    token = github_token()
    if not token:
        parser.error("GITHUB_TOKEN is required")
    output = args.screening_dir / "activity"
    output.mkdir(parents=True, exist_ok=True)
    specification = {
        "version": 1, "start_inclusive": start.isoformat(), "end_exclusive": end.isoformat(),
        "period_days": (end - start).total_seconds() / 86400,
        "timestamp_basis": "committer_date", "identity_basis": "linked_human_author",
        "normalization_days": 90, "very_low_below": 5, "high_at_least": 90,
        "archive_snapshot_at": selection["snapshot_at"],
        "limitations": [
            "Descriptive commit activity, not abandonment or maintenance-neglect ground truth.",
            "Recorded default-branch history as visible at collection; rewritten/deleted history may be missing.",
            "Bots, unknown authors and merge commits are excluded.",
            "Archive status is a screening snapshot, not historical outcome-period status.",
            "Whole-period average per 90 days; not activity in the final 90 days.",
        ],
    }
    client = CachedGitHub(token, output / "http_cache")
    rows = {}
    started = time.monotonic()
    failed = False
    try:
        for index, selected in enumerate(selection["results"], 1):
            name = selected["repository"]
            print(f"[{index}/{len(selection['results'])}] {name}", flush=True)
            cache = output / (name.replace("/", "__") + ".json")
            repository = read_json(args.screening_dir / name.replace("/", "__") / "repo.json")
            try:
                if cache.exists():
                    saved = read_json(cache)
                    if saved["specification"] != specification:
                        raise ValueError("Cached activity uses a different specification")
                    row = saved["result"]
                else:
                    row = collect_activity(client, repository, start, end)
                    write_json(cache, {"specification": specification, "result": row})
                rows[name] = row
                print(
                    f"  {row['activity_category']}: {row['human_nonmerge_commits']} human commits"
                    f" ({row['human_commits_per_90_days']:.2f}/90 days)", flush=True,
                )
            except (RuntimeError, ValueError, KeyError, OSError) as error:
                failed = True
                rows[name] = {
                    "repository": name, "repo_id": repository["id"],
                    "coverage_complete": False, "activity_category": None, "error": str(error),
                    "archived_at_screening_snapshot": repository.get("archived"),
                }
                print(f"  UNKNOWN: {error}", flush=True)
            save_report(output, specification, rows, client, started, False)
    except KeyboardInterrupt:
        save_report(output, specification, rows, client, started, False)
        print("Interrupted; completed requests and results can be reused.", flush=True)
        return 130
    save_report(output, specification, rows, client, started, not failed)
    print("Saved activity report: " + str(output / "activity_report.json"), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
