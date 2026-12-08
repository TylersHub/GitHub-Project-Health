"""Find a separate, outcome-selected sample; never change existing study labels."""

import argparse
from datetime import datetime, timedelta
import hashlib
from itertools import islice
import json
from pathlib import Path
import time

from github_collection import (
    compact_issue, compact_user, load_selection, read_json, replace_file, write_json,
)
from github_graphql_screening import GraphQLScreeningClient
from github_screening import (
    BASE_URL, CREATED_ON_OR_BEFORE, MAX_STARS, MIN_HUMAN_COMMITS,
    MIN_HUMAN_CONTRIBUTORS, MIN_REQUESTS, MIN_STARS, PREFERRED_REQUESTS, UTC,
    add_months, feature_activity, github_token, is_human, metadata_reasons,
    outcome_bounds, parse_date,
)


THRESHOLD_PERCENT = 70


class ScreeningCache:
    """Adapt cached requests to the existing eligibility checker and raw layout."""

    def __init__(self, client, output):
        self.client = client
        self.output = output

    def get(self, url, params, cache_name):
        response = self.client.request("GET", url, params=params)
        write_json(self.output / cache_name, response["data"])
        return response["data"], response["next"]


def discover_candidates(client, excluded_ids, excluded_names):
    base = "language:Python fork:false is:public"
    seen_ids = set(excluded_ids)
    seen_names = set(excluded_names)

    def partition(low, high, first, last, priority):
        query = (
            f"{base} stars:{low}..{high} created:{first}..{last} {priority}"
        )
        params = {"q": query, "sort": "stars", "order": "desc", "per_page": 100}
        url = BASE_URL + "/search/repositories"
        response = client.request("GET", url, params=params)
        payload = response["data"]
        if payload.get("incomplete_results"):
            raise RuntimeError("Incomplete GitHub search; resume rather than count it as exhaustion")
        if payload["total_count"] > 1000:
            if low < high:
                middle = (low + high) // 2
                yield from partition(middle + 1, high, first, last, priority)
                yield from partition(low, middle, first, last, priority)
            elif first < last:
                middle = first + timedelta(days=(last - first).days // 2)
                yield from partition(low, high, first, middle, priority)
                yield from partition(low, high, middle + timedelta(days=1), last, priority)
            else:
                raise RuntimeError("Search shard exceeds 1000 results and cannot be split")
            return
        while True:
            payload = response["data"]
            if payload.get("incomplete_results"):
                raise RuntimeError("Incomplete GitHub search page")
            for repo in payload["items"]:
                name = repo["full_name"]
                if repo["id"] in seen_ids or name.casefold() in seen_names:
                    continue
                seen_ids.add(repo["id"])
                seen_names.add(name.casefold())
                yield name
            if not response["next"]:
                break
            response = client.request("GET", response["next"])

    # Prioritize repositories whose visible development slowed near the study.
    # These are discovery strata, not historical activity or outcome evidence.
    for priority in (
        "pushed:2024-11-01..2025-06-30",
        "pushed:<2024-11-01",
        "pushed:>=2025-07-01",
    ):
        yield from partition(
            MIN_STARS, MAX_STARS, datetime(2008, 1, 1).date(),
            CREATED_ON_OR_BEFORE.date(), priority,
        )


def human_response(user, opener, timestamp, created):
    return (
        is_human(user) and user["id"] != opener
        and created <= parse_date(timestamp) <= created + timedelta(days=30)
    )


def open_at_deadline(item):
    deadline = parse_date(item["created_at"]) + timedelta(days=90)
    return all(
        not at or parse_date(at) > deadline for at in (
            item.get("closed_at"), (item.get("pull_request") or {}).get("merged_at"),
        )
    )


def qualifying_requests(items, cutoff, cohort_end):
    return [
        item for item in items if is_human(item.get("user"))
        and cutoff <= parse_date(item["created_at"]) < cohort_end
    ]


def verify_neglect(client, items, repository, cutoff, cohort_end, comment_pages=None):
    candidates = qualifying_requests(items, cutoff, cohort_end)
    if len(candidates) < MIN_REQUESTS:
        return {
            "status": "insufficient_evidence", "eligible_requests": len(candidates),
            "reason": f"Need at least {MIN_REQUESTS} human-opened requests",
        }
    potentially_neglected = [i for i in candidates if open_at_deadline(i)]
    if len(potentially_neglected) * 100 < len(candidates) * THRESHOLD_PERCENT:
        return {
            "status": "below_neglect_threshold", "eligible_requests": len(candidates),
            "upper_bound_neglected_requests": len(potentially_neglected),
            "reason": "Even with no human responses, fewer than 70% were open/unmerged at day 90",
        }
    responded = set()
    comments = []
    for item in potentially_neglected:
        # A zero total conversation-comment count is sufficient; PR reviews
        # are a separate connection and are always checked below.
        if item.get("comments", 0) == 0:
            continue
        created = parse_date(item["created_at"])
        pages = comment_pages(item) if comment_pages else client.rest_pages(
            f"{BASE_URL}/repos/{repository}/issues/{item['number']}/comments",
            {"per_page": 100},
        )
        for page in pages:
            for comment in page:
                at = parse_date(comment["created_at"])
                if created <= at <= created + timedelta(days=30):
                    comments.append({
                        "id": comment["id"], "issue_number": item["number"],
                        "user": compact_user(comment.get("user")),
                        "created_at": comment["created_at"],
                    })
                    if human_response(
                        comment.get("user"), item["user"]["id"], comment["created_at"], created,
                    ):
                        responded.add(item["number"])
    # Even response-free conversation threads can have submitted human reviews.
    prs = [i for i in potentially_neglected if "pull_request" in i]
    reviews = client.reviews(prs)
    by_number = {i["number"]: i for i in prs}
    for review in reviews:
        item = by_number[review["pr_number"]]
        author = review.get("author") or {}
        user = {
            "id": author.get("databaseId"), "login": author.get("login") or "",
            "type": author.get("__typename"),
        }
        if review.get("submittedAt") and review["state"] != "PENDING" and human_response(
            user, item["user"]["id"], review["submittedAt"], parse_date(item["created_at"]),
        ):
            responded.add(item["number"])
    evidence = [
        {
            **item, "other_human_response_within_30_days": item["number"] in responded,
            "neglected": open_at_deadline(item) and item["number"] not in responded,
        }
        for item in candidates
    ]
    neglected = sum(i["neglected"] for i in evidence)
    return {
        "status": (
            "positive" if neglected * 100 >= len(candidates) * THRESHOLD_PERCENT
            else "below_neglect_threshold"
        ),
        "eligible_requests": len(candidates), "neglected_requests": neglected,
        "neglected_rate": neglected / len(candidates), "requests": evidence,
        "checked_conversation_comments": comments, "checked_pr_reviews": reviews,
        "verification_complete": True,
        "historical_status_method": "latest_closure_approximation",
    }


def screen_candidate(client, output, name, cutoff, snapshot, months, use_graphql=False):
    adapter = ScreeningCache(client, output)
    prefix = name.replace("/", "__")
    if use_graphql:
        repo = client.repository(name)
        write_json(output / prefix / "repo.json", repo)
    else:
        repo, _ = adapter.get(BASE_URL + "/repos/" + name, None, prefix + "/repo.json")
    name = repo["full_name"]
    canonical_prefix = name.replace("/", "__")
    if canonical_prefix != prefix:
        write_json(output / canonical_prefix / "repo.json", repo)
    row = {
        "repository": name, "repo_id": repo["id"], "url": repo["html_url"],
        "status": "ineligible", "reasons": metadata_reasons(repo, cutoff),
        "current_stars": repo["stargazers_count"], "current_archived": repo["archived"],
        "default_branch": repo["default_branch"], "repository_type_check": "metadata_heuristic",
        "feature_commit_history_complete": False, "request_cohort_complete": False,
        "dataset_ready": False,
        "eligibility_transport": "graphql" if use_graphql else "rest",
    }
    if row["reasons"]:
        return row
    cohort_end, end = outcome_bounds(cutoff, months)
    if snapshot < end:
        raise ValueError("Full outcome period has not elapsed")
    items = {}
    url = f"{BASE_URL}/repos/{name}/issues"
    params = {
        "state": "all", "since": cutoff.isoformat(), "sort": "created",
        "direction": "asc", "per_page": 100,
    }
    page_number = 1
    if use_graphql:
        items = client.outcome_requests(name, cutoff, end)
        write_json(output / canonical_prefix / "issues_1.json", list(items.values()))
        url = None
    while url:
        page, next_url = adapter.get(url, params, f"{canonical_prefix}/issues_{page_number}.json")
        stop = False
        for item in page:
            created = parse_date(item["created_at"])
            if created >= end:
                stop = True
                break
            if created >= cutoff:
                items[item["number"]] = compact_issue(item)
        url, params = (None if stop else next_url), None
        page_number += 1
    cohort = qualifying_requests(items.values(), cutoff, cohort_end)
    row.update(
        human_issues=sum("pull_request" not in i for i in cohort),
        human_prs=sum("pull_request" in i for i in cohort),
        eligible_requests=len(cohort), preferred_outcome_evidence=len(cohort) >= PREFERRED_REQUESTS,
        request_cohort_complete=True,
    )
    # Cheap upper bound avoids fetching feature histories for impossible positives.
    possible = sum(open_at_deadline(i) for i in cohort)
    if len(cohort) < MIN_REQUESTS:
        row.update(status="insufficient_evidence", reasons=["Fewer than five human outcome requests"])
        return row
    if possible * 100 < len(cohort) * THRESHOLD_PERCENT:
        row.update(
            status="below_neglect_threshold", upper_bound_neglected_requests=possible,
            reasons=["Fewer than 70% could qualify even without human responses"],
        )
        return row
    row.update(
        client.feature_activity(repo, cutoff, output) if use_graphql
        else feature_activity(adapter, repo, cutoff, canonical_prefix)
    )
    if (
        row["feature_human_commits"] < MIN_HUMAN_COMMITS
        or row["feature_human_contributors"] < MIN_HUMAN_CONTRIBUTORS
    ):
        row["reasons"] = ["Insufficient human feature commits or contributors"]
        return row
    outcome = verify_neglect(
        client, list(items.values()), name, cutoff, cohort_end,
        comment_pages=client.comment_pages if use_graphql else None,
    )
    write_json(output / canonical_prefix / "neglect_evidence.json", outcome)
    row.update({
        key: value for key, value in outcome.items()
        if key not in {"requests", "checked_conversation_comments", "checked_pr_reviews", "status"}
    })
    row["status"] = "eligible" if outcome["status"] == "positive" else outcome["status"]
    row["reasons"] = [] if row["status"] == "eligible" else ["Neglected request rate is below 70%"]
    if row["status"] == "eligible":
        validate_positive(output, row, cutoff, cohort_end)
    return row


def validate_positive(output, row, cutoff, cohort_end):
    folder = output / row["repository"].replace("/", "__")
    repo = read_json(folder / "repo.json")
    if (
        metadata_reasons(repo, cutoff) or repo["id"] != row["repo_id"]
        or repo["full_name"] != row["repository"]
        or not row["feature_commit_history_complete"] or not row["request_cohort_complete"]
    ):
        raise ValueError("Positive candidate failed metadata or coverage revalidation")
    commits = {}
    for path in folder.glob("commits_*.json"):
        for commit in read_json(path):
            if (
                add_months(cutoff, -12) <= parse_date(commit["commit"]["author"]["date"]) < cutoff
                and len(commit["parents"]) <= 1 and is_human(commit.get("author"))
            ):
                commits[commit["sha"]] = commit["author"]["id"]
    if (
        len(commits) < MIN_HUMAN_COMMITS or len(set(commits.values())) < MIN_HUMAN_CONTRIBUTORS
        or len(commits) != row["feature_human_commits"]
        or len(set(commits.values())) != row["feature_human_contributors"]
    ):
        raise ValueError("Positive candidate failed independent feature-count revalidation")
    items = {}
    for path in folder.glob("issues_*.json"):
        items.update({i["number"]: i for i in read_json(path)})
    cohort = qualifying_requests(items.values(), cutoff, cohort_end)
    evidence = read_json(folder / "neglect_evidence.json")
    if (
        not evidence.get("verification_complete") or len(cohort) != row["eligible_requests"]
        or {i["number"] for i in cohort} != {i["number"] for i in evidence["requests"]}
    ):
        raise ValueError("Positive candidate failed outcome-cohort revalidation")
    comments = evidence["checked_conversation_comments"]
    reviews = evidence["checked_pr_reviews"]
    neglected = 0
    for item in cohort:
        at = parse_date(item["created_at"])
        opener = item["user"]["id"]
        number = item["number"]
        responded = any(
            c["issue_number"] == number and human_response(c.get("user"), opener, c["created_at"], at)
            for c in comments
        )
        for review in reviews:
            author = review.get("author") or {}
            user = {
                "id": author.get("databaseId"), "login": author.get("login") or "",
                "type": author.get("__typename"),
            }
            if (
                review["pr_number"] == number and review.get("submittedAt")
                and review["state"] != "PENDING"
                and human_response(user, opener, review["submittedAt"], at)
            ):
                responded = True
        # Evidence includes GraphQL's verified merge timestamp for candidate PRs.
        verified = next(i for i in evidence["requests"] if i["number"] == number)
        neglected += int(open_at_deadline(verified) and not responded)
    if (
        len(cohort) < MIN_REQUESTS or neglected * 100 < len(cohort) * THRESHOLD_PERCENT
        or neglected != row["neglected_requests"]
    ):
        raise ValueError("Positive candidate failed independent 70% outcome revalidation")
    row["saved_evidence_revalidated"] = True


def apply_manual_reviews(state, output):
    path = output / "manual_review.json"
    reviews = read_json(path)["reviews"] if path.exists() else {}
    for row in state["results"]:
        if row["status"] != "eligible":
            continue
        review = reviews.get(row["repository"].casefold())
        row["manual_type_review"] = review or {"decision": "pending"}
        if review and review["decision"] == "excluded":
            row["status"] = "ineligible"
            row["reasons"] = ["Manual type review: " + review["reason"]]


def save_progress(output, state, client, started):
    positive = [r for r in state["results"] if r["status"] == "eligible"]
    state.update(
        eligible_count=len(positive), target_reached=len(positive) >= state["target_eligible"],
        shortfall=max(0, state["target_eligible"] - len(positive)),
        manually_reviewed_eligible_count=sum(
            r.get("manual_type_review", {}).get("decision") == "approved" for r in positive
        ),
        demand_prefilter_rejections=sum(r.get("prefilter_only", False) for r in state["results"]),
        updated_at=datetime.now(UTC).isoformat(),
        invocation_api_calls=client.calls, invocation_cache_hits=client.cache_hits,
        invocation_graphql_points=client.graphql_points,
        invocation_requests_by_resource=client.requests_by_resource,
        invocation_elapsed_seconds=round(time.monotonic() - started, 2),
    )
    write_json(output / "report.json", state)
    write_json(output / "eligible_repos.json", dict(state, results=positive))
    target = output / "eligible_repos.txt"
    temporary = target.with_suffix(".txt.tmp")
    temporary.write_text("".join(r["repository"] + "\n" for r in positive), encoding="utf-8")
    replace_file(temporary, target)


def choose_graphql(client, prefer_graphql):
    now = time.time()
    graphql_wait = max(0, client.wait_until["graphql"] - now)
    rest_wait = max(0, client.wait_until["core"] - now)
    if graphql_wait == rest_wait:
        return prefer_graphql
    return graphql_wait < rest_wait


def prefiltered_candidates(client, names, start, cohort_end, batch_size):
    if batch_size == 0:
        for name in names:
            yield name, None
        return
    names = iter(names)
    while True:
        batch = list(islice(names, batch_size))
        if not batch:
            return
        counts = {}
        if client.wait_until["graphql"] <= time.time():
            try:
                counts = client.demand_counts(batch, start, cohort_end)
                print(f"Demand precheck: {len(batch)} repositories in one GraphQL query", flush=True)
            except (RuntimeError, ValueError, KeyError) as error:
                # Unknown or partial count data must fall back to full screening.
                print("Demand precheck unavailable; using full screening: " + str(error), flush=True)
        for name in batch:
            yield name, counts.get(name)


def demand_rejection(demand):
    if demand is None or demand["total_requests_upper_bound"] >= MIN_REQUESTS:
        return None
    return {
        "repository": demand["repository"], "repo_id": demand["repo_id"],
        "status": "insufficient_evidence",
        "reasons": ["Fewer than five total cohort requests; five human-opened requests are impossible"],
        "eligible_requests": None, "request_cohort_complete": False,
        "feature_commit_history_complete": False, "dataset_ready": False,
        "prefilter_only": True, "demand_prefilter": demand,
        "eligibility_transport": "graphql_demand_prefilter",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exclude-screening-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--target", type=int, default=50)
    parser.add_argument("--transport", choices=("auto", "rest", "graphql"), default="auto",
                        help="Auto alternates available REST/GraphQL eligibility budgets")
    parser.add_argument("--prefilter-batch-size", type=int, choices=range(0, 11), default=10,
                        help="Batch historical request counts for up to 10 repos; 0 disables")
    args = parser.parse_args(argv)
    if args.target < 1:
        parser.error("--target must be positive")
    original = load_selection(args.exclude_screening_dir)
    excluded_names = {r["repository"].casefold() for r in original["results"]}
    excluded_ids = {
        read_json(args.exclude_screening_dir / r["repository"].replace("/", "__") / "repo.json")["id"]
        for r in original["results"]
    }
    signature = hashlib.sha256(json.dumps({
        "ids": sorted(excluded_ids), "cutoff": original["cutoff"],
        "months": original["label_window_months"], "threshold": THRESHOLD_PERCENT,
    }, sort_keys=True).encode()).hexdigest()
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    state_path = output / "report.json"
    if state_path.exists():
        state = read_json(state_path)
        if state["source_signature"] != signature or state["target_eligible"] != args.target:
            parser.error("Existing enrichment output uses a different selection or target")
    else:
        state = {
            key: original[key] for key in (
                "cutoff", "feature_start", "feature_window_months", "label_window_months",
                "outcome_arrivals_end_exclusive", "outcome_end", "request_followup_days", "rules",
            )
        }
        state.update(
            source_signature=signature, snapshot_at=datetime.now(UTC).isoformat(),
            target_eligible=args.target, run_complete=False, results=[],
            enrichment_threshold_percent=THRESHOLD_PERCENT,
            source_sample_size=len(excluded_ids), sample_design="outcome_selected_enrichment",
            limitations=[
                "Not a representative sample; selected on >=70% observed neglect.",
                "Do not estimate population prevalence or use as an unbiased evaluation set.",
                "Existing 80% SQL labels are not changed by this search.",
                "Current metadata and visible default-branch history are not historical snapshots.",
                "Latest closure/merge timestamps approximate historical day-90 status; no reopen timelines.",
                "Unknown identities excluded; bot detection and deleted history may leave gaps.",
                "Tutorial/coursework detection is heuristic; positive candidates need manual metadata review.",
                "Eligible means verified enrichment candidate, not full feature/comment/review collection.",
            ],
        )
    token = github_token()
    if not token:
        parser.error("GITHUB_TOKEN is required")
    client = GraphQLScreeningClient(token, output / "http_cache")
    budgets = client.request("GET", BASE_URL + "/rate_limit")["data"]["resources"]
    for resource in ("core", "graphql", "search"):
        if budgets[resource]["remaining"] < 5:
            client.wait_until[resource] = budgets[resource]["reset"] + 1
    started = time.monotonic()
    # Save prior invocation cost before starting a new one.
    if "invocation_api_calls" in state:
        history = state.setdefault("prior_invocations", [])
        history.append({
            key: state[key] for key in (
                "updated_at", "invocation_api_calls", "invocation_graphql_points",
                "invocation_elapsed_seconds", "invocation_requests_by_resource",
            ) if key in state
        })
    state["run_complete"] = False
    state["transport"] = args.transport
    state["prefilter_batch_size"] = args.prefilter_batch_size
    state.pop("discovery_error", None)
    seen_names = excluded_names | {
        r["repository"].casefold() for r in state["results"] if r["status"] != "error"
    }
    seen_ids = excluded_ids | {
        r["repo_id"] for r in state["results"] if r.get("repo_id") and r["status"] != "error"
    }
    state["results"] = [r for r in state["results"] if r["status"] != "error"]
    apply_manual_reviews(state, output)
    for row in state["results"]:
        if row["status"] == "eligible":
            validate_positive(
                output, row, parse_date(state["cutoff"]),
                parse_date(state["outcome_arrivals_end_exclusive"]),
            )
    save_progress(output, state, client, started)
    try:
        if not state["target_reached"]:
            candidates = prefiltered_candidates(
                client, discover_candidates(client, seen_ids, seen_names),
                parse_date(state["cutoff"]), parse_date(state["outcome_arrivals_end_exclusive"]),
                args.prefilter_batch_size,
            )
            for name, demand in candidates:
                print(
                    f"Checking {name}: {state['eligible_count']}/{args.target} verified positives,"
                    f" {len(state['results'])} examined", flush=True,
                )
                state["currently_checking"] = name
                save_progress(output, state, client, started)
                try:
                    row = demand_rejection(demand)
                    if row is None:
                        row = screen_candidate(
                            client, output, name, parse_date(state["cutoff"]),
                            parse_date(state["snapshot_at"]), state["label_window_months"],
                            use_graphql=(
                                choose_graphql(client, len(state["results"]) % 2 == 0)
                                if args.transport == "auto" else args.transport == "graphql"
                            ),
                        )
                    if row["repo_id"] in seen_ids:
                        continue
                    seen_ids.add(row["repo_id"])
                except (RuntimeError, ValueError, KeyError, OSError) as error:
                    row = {"repository": name, "status": "error", "reasons": [str(error)]}
                state["results"].append(row)
                apply_manual_reviews(state, output)
                state.pop("currently_checking", None)
                save_progress(output, state, client, started)
                print(
                    f"  {row['status']}: {row.get('neglected_requests', '?')}/"
                    f"{row.get('eligible_requests', '?')} neglected; "
                    f"{row.get('feature_human_commits', '?')} feature commits", flush=True,
                )
                if state["target_reached"]:
                    break
        state["run_complete"] = not any(r["status"] == "error" for r in state["results"])
    except (RuntimeError, ValueError, KeyError, OSError) as error:
        state["discovery_error"] = str(error)
        print("Discovery stopped: " + str(error), flush=True)
    except KeyboardInterrupt:
        print("Interrupted; requests and completed candidates saved for resumption.", flush=True)
    save_progress(output, state, client, started)
    print(f"Verified positives: {state['eligible_count']}/{args.target}; report: {state_path}", flush=True)
    return 0 if state["target_reached"] and state["run_complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
