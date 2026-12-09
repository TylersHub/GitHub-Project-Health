"""Candidate screening, not health labeling or complete dataset collection."""

import argparse
import calendar
import json
import os
from pathlib import Path
import re
import sys
import time
from datetime import datetime, timedelta, timezone

import requests
from dotenv import dotenv_values


BASE_URL = "https://api.github.com"
UTC = timezone.utc
DEFAULT_CUTOFF = datetime(2024, 11, 1, tzinfo=UTC)
DEFAULT_OUTCOME_MONTHS = 8
FOLLOWUP_DAYS = 90
CREATED_ON_OR_BEFORE = datetime(2023, 11, 1, tzinfo=UTC)
MIN_STARS = 200
MAX_STARS = 20_000
MIN_REQUESTS = 5
PREFERRED_REQUESTS = 10
MIN_HUMAN_COMMITS = 30
MIN_HUMAN_CONTRIBUTORS = 1
NON_PROJECT_PATTERN = re.compile(
    r"\b(?:tutorials?|coursework|homework|(?:course|class|school|student)[ -]+"
    r"(?:projects?|assignments?))\b", re.IGNORECASE,
)
# Keep aligned with ghph.flag_bot() in migration 003.
KNOWN_BOTS = {
    "dependabot", "dependabot-preview", "renovate", "renovate-bot",
    "github-actions", "pre-commit-ci", "codecov", "imgbot", "greenkeeper",
    "pyup-bot", "allcontributors", "snyk-bot", "mergify", "web-flow",
}


def github_token():
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        return token
    script_dir = Path(__file__).resolve().parent
    for path in (script_dir.parent / ".env", script_dir / ".env"):
        token = (dotenv_values(
            path, encoding="utf-8-sig", interpolate=False,
        ).get("GITHUB_TOKEN") or "").strip()
        if token:
            return token
    return ""


def parse_date(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def add_months(value, months):
    year, month = divmod(value.year * 12 + value.month - 1 + months, 12)
    month += 1
    return value.replace(
        year=year, month=month,
        day=min(value.day, calendar.monthrange(year, month)[1]),
    )


def outcome_bounds(cutoff, months):
    if months not in (6, 8):
        raise ValueError("Outcome window must be 6 or 8 months")
    end = add_months(cutoff, months)
    cohort_end = min(
        add_months(cutoff, months - 3),
        end - timedelta(days=FOLLOWUP_DAYS),
    )
    return cohort_end, end


def is_human(user):
    # Unlinked/deleted accounts and organization accounts are not known humans.
    login = (user or {}).get("login", "").lower()
    return (
        (user or {}).get("type") == "User"
        and bool((user or {}).get("id"))
        and bool(login)
        and not login.endswith("[bot]")
        and login not in KNOWN_BOTS
    )


class GitHub:
    def __init__(self, token, raw_dir, session=None):
        self.session = session or requests.Session()
        self.session.headers.update({
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
        })
        self.raw_dir = Path(raw_dir)
        self.calls = 0

    def get(self, url, params, cache_name):
        for attempt in range(4):
            response = self.session.get(url, params=params, timeout=30)
            self.calls += 1
            limited = response.status_code == 429 or (
                response.status_code == 403
                and (
                    response.headers.get("X-RateLimit-Remaining") == "0"
                    or "Retry-After" in response.headers
                    or "rate limit" in response.text.lower()
                )
            )
            if limited and attempt < 3:
                delay = max(
                    float(response.headers.get("Retry-After", 60)),
                    float(response.headers.get("X-RateLimit-Reset", 0))
                    - time.time() + 1,
                )
                time.sleep(max(1, delay))
                continue
            if response.status_code >= 500 and attempt < 3:
                time.sleep(2 ** attempt)
                continue
            response.raise_for_status()
            payload = response.json()
            target = self.raw_dir / cache_name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            return payload, response.links.get("next", {}).get("url")
        raise RuntimeError("GitHub request retries exhausted")


def discover(client, limit):
    query = (
        f"language:Python stars:{MIN_STARS}..{MAX_STARS} "
        f"created:<={CREATED_ON_OR_BEFORE.date()} fork:false is:public"
    )
    url = f"{BASE_URL}/search/repositories"
    params = {"q": query, "sort": "stars", "order": "desc", "per_page": 100}
    seen = set()
    page = 1
    while url and len(seen) < limit:
        payload, url = client.get(url, params, f"search_{page}.json")
        if payload.get("incomplete_results"):
            raise RuntimeError("GitHub search returned incomplete results; retry discovery")
        for repo in payload["items"]:
            name = repo["full_name"]
            if name.casefold() not in seen:
                seen.add(name.casefold())
                yield name
                if len(seen) == limit:
                    return
        params = None
        page += 1


def metadata_reasons(repo, cutoff, *, original_creation_limit=True):
    reasons = []
    if repo.get("private") or repo.get("visibility") != "public":
        reasons.append("Repository must be public")
    if repo.get("fork"):
        reasons.append("Forks are outside the proposed sample")
    if repo.get("language") != "Python":
        reasons.append("Primary language must be Python")
    project_metadata = " ".join([
        repo["full_name"].split("/")[-1],
        repo.get("description") or "",
        *repo.get("topics", []),
    ]).replace("_", " ")
    match = NON_PROJECT_PATTERN.search(project_metadata)
    if match:
        reasons.append(f"Tutorial/coursework indicator in repository metadata: {match[0]}")
    if not MIN_STARS <= repo["stargazers_count"] <= MAX_STARS:
        reasons.append(f"Current stars must be between {MIN_STARS} and {MAX_STARS}")
    created = parse_date(repo["created_at"])
    if original_creation_limit and created.date() > CREATED_ON_OR_BEFORE.date():
        reasons.append("Repository must have been created on or before November 1, 2023")
    if created > add_months(cutoff, -12):
        reasons.append("Repository must exist for the full pre-cutoff feature window")
    return reasons


def feature_activity(client, repo, cutoff, cache_prefix):
    branch = repo.get("default_branch")
    if not branch:
        raise RuntimeError("Cannot verify feature activity without a default branch")
    feature_start = add_months(cutoff, -12)
    url = f"{BASE_URL}/repos/{repo['full_name']}/commits"
    params = {
        "sha": branch, "since": feature_start.isoformat(),
        "until": cutoff.isoformat(), "per_page": 100,
    }
    seen = set()
    contributors = set()
    human_commits = 0
    unknown = 0
    page = 1
    while url:
        commits, url = client.get(url, params, f"{cache_prefix}/commits_{page}.json")
        for commit in commits:
            if commit["sha"] in seen:
                continue
            seen.add(commit["sha"])
            authored_at = parse_date(commit["commit"]["author"]["date"])
            if not feature_start <= authored_at < cutoff or len(commit["parents"]) > 1:
                continue
            author = commit.get("author")
            if not is_human(author):
                if not author or not author.get("id") or not author.get("type"):
                    unknown += 1
                continue
            human_commits += 1
            contributors.add(author["id"])
        params = None
        page += 1
    return {
        "feature_human_commits": human_commits,
        "feature_human_contributors": len(contributors),
        "unknown_commit_authors": unknown,
        "feature_commit_history_complete": True,
    }


def rest_outcome_items(client, name, cache_prefix, cutoff, cohort_end):
    url = f"{BASE_URL}/repos/{name}/issues"
    params = {"state": "all", "sort": "created", "direction": "desc", "per_page": 100}
    page = 1
    while url:
        items, url = client.get(url, params, f"{cache_prefix}/issues_{page}.json")
        for item in items:
            created = parse_date(item["created_at"])
            if created < cutoff:
                return
            if created < cohort_end:
                yield item
        params = None
        page += 1


def screen(client, name, cutoff, snapshot, outcome_months=DEFAULT_OUTCOME_MONTHS, *, graphql=None):
    cohort_end, outcome_end = outcome_bounds(cutoff, outcome_months)
    cache_prefix = name.replace("/", "__")
    if graphql is None:
        repo, _ = client.get(f"{BASE_URL}/repos/{name}", None, f"{cache_prefix}/repo.json")
    else:
        from github_collection import write_json

        repo = graphql.repository(name)
        cache_prefix = repo["full_name"].replace("/", "__")
        write_json(client.raw_dir / cache_prefix / "repo.json", repo)
    result = {
        "repository": repo["full_name"],
        "url": repo["html_url"],
        "status": "ineligible",
        "reasons": metadata_reasons(repo, cutoff),
        "current_stars": repo["stargazers_count"],
        "current_archived": repo["archived"],
        "default_branch": repo["default_branch"],
        "human_issues": None,
        "human_prs": None,
        "eligible_requests": None,
        "preferred_outcome_evidence": None,
        "feature_human_commits": None,
        "feature_human_contributors": None,
        "feature_commit_history_complete": False,
        "repository_type_check": "metadata_heuristic",
        "request_cohort_complete": False,
        "dataset_ready": False,
    }
    if result["reasons"]:
        return result
    if snapshot < outcome_end:
        result.update(
            status="insufficient_evidence",
            reasons=[f"The full {outcome_months}-month outcome window has not elapsed"],
        )
        return result

    if graphql is None:
        result.update(feature_activity(client, repo, cutoff, cache_prefix))
    else:
        result.update(graphql.feature_activity(repo, cutoff, client.raw_dir))
    if result["feature_human_commits"] < MIN_HUMAN_COMMITS:
        result["reasons"].append(
            f"Need at least {MIN_HUMAN_COMMITS} human non-merge feature commits; "
            f"found {result['feature_human_commits']}",
        )
    if result["feature_human_contributors"] < MIN_HUMAN_CONTRIBUTORS:
        result["reasons"].append(
            f"Need at least {MIN_HUMAN_CONTRIBUTORS} human feature contributor; "
            f"found {result['feature_human_contributors']}",
        )
    if result["reasons"]:
        return result

    if graphql is None:
        items = rest_outcome_items(client, repo["full_name"], cache_prefix, cutoff, cohort_end)
    else:
        items = list(graphql.outcome_requests(repo["full_name"], cutoff, cohort_end).values())
        write_json(client.raw_dir / cache_prefix / "issues_1.json", items)
    seen = set()
    issues = prs = unknown = 0
    for item in items:
        if item["number"] in seen:
            continue
        seen.add(item["number"])
        if not is_human(item.get("user")):
            user = item.get("user") or {}
            login = user.get("login", "").lower()
            if user.get("type") != "Bot" and not login.endswith("[bot]") and login not in KNOWN_BOTS:
                unknown += 1
            continue
        if "pull_request" in item:
            prs += 1
        else:
            issues += 1

    total = issues + prs
    result.update(
        status="eligible" if total >= MIN_REQUESTS else "insufficient_evidence",
        reasons=[] if total >= MIN_REQUESTS else [
            f"Need at least {MIN_REQUESTS} human-opened outcome requests; found {total}",
        ],
        human_issues=issues,
        human_prs=prs,
        unknown_openers=unknown,
        eligible_requests=total,
        preferred_outcome_evidence=total >= PREFERRED_REQUESTS,
        request_cohort_complete=True,
    )
    return result


def save_reports(output, report, client, graphql=None):
    eligible = {}
    for result in report["results"]:
        if result["status"] == "eligible":
            eligible.setdefault(result["repository"].casefold(), result)
    selected = list(eligible.values())
    target = report["target_eligible"]
    report.update(
        api_calls=client.calls + (graphql.calls if graphql else 0),
        rest_calls=client.calls,
        graphql_calls=graphql.calls if graphql else 0,
        graphql_points=graphql.graphql_points if graphql else 0,
        eligible_count=len(selected),
        target_reached=len(selected) >= target if target is not None else None,
        shortfall=max(0, target - len(selected)) if target is not None else None,
    )
    eligible_report = {
        key: value for key, value in report.items()
        if key not in {"results", "discovery_error"}
    }
    eligible_report["results"] = selected
    files = {
        "report.json": json.dumps(report, indent=2),
        "eligible_repos.json": json.dumps(eligible_report, indent=2),
        "eligible_repos.txt": "".join(f"{r['repository']}\n" for r in selected),
    }
    for name, content in files.items():
        target_path = output / name
        temporary = output / f"{name}.tmp"
        temporary.write_text(content, encoding="utf-8")
        temporary.replace(target_path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", action="append", default=[], metavar="OWNER/REPO",
                        help="Screen a specific repository; repeat for multiple repos")
    parser.add_argument("--limit", type=int, default=1000,
                        help="Maximum search candidates (1-1000; default: 1000)")
    parser.add_argument("--target", type=int,
                        help="Eligible repo target (default: 200 for discovery; "
                             "all supplied repos for --repo)")
    parser.add_argument("--cutoff", default="2024-11-01",
                        help="t0 date, YYYY-MM-DD (default: 2024-11-01)")
    parser.add_argument("--outcome-months", type=int, choices=(6, 8),
                        default=DEFAULT_OUTCOME_MONTHS,
                        help="Outcome horizon, applied to the entire batch (default: 8)")
    parser.add_argument("--output", type=Path,
                        help="Output directory for report.json and raw endpoint pages")
    parser.add_argument("--transport", choices=("graphql", "rest"), default="graphql",
                        help="Per-repository screening API (default: graphql); discovery uses REST")
    args = parser.parse_args(argv)
    if not 1 <= args.limit <= 1000:
        parser.error("--limit must be between 1 and GitHub's 1000-result search cap")
    if args.target is not None and args.target < 1:
        parser.error("--target must be at least 1")
    target = args.target if args.target is not None else (None if args.repo else 200)
    if not args.repo and target > args.limit:
        parser.error("--limit must be at least --target (default target: 200)")
    if any(not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", n) for n in args.repo):
        parser.error("--repo must use OWNER/REPO format")
    try:
        cutoff = datetime.strptime(args.cutoff, "%Y-%m-%d").replace(tzinfo=UTC)
    except ValueError:
        parser.error("--cutoff must be a valid YYYY-MM-DD date")
    if cutoff.day != 1:
        parser.error("--cutoff must be the first day of a month")
    cohort_end, outcome_end = outcome_bounds(cutoff, args.outcome_months)
    token = github_token()
    if not token:
        parser.error(
            "Set GITHUB_TOKEN in the repository .env, test\\.env, "
            "or process environment before screening"
        )
    snapshot = datetime.now(UTC)
    output = args.output or (
        Path(__file__).resolve().parents[1] / "data" / "raw" / "screening"
        / snapshot.strftime("%Y%m%dT%H%M%S%fZ")
    )
    if (output / "report.json").exists():
        parser.error("Choose a new screening output directory so saved endpoint pages from different runs cannot mix")
    output.mkdir(parents=True, exist_ok=True)
    client = GitHub(token, output)
    graphql = None
    if args.transport == "graphql":
        from github_graphql_screening import GraphQLScreeningClient

        graphql = GraphQLScreeningClient(token, output / "graphql_cache")
    report = {
        "eligibility_transport": args.transport,
        "snapshot_at": snapshot.isoformat(),
        "cutoff": cutoff.isoformat(),
        "feature_start": add_months(cutoff, -12).isoformat(),
        "feature_window_months": 12,
        "label_window_months": args.outcome_months,
        "outcome_arrivals_end_exclusive": cohort_end.isoformat(),
        "outcome_end": outcome_end.isoformat(),
        "request_followup_days": FOLLOWUP_DAYS,
        "target_eligible": target,
        "candidate_limit": args.limit if not args.repo else None,
        "run_complete": False,
        "rules": {
            "min_stars": MIN_STARS, "max_stars": MAX_STARS,
            "created_on_or_before": CREATED_ON_OR_BEFORE.date().isoformat(),
            "min_human_feature_commits": MIN_HUMAN_COMMITS,
            "min_human_feature_contributors": MIN_HUMAN_CONTRIBUTORS,
            "min_human_outcome_requests": MIN_REQUESTS,
            "preferred_human_outcome_requests": PREFERRED_REQUESTS,
            "excluded_repository_types": ["fork", "tutorial", "coursework"],
        },
        "limitations": [
            "Eligible means a candidate for full collection, not a health label.",
            "Comments, reviews and lifecycle evidence still need complete collection.",
            "Current stars are a sampling filter, not a historical predictor.",
            "Current archive status does not exclude a repo or label its past outcome.",
            "Tutorial/coursework exclusion uses metadata keywords and needs manual validation.",
            "Unknown commit authors are excluded rather than assumed human.",
            "Feature commit counts use the current default branch's observable history.",
            "Ten outcome requests are preferred; five to nine still qualify.",
            "Discovery is a stars-ranked candidate batch, not an exhaustive or random sample.",
            "The sample is restricted to repos with enough observable post-cutoff demand.",
        ],
        "results": [],
    }
    failed = False
    interrupted = False
    save_reports(output, report, client, graphql)
    print(f"Output directory: {output}", flush=True)
    seen = set()
    try:
        names = args.repo or discover(client, args.limit)
        for name in names:
            if name.casefold() in seen:
                continue
            seen.add(name.casefold())
            print(f"Checking: {name} "
                  f"({report['eligible_count']} eligible so far)", flush=True)
            try:
                result = screen(client, name, cutoff, snapshot, args.outcome_months, graphql=graphql)
            except (requests.RequestException, ValueError, KeyError, RuntimeError) as error:
                failed = True
                result = {
                    "repository": name, "status": "error",
                    "reasons": [str(error)], "dataset_ready": False,
                    "request_cohort_complete": False,
                    "feature_commit_history_complete": False,
                }
            report["results"].append(result)
            print(f"{result['status'].upper()}: {name}")
            for reason in result["reasons"]:
                print(f"  {reason}")
            if result.get("feature_human_commits") is not None:
                print(f"  Feature activity: {result['feature_human_commits']} human commits, "
                      f"{result['feature_human_contributors']} human contributors")
            if result.get("eligible_requests") is not None:
                print(f"  Human outcome requests: {result['eligible_requests']} "
                      f"({result['human_issues']} issues, {result['human_prs']} PRs)")
                if result["status"] == "eligible":
                    print("  Outcome evidence: "
                          + ("preferred (10+)" if result["preferred_outcome_evidence"]
                             else "minimum only (5-9)"))
            save_reports(output, report, client, graphql)
            if report["target_reached"]:
                break
    except (requests.RequestException, ValueError, KeyError, RuntimeError) as error:
        failed = True
        report["discovery_error"] = str(error)
        print(f"Discovery failed: {error}", file=sys.stderr)
    except KeyboardInterrupt:
        interrupted = True
        print("\nInterrupted; completed results have been saved.", file=sys.stderr)
    report["run_complete"] = not failed and not interrupted
    save_reports(output, report, client, graphql)
    print(f"Eligible for full collection: {report['eligible_count']}/"
          f"{len(report['results'])} checked")
    if report["shortfall"]:
        print(f"Target not reached: need {report['shortfall']} more eligible repos.",
              file=sys.stderr)
    print(f"Report: {output / 'report.json'}")
    print(f"Eligible repositories: {output / 'eligible_repos.txt'}")
    if interrupted:
        return 130
    if failed:
        return 1
    return 2 if report["shortfall"] else 0
