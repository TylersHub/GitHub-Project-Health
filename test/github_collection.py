"""Resumable missing-data collection using the screener's existing cache."""

import hashlib
import json
from pathlib import Path
import time
from datetime import datetime

import requests

from github_screening import BASE_URL, UTC, parse_date


REVIEWS_QUERY = """
query($ids: [ID!]!, $after: String) {
  nodes(ids: $ids) {
    __typename
    ... on PullRequest {
      id number mergedAt
      reviews(first: 100, after: $after) {
        nodes {
          databaseId state submittedAt
          author {
            __typename login
            ... on User { databaseId }
            ... on Bot { databaseId }
          }
        }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
  rateLimit { cost remaining resetAt }
}
"""


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def replace_file(source, destination):
    for attempt in range(8):
        try:
            Path(source).replace(destination)
            return
        except PermissionError:
            if attempt == 7:
                raise
            time.sleep(min(0.1 * 2 ** attempt, 2))


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, separators=(",", ":")), encoding="utf-8")
    replace_file(temporary, path)


def chunks(values, size):
    for offset in range(0, len(values), size):
        yield values[offset:offset + size]


def keep_fields(value, fields):
    return {key: value[key] for key in fields if key in value}


def compact_user(user):
    return keep_fields(user, ("id", "login", "type")) if user else None


def compact_commit(commit):
    return {
        "sha": commit["sha"], "author": compact_user(commit.get("author")),
        "parents": [{} for _ in commit["parents"]],
        "commit": {
            "author": keep_fields(commit["commit"]["author"], ("date", "email")),
            "committer": keep_fields(commit["commit"]["committer"], ("date",)),
        },
    }


def compact_issue(item):
    value = keep_fields(item, (
        "number", "node_id", "state", "created_at", "closed_at", "comments", "draft",
    ))
    value["user"] = compact_user(item.get("user"))
    if "pull_request" in item:
        value["pull_request"] = keep_fields(item["pull_request"], ("merged_at",))
    return value


class CachedGitHub:
    def __init__(self, token, cache_dir, session=None, *, max_rate_limit_wait=None):
        self.session = session or requests.Session()
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self.session.headers.update(headers)
        self.max_rate_limit_wait = max_rate_limit_wait
        self.cache_dir = Path(cache_dir)
        self.calls = 0
        self.cache_hits = 0
        self.graphql_points = 0
        self.wait_until = {"core": 0, "graphql": 0, "search": 0}
        self.requests_by_resource = {"core": 0, "graphql": 0, "search": 0}

    def request(self, method, url, *, params=None, body=None):
        if not url.startswith(BASE_URL + "/"):
            raise ValueError("Only api.github.com endpoints are allowed")
        key = hashlib.sha256(json.dumps(
            [method, url, params, body], sort_keys=True,
        ).encode()).hexdigest()
        path = self.cache_dir / f"{key}.json"
        cacheable = url != BASE_URL + "/rate_limit"
        if cacheable and path.exists():
            self.cache_hits += 1
            return read_json(path)
        resource = (
            "graphql" if body else "search"
            if url.startswith(BASE_URL + "/search/") else "core"
        )
        for attempt in range(6):
            delay = self.wait_until[resource] - time.time()
            if self.max_rate_limit_wait is not None and delay > self.max_rate_limit_wait:
                raise RuntimeError("GitHub rate limit reached. Set GITHUB_TOKEN or retry after the limit resets.")
            if delay > 0:
                print(f"Waiting {int(delay) + 1}s for {resource} rate-limit reset.", flush=True)
                time.sleep(delay + 1)
            try:
                response = self.session.request(
                    method, url, params=params, json=body, timeout=(15, 90),
                )
                self.calls += 1
                self.requests_by_resource[resource] += 1
            except (requests.Timeout, requests.ConnectionError):
                if attempt == 5:
                    raise RuntimeError("GitHub transport retries exhausted") from None
                time.sleep(2 ** attempt)
                continue
            remaining = response.headers.get("X-RateLimit-Remaining")
            reset = float(response.headers.get("X-RateLimit-Reset", 0))
            if remaining is not None and int(remaining) < 5:
                self.wait_until[resource] = reset + 1
            if response.status_code in (403, 429) and (
                remaining == "0" or "Retry-After" in response.headers
                or "rate limit" in response.text.lower()
            ):
                if attempt == 5:
                    raise RuntimeError("GitHub rate-limit retries exhausted")
                self.wait_until[resource] = max(
                    self.wait_until[resource],
                    time.time() + float(response.headers.get("Retry-After", 60 * 2 ** attempt)),
                )
                continue
            if response.status_code >= 500 and attempt < 5:
                time.sleep(2 ** attempt)
                continue
            if response.status_code != 200:
                raise RuntimeError(f"GitHub returned HTTP {response.status_code}")
            data = response.json()
            if body and data.get("errors"):
                limited = any(
                    e.get("type") == "RATE_LIMITED"
                    or "rate limit" in e.get("message", "").lower()
                    for e in data["errors"]
                )
                if limited and attempt < 5:
                    self.wait_until[resource] = max(
                        self.wait_until[resource], time.time() + 60 * 2 ** attempt,
                    )
                    continue
                # HTTP 200 can contain partial data; never cache it as complete.
                raise RuntimeError("GraphQL returned errors/partial data")
            if body:
                rate = data["data"]["rateLimit"]
                self.graphql_points += rate["cost"]
                if rate["remaining"] < 5:
                    self.wait_until["graphql"] = parse_date(rate["resetAt"]).timestamp() + 1
            result = {
                "data": data,
                "next": response.links.get("next", {}).get("url"),
                "fetched_at": datetime.now(UTC).isoformat(),
            }
            if cacheable:
                write_json(path, result)
            return result
        raise RuntimeError("GitHub request retries exhausted")

    def rest_pages(self, url, params):
        while url:
            page = self.request("GET", url, params=params)
            if not isinstance(page["data"], list):
                raise RuntimeError("Expected a GitHub list response")
            yield page["data"]
            url, params = page["next"], None

    def reviews(self, items):
        output = []
        ids = [item["node_id"] for item in items]
        for batch in chunks(ids, 20):
            pending = [(batch, None)]
            while pending:
                node_ids, cursor = pending.pop()
                response = self.request(
                    "POST", BASE_URL + "/graphql",
                    body={"query": REVIEWS_QUERY, "variables": {"ids": node_ids, "after": cursor}},
                )
                nodes = response["data"]["data"]["nodes"]
                if len(nodes) != len(node_ids):
                    raise RuntimeError("GraphQL omitted PR nodes")
                for node in nodes:
                    if not node or node["__typename"] != "PullRequest":
                        raise RuntimeError("An expected PR is unavailable in GraphQL")
                    connection = node["reviews"]
                    for review in connection["nodes"]:
                        if review["databaseId"] is None:
                            raise RuntimeError("A review has no database ID")
                        output.append(dict(review, pr_number=node["number"]))
                    info = connection["pageInfo"]
                    if info["hasNextPage"]:
                        if not info["endCursor"] or info["endCursor"] == cursor:
                            raise RuntimeError("Review pagination did not advance")
                        pending.append(([node["id"]], info["endCursor"]))
                    item = next(i for i in items if i["node_id"] == node["id"])
                    item.setdefault("pull_request", {})["merged_at"] = node["mergedAt"]
        return output


def load_selection(screening_dir):
    report = read_json(Path(screening_dir) / "eligible_repos.json")
    if not report.get("run_complete") or not report.get("target_reached"):
        raise ValueError("The selection must be a completed eligible-target screening run")
    rows = report["results"]
    if any(row["status"] != "eligible" for row in rows):
        raise ValueError("Selection contains a non-eligible repository")
    names = [row["repository"].casefold() for row in rows]
    if len(names) != len(set(names)):
        raise ValueError("Selection contains duplicate repositories")
    return report


def collection_specification(report, name):
    return {
        "repo": name,
        "feature_start": parse_date(report["feature_start"]).isoformat(),
        "cutoff": parse_date(report["cutoff"]).isoformat(),
        "outcome_end": parse_date(report["outcome_end"]).isoformat(),
        "version": 2,
    }


def collect_repository(client, screening_dir, report, selected, *, feature_only=False):
    name = selected["repository"]
    folder = Path(screening_dir) / name.replace("/", "__")
    destination = Path(screening_dir) / "collection" / name.replace("/", "__")
    start = parse_date(report["feature_start"])
    cutoff = parse_date(report["cutoff"])
    end = parse_date(report["outcome_end"])
    if feature_only and end != cutoff:
        raise ValueError("Feature-only collection must stop at the cutoff")
    specification = collection_specification(report, name)
    bundle_path = destination / "dataset.json"
    previous_bundle = None
    if bundle_path.exists():
        bundle = read_json(bundle_path)
        old_specification = bundle.get("specification") or {}
        if old_specification == specification:
            return bundle
        if not (
            old_specification.get("version") == 1
            and dict(old_specification, version=2) == specification
        ):
            raise ValueError("Cached collection uses different study bounds")
        previous_bundle = bundle
    if not selected.get("feature_commit_history_complete"):
        raise ValueError("Cannot reuse feature commits without screening completion evidence")

    repo = read_json(folder / "repo.json")
    if repo["full_name"].casefold() != name.casefold():
        raise ValueError("Cached repository does not match the selection")
    commits = {}
    for path in sorted(folder.glob("commits_*.json")):
        for commit in read_json(path):
            at = parse_date(commit["commit"]["author"]["date"])
            if start <= at < cutoff:
                commits[commit["sha"]] = compact_commit(commit)
    if not commits and not feature_only:
        raise ValueError("Eligible repository has no cached feature commits")
    issues = {}
    for path in sorted(folder.glob("issues_*.json")):
        for item in read_json(path):
            if parse_date(item["created_at"]) < end:
                issues[item["number"]] = compact_issue(item)

    def absorb(pages, stop_at_cutoff=False):
        for page in pages:
            stop = False
            for item in page:
                created = parse_date(item["created_at"])
                if stop_at_cutoff and created >= cutoff:
                    stop = True
                    break
                if created < end:
                    issues[item["number"]] = compact_issue(item)
            if stop:
                break

    base = f"{BASE_URL}/repos/{name}"
    # since is update time; all-open without since recovers untouched old backlog.
    absorb(client.rest_pages(base + "/issues", {
        "state": "all", "since": start.isoformat(), "sort": "created",
        "direction": "asc", "per_page": 100,
    }), stop_at_cutoff=True)
    absorb(client.rest_pages(base + "/issues", {
        "state": "open", "sort": "created", "direction": "asc", "per_page": 100,
    }), stop_at_cutoff=True)
    if not feature_only and not selected.get("request_cohort_complete"):
        raise ValueError("Cannot reuse outcome requests without screening completion evidence")

    # Older closed PRs can still have in-window reviews; do not drop them here.
    comments = {}
    for page in client.rest_pages(base + "/issues/comments", {
        "since": start.isoformat(), "sort": "created", "direction": "asc", "per_page": 100,
    }):
        stop = False
        for comment in page:
            at = parse_date(comment["created_at"])
            if at >= end:
                stop = True
                break
            number = int(comment["issue_url"].rsplit("/", 1)[-1])
            if start <= at and number in issues:
                comments[comment["id"]] = {
                    "id": comment["id"], "issue_number": number,
                    "user": compact_user(comment.get("user")), "created_at": comment["created_at"],
                }
        if stop:
            break
    previous_prs = {
        i["number"]: i for i in previous_bundle["issues"] if "pull_request" in i
    } if previous_bundle else {}
    for number, item in previous_prs.items():
        if number in issues:
            issues[number]["pull_request"] = item["pull_request"]
    reviews = list(previous_bundle["reviews"]) if previous_bundle else []
    reviews.extend(client.reviews([
        i for i in issues.values()
        if "pull_request" in i and i["number"] not in previous_prs
    ]))
    reviews = [
        r for r in reviews if r.get("submittedAt")
        and start <= parse_date(r["submittedAt"]) < end
        and r["state"] != "PENDING"
    ]
    bundle = {
        "specification": specification, "repository": repo,
        "snapshot_at": report["snapshot_at"],
        "collected_at": datetime.now(UTC).isoformat(),
        "commits": list(commits.values()), "issues": list(issues.values()),
        "comments": list(comments.values()), "reviews": reviews,
        "coverage": {
            "commits_features": [start.isoformat(), cutoff.isoformat()],
            "issues": [start.isoformat(), end.isoformat()],
            "comments": [start.isoformat(), end.isoformat()],
            "reviews": [start.isoformat(), end.isoformat()],
        },
        "historical_status_method": "latest_closure_approximation",
    }
    write_json(bundle_path, bundle)
    return bundle
