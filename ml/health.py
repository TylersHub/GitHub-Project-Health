"""Report observed maintenance health and optional model scores for one GitHub repo."""

import argparse
from contextlib import contextmanager, redirect_stdout
from datetime import date, datetime
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

import joblib
import pandas as pd
import requests

try:
    import psycopg
except ImportError as error:
    raise SystemExit(
        "The Python interpreter running ml.health could not load psycopg. "
        "From the project folder in PowerShell, run:\n"
        r"  .\ml\.venv\Scripts\python.exe -m pip install -r .\ml\requirements.txt"
        "\nThen run ml.health using that same interpreter."
    ) from error

from ml.train import ML_DIR, development_ids, positive_scores

# The existing collection scripts share modules under test/.
sys.path.insert(0, str(ML_DIR.parent / "test"))
from github_collection import collect_repository, write_json
from github_graphql_screening import GraphQLScreeningClient
from github_screening import BASE_URL, DEFAULT_OUTCOME_MONTHS, MIN_HUMAN_COMMITS, MIN_REQUESTS, UTC
from github_screening import add_months, feature_activity, github_token, metadata_reasons, outcome_bounds, parse_date
from supabase_loader import load_repository


REPO_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+")
NEGLECT_THRESHOLD_PERCENT = 70  # Match the checked-in ML export's label.
METRICS = {
    "human_commits": "Human non-merge commits",
    "human_contributors": "Human contributors",
    "days_since_last_commit": "Days since last human commit",
    "bf80": "Contributors accounting for 80% of commits",
    "top_contributor_share": "Top contributor's share of commits",
    "open_issues": "Open issues at cutoff",
    "open_prs": "Open pull requests at cutoff",
    "issue_no_response_30d_fraction": "Issues without a human response within 30 days",
    "pr_no_review_30d_fraction": "Pull requests without a human review within 30 days",
}


def repo_name(value):
    value = value.strip()
    if "://" in value:
        url = urlsplit(value)
        if url.scheme != "https" or url.netloc.lower() != "github.com" or url.query or url.fragment:
            raise argparse.ArgumentTypeError("Use owner/repo or an https://github.com/owner/repo URL")
        value = url.path.removeprefix("/").rstrip("/").removesuffix(".git")
    if not REPO_NAME.fullmatch(value) or value.split("/")[1] in {".", ".."}:
        raise argparse.ArgumentTypeError("Use owner/repo or an https://github.com/owner/repo URL")
    return value


class HealthGitHub(GraphQLScreeningClient):
    def __init__(self, token, cache_dir, transport="auto"):
        super().__init__(token, cache_dir / "http", max_rate_limit_wait=30)
        self.raw_dir = cache_dir
        if transport == "graphql" and not token:
            raise ValueError("GraphQL requires a GitHub token. Set GITHUB_TOKEN or use --transport rest.")
        self.use_graphql = bool(token) and transport != "rest"

    def repo_metadata(self, name):
        if self.use_graphql:
            return self.repository(name)
        return self.request("GET", f"{BASE_URL}/repos/{name}")["data"]

    def collect_feature_activity(self, repo, cutoff, cache_prefix):
        if self.use_graphql:
            return self.feature_activity(repo, cutoff, self.raw_dir)
        return feature_activity(self, repo, cutoff, cache_prefix)

    def get(self, url, params, cache_name):
        page = self.request("GET", url, params=params)
        write_json(self.raw_dir / cache_name, page["data"])
        return page["data"], page["next"]

    def reviews(self, items):
        if self.use_graphql:
            return super().reviews(items)
        # GitHub GraphQL requires authentication. Public REST reviews work without it.
        reviews = []
        for item in items:
            number = item["number"]
            url = f"{BASE_URL}/repos/{self.repository_name}/pulls/{number}"
            if "merged_at" not in item["pull_request"]:
                item["pull_request"]["merged_at"] = self.request("GET", url)["data"]["merged_at"]
            for page in self.rest_pages(url + "/reviews", {"per_page": 100}):
                for review in page:
                    user = review.get("user")
                    author = {"databaseId": user["id"], "login": user["login"],
                              "__typename": user["type"]} if user else None
                    reviews.append({"databaseId": review["id"], "state": review["state"],
                                    "submittedAt": review.get("submitted_at"), "author": author,
                                    "pr_number": number})
        return reviews


@contextmanager
def local_database():
    server = ML_DIR.parent / "db" / "local-health.mjs"
    node_path = shutil.which("node")
    if not node_path:
        raise RuntimeError("Node.js is required for the local database")
    node = subprocess.Popen([node_path, str(server)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            text=True, encoding="utf-8")
    try:
        address = node.stdout.readline().strip()
        if not re.fullmatch(r"127\.0\.0\.1:[0-9]+", address):
            raise RuntimeError("Could not start the local database. Run npm ci in db/ and check Node.js.")
        port = int(address.rsplit(":", 1)[1])
        with psycopg.connect(host="127.0.0.1", hostaddr="127.0.0.1", port=port, dbname="postgres", user="postgres",
                             sslmode="disable", gssencmode="disable", connect_timeout=10,
                             prepare_threshold=None) as connection:
            connection.execute("set timezone = 'UTC'")
            yield connection
    finally:
        node.stdin.close()
        try:
            node.wait(timeout=5)
        except subprocess.TimeoutExpired:
            node.kill()
            node.wait()
        node.stdout.close()


def study_measurements(bundle, observed_start):
    repo_id = bundle["repository"]["id"]
    cutoff = bundle["specification"]["cutoff"][:10]
    with local_database() as connection:
        load_repository(connection, bundle)
        connection.execute("select ghph.build_study_features(%s, %s)", (cutoff, [repo_id]))
        features = connection.execute("""
            select metrics from ghph.study_features
            where repo_id = %s and t0 = %s and coverage_complete
        """, (repo_id, cutoff)).fetchone()
        connection.execute("select ghph.build_maintenance_outcomes(%s, %s, %s)",
                           (observed_start, DEFAULT_OUTCOME_MONTHS, [repo_id]))
        counts = connection.execute("""
            select eligible_issues + eligible_prs, neglected_issues + neglected_prs
            from ghph.maintenance_outcomes
            where repo_id = %s and t0 = %s and label_window_months = %s and coverage_complete
        """, (repo_id, observed_start, DEFAULT_OUTCOME_MONTHS)).fetchone()
    return features[0] if features else None, counts


def observed_health(observed_start, cohort_end, cutoff, counts=None, *, reason=None):
    eligible, neglected = counts if counts is not None else (None, None)
    health = {
        "status": "insufficient_evidence", "label": "Insufficient evidence",
        "observed_start": observed_start.date().isoformat(),
        "observed_end_exclusive": cutoff.date().isoformat(),
        "request_cohort_end_exclusive": cohort_end.date().isoformat(),
        "eligible_requests": eligible, "neglected_requests": neglected,
        "neglected_rate": neglected / eligible if eligible else None,
        "minimum_eligible_requests": MIN_REQUESTS, "neglect_threshold_percent": NEGLECT_THRESHOLD_PERCENT,
    }
    if eligible is None:
        health["reason"] = reason or "Complete issue, comment, and review history was unavailable."
    elif eligible < MIN_REQUESTS:
        health["reason"] = reason or f"Found {eligible} eligible requests. At least {MIN_REQUESTS} are required."
    elif 100 * neglected >= NEGLECT_THRESHOLD_PERCENT * eligible:
        health.update(status="neglect_observed", label="Maintenance neglect observed")
    else:
        health.update(status="below_neglect_threshold", label="Below the maintenance-neglect threshold")
    return health


def model_scores(run_dir, report):
    manifest = json.loads((run_dir / "run_manifest.json").read_text(encoding="utf-8"))
    if report["cutoff"] < manifest["t0"]:
        return {"status": "unavailable", "reasons": [
            f"The requested cutoff predates the model's training cutoff ({manifest['t0']})."
        ]}
    trained_on_repo = report["repo_id"] in development_ids(run_dir)
    if report["cutoff"] == manifest["t0"] and trained_on_repo:
        return {"status": "unavailable", "reasons": [
            "This repository was part of the saved run at this cutoff. Only original-cohort "
            "repositories have an out-of-fold score in that run's development results."
        ]}
    threshold = manifest["decision_threshold"]
    estimates = {}
    for name, settings in manifest["models"].items():
        if name == "dummy":
            continue
        features = pd.DataFrame([report["metrics"]], columns=settings["features"], dtype=float)
        model = joblib.load(run_dir / settings["artifact"])
        score = float(positive_scores(model, features)[0])
        estimates[name] = {"score": score, "flagged": score >= threshold}
    return {"status": "exploratory", "scores": estimates, "target": manifest["target_definition"],
            "run_id": manifest["run_id"],
            "training_cutoff": manifest["t0"], "previously_seen_repo": bool(trained_on_repo),
            "decision_threshold": threshold,
            "note": "This ranking score has no established interpretation as a probability of neglect. "
                    "Independent and later-date performance are unverified."}


def check_repository(name, cutoff, snapshot, client, cache_dir, run_dir=None, *, allow_private=False):
    repo = client.repo_metadata(name)
    is_public = not repo.get("private") and repo.get("visibility", "public") == "public"
    if not is_public and not allow_private:
        raise ValueError("Use --allow-private to check a non-public repository you have access to")
    name = repo_name(repo["full_name"])
    client.repository_name = name
    start = add_months(cutoff, -12)
    observed_start = add_months(cutoff, -DEFAULT_OUTCOME_MONTHS)
    cohort_end, _ = outcome_bounds(observed_start, DEFAULT_OUTCOME_MONTHS)
    created = parse_date(repo["created_at"])
    report = {"repository": name, "repo_id": repo["id"], "url": repo["html_url"],
              "language": repo.get("language"), "visibility": repo.get("visibility", "public" if is_public else "private"),
              "current_stars": repo["stargazers_count"],
              "currently_archived": repo["archived"], "default_branch": repo.get("default_branch"),
              "feature_start": start.date().isoformat(), "cutoff": cutoff.date().isoformat(),
              "github_transport": "graphql+rest" if client.use_graphql else "rest"}
    if created >= cohort_end:
        reason = "The repository was created too recently for any requests to qualify for the 90-day follow-up."
        report.update(status="insufficient_history", metrics={}, model={"status": "unavailable"}, reason=reason,
                      health=observed_health(observed_start, cohort_end, cutoff, (0, 0), reason=reason))
        return report
    if not repo.get("default_branch"):
        reason = "The repository has no accessible default branch."
        report.update(status="insufficient_history", metrics={}, model={"status": "unavailable"}, reason=reason,
                      health=observed_health(observed_start, cohort_end, cutoff, reason=reason))
        return report

    cache_prefix = name.replace("/", "__")
    write_json(cache_dir / cache_prefix / "repo.json", repo)
    try:
        activity = client.collect_feature_activity(repo, cutoff, cache_prefix)
    except RuntimeError as error:
        if str(error) != "GitHub returned HTTP 409" or repo.get("size") != 0:
            raise
        activity = {"feature_commit_history_complete": True}
    bundle = collect_repository(client, cache_dir, {
        "feature_start": start.isoformat(), "cutoff": cutoff.isoformat(),
        "outcome_end": cutoff.isoformat(), "snapshot_at": snapshot.isoformat(),
    }, {"repository": name, **activity}, feature_only=True)
    features, counts = study_measurements(bundle, observed_start.date())
    report.update(health=observed_health(observed_start, cohort_end, cutoff, counts),
                  historical_status_method=bundle["historical_status_method"])
    if features is None:
        report.update(status="insufficient_history", metrics={}, model={"status": "unavailable"},
                      reason="Activity metrics and model scores require 12 months of accessible repository history.")
        return report
    report.update(status="measured", metrics=features, model={"status": "not_requested"})
    if run_dir is not None:
        reasons = metadata_reasons(repo, cutoff, original_creation_limit=False)
        if features["human_commits"] < MIN_HUMAN_COMMITS:
            reasons.append(f"Fewer than {MIN_HUMAN_COMMITS} human non-merge commits in the feature window")
        if repo["archived"]:
            reasons.append("The repository is currently archived")
        if reasons:
            report["model"] = {"status": "outside_model_scope", "reasons": reasons}
        else:
            report["model"] = model_scores(run_dir, report)
    return report


def print_report(report):
    print(f"{report['repository']} | Health status: {report['health']['label']}")
    health = report["health"]
    print(f"Observed maintenance window: {health['observed_start']} to {health['observed_end_exclusive']} (exclusive, UTC)")
    if "reason" in health:
        print(health["reason"])
    else:
        print(f"{health['neglected_requests']} of {health['eligible_requests']} eligible requests neglected "
              f"({health['neglected_rate']:.1%}; threshold {health['neglect_threshold_percent']}%).")
    print(f"Language: {report['language'] or 'unknown'} | Current stars: {report['current_stars']:,} | "
          f"Currently archived: {'yes' if report['currently_archived'] else 'no'}")
    if report["status"] != "measured":
        if report["reason"] != health.get("reason"):
            print(report["reason"])
        return
    print(f"\nActivity window: {report['feature_start']} to {report['cutoff']} (exclusive, UTC)")
    for column, label in METRICS.items():
        value = report["metrics"].get(column)
        if value is None:
            shown = "unavailable"
        elif column.endswith(("_share", "_fraction")):
            shown = f"{value:.1%}"
        else:
            shown = f"{value:,.1f}" if column == "days_since_last_commit" else f"{value:,}"
        print(f"{label}: {shown}")
    model = report["model"]
    if model["status"] == "exploratory":
        print(f"\nExploratory neglect scores (flag threshold {model['decision_threshold']:.2f})")
        for name, result in model["scores"].items():
            print(f"{name}: {result['score']:.3f} | {'flagged' if result['flagged'] else 'unflagged'}")
        if model["previously_seen_repo"]:
            print("This repository contributed to model training at an earlier date.")
        print(model["note"])
    elif model["status"] != "not_requested":
        print("\nModel score unavailable. " + " ".join(model["reasons"]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", type=repo_name, help="owner/repo or its https://github.com URL")
    parser.add_argument("--cutoff", type=date.fromisoformat, help="First day of a month in YYYY-MM-DD (UTC)")
    parser.add_argument("--run-dir", type=Path, help="Optional trusted local ML run for exploratory scoring")
    parser.add_argument("--allow-private", action="store_true", help="Include a non-public repo you have permission to read")
    parser.add_argument("--transport", choices=("auto", "graphql", "rest"), default="auto",
                        help="Auto uses GraphQL for metadata, commits, and reviews when a token is available")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    args = parser.parse_args(argv)
    if args.run_dir is not None and not (args.run_dir / "run_manifest.json").is_file():
        parser.error("--run-dir must point to a completed training run containing run_manifest.json")
    snapshot = datetime.now(UTC)
    cutoff_date = args.cutoff or snapshot.date().replace(day=1)
    if cutoff_date.day != 1 or cutoff_date > snapshot.date():
        parser.error("--cutoff must be the first day of a month on or before today (UTC)")
    cutoff = datetime.combine(cutoff_date, datetime.min.time(), UTC)
    try:
        with tempfile.TemporaryDirectory(prefix="ghph-health-") as temporary, redirect_stdout(sys.stderr):
            cache_dir = Path(temporary)
            client = HealthGitHub(github_token(), cache_dir, args.transport)
            with client.session:
                report = check_repository(args.repository, cutoff, snapshot, client, cache_dir, args.run_dir,
                                          allow_private=args.allow_private)
    except (argparse.ArgumentTypeError, RuntimeError, ValueError, OSError, KeyError, psycopg.Error, requests.RequestException) as error:
        parser.exit(1, f"Could not check repository health: {error}\n")
    if args.json:
        print(json.dumps(report, indent=2, allow_nan=False))
    else:
        print_report(report)


if __name__ == "__main__":
    main()
