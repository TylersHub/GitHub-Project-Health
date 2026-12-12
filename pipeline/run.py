"""Run the GitHub Project Health pipeline end to end with one command.

Each stage calls the existing script for that step, in order, and stops at the
first failure. Every run writes a manifest (stages, commands, timings, git
commit, outputs) under pipeline/runs/ so the run can be checked later.

Stages, in pipeline order:

  tests    run the unit test suites first (fail fast)      unittest and node --test
  screen   find eligible repositories                     test/github-extract.py
  collect  download study data from GitHub                test/github_pipeline.py --collect-only
  load     load collected data into the warehouse         test/github_pipeline.py --load-only
  clean    persist a versioned cleaned dataset            test/github_cleaning.py
  train    train the dummy, Model A and Model B           ml/train.py
  abtest   bootstrap test of Model B against Model A     ml/ab_test.py
  health   score every repository in the watchlist        ml/health.py

Examples (from the repository root):

  # Offline: explicitly use the historical CSV fixture. No secrets needed.
  python -m pipeline.run --stages train,abtest --source csv

  # Weekly health check of the watchlist (needs GITHUB_TOKEN for busy repositories).
  python -m pipeline.run --stages train,health

  # Put one new repository through the pipeline and score it.
  python -m pipeline.run --stages train,health --repo pallets/itsdangerous

  # Full rebuild from saved GitHub caches, without calling GitHub (needs GHPH_DATABASE_URL).
  python -m pipeline.run --stages load,clean,train,abtest \\
      --screening-dir data/raw/screening/20261206T000613958311Z \\
      --screening-dir data/raw/screening/enrichment_70
"""

import argparse
import csv
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STAGES = ("tests", "screen", "collect", "load", "clean", "train", "abtest", "health")
NEEDS_SCREENING_DIR = {"collect", "load", "clean"}
DEFAULT_DATA_DIR = ROOT / "analyst_cleaned_250"
DEFAULT_WATCHLIST = ROOT / "pipeline" / "watchlist.txt"


class StageError(RuntimeError):
    pass


def parse_stages(text):
    names = [part.strip().lower() for part in text.split(",") if part.strip()]
    if names == ["all"]:
        return [s for s in STAGES if s != "screen"]
    unknown = [n for n in names if n not in STAGES]
    if unknown:
        raise argparse.ArgumentTypeError(f"unknown stage(s): {', '.join(unknown)}; choose from {', '.join(STAGES)}")
    if len(set(names)) != len(names):
        raise argparse.ArgumentTypeError("a stage is listed twice")
    return sorted(names, key=STAGES.index)


def read_watchlist(path):
    repos = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            repos.append(line)
    if not repos:
        raise StageError(f"watchlist {path} lists no repositories")
    return repos


def last_line(path):
    """Last non-empty line of a log file, which carries the reason a step failed."""
    try:
        lines = [l.strip() for l in Path(path).read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]
    except OSError:
        return ""
    return lines[-1][:300] if lines else ""


def git_commit():
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                              text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def newest_run_dir(output_dir, before):
    created = [p for p in Path(output_dir).iterdir() if p.is_dir() and p.name not in before
               and (p / "run_manifest.json").exists()]
    if len(created) != 1:
        raise StageError(f"expected one new training run in {output_dir}, found {len(created)}")
    return created[0]


def summarize_health(report):
    model = report.get("model", {})
    scores = model.get("scores", {}) if model.get("status") == "exploratory" else {}
    health = report.get("health", {})
    return {
        "repository": report.get("repository"),
        "health_status": health.get("status"),
        "health_label": health.get("label"),
        "measurement_status": report.get("status"),
        "model_status": model.get("status"),
        "model_a_score": scores.get("model_a", {}).get("score"),
        "model_a_flagged": scores.get("model_a", {}).get("flagged"),
        "model_b_score": scores.get("model_b", {}).get("score"),
        "model_b_flagged": scores.get("model_b", {}).get("flagged"),
    }


def flatten_metrics(report):
    """One row per repository for Tableau: health, scores and every measured feature."""
    row = summarize_health(report)
    health = report.get("health", {})
    for key, value in health.items():
        if key not in ("status", "label") and (value is None or isinstance(value, (int, float, str, bool))):
            row[f"health_{key}"] = value
    for key, value in (report.get("metrics") or {}).items():
        if isinstance(value, (int, float, str, bool)) or value is None:
            row[key] = value
    return row


def comparison_rows(new_rows, data_dir, train_run_dir):
    """New repositories next to the 250 study repositories, in one table for Tableau.

    Study rows carry their label and, when a training run is given, their
    development (out-of-fold) scores, so new and study scores sit on one scale.
    """
    study_path = Path(data_dir) / "ghph_cleaned.csv"
    with open(study_path, encoding="utf-8") as handle:
        study = list(csv.DictReader(handle))
    skip = {"repo_id", "full_name", "t0", "feature_window_months", "label_window_months", "maintenance_neglected"}
    features = [c for c in study[0] if c not in skip]
    scores = {}
    if train_run_dir and (Path(train_run_dir) / "predictions.csv").exists():
        with open(Path(train_run_dir) / "predictions.csv", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                scores.setdefault(row["repo_id"], {})[row["model_id"]] = row["score_class_1"]
    rows = []
    for row in study:
        repo_scores = scores.get(row["repo_id"], {})
        rows.append({"group": "Study repositories (250)", "repository": row["full_name"],
                     "neglect": "Neglected" if row["maintenance_neglected"] == "1" else "Not neglected",
                     "model_a_score": repo_scores.get("model_a", ""), "model_b_score": repo_scores.get("model_b", ""),
                     **{f: row[f] for f in features}})
    labels = {"neglect_observed": "Neglected", "below_neglect_threshold": "Not neglected"}
    for row in new_rows:
        rows.append({"group": "New repository", "repository": row["repository"],
                     "neglect": labels.get(row["health_status"], "Insufficient evidence"),
                     "model_a_score": row.get("model_a_score"), "model_b_score": row.get("model_b_score"),
                     **{f: row.get(f) for f in features}})
    return rows


def write_csv(path, rows):
    fields = []
    for row in rows:
        fields += [key for key in row if key not in fields]
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


class Runner:
    def __init__(self, args, run_root):
        self.args = args
        self.run_root = run_root
        self.python = sys.executable
        self.records = []
        self.train_run_dir = Path(args.run_dir) if args.run_dir else None
        self.data_dir = Path(args.data_dir) if args.data_dir is not None else DEFAULT_DATA_DIR
        self.dataset_id = args.dataset_id

    def call(self, command, *, stdout_path=None, cwd=ROOT, attempts=1):
        printable = " ".join(str(part) for part in command)
        print(f"  $ {printable}", flush=True)
        if self.args.dry_run:
            return printable
        for attempt in range(1, attempts + 1):
            if stdout_path:
                log_path = Path(stdout_path).with_suffix(".log")
                with open(stdout_path, "w", encoding="utf-8") as out, open(log_path, "w", encoding="utf-8") as log:
                    result = subprocess.run(command, cwd=cwd, stdout=out, stderr=log)
                reason = last_line(log_path)
            else:
                result, reason = subprocess.run(command, cwd=cwd), ""
            if result.returncode == 0:
                return printable
            if attempt < attempts:
                print(f"  attempt {attempt} failed ({reason or 'no message'}); retrying in 20s", flush=True)
                time.sleep(20)
        detail = f" ({reason})" if reason else ""
        raise StageError(f"command exited with code {result.returncode}{detail}: {printable}")

    def screening_dirs(self, stage):
        if not self.args.screening_dir:
            raise StageError(f"stage '{stage}' needs at least one --screening-dir")
        return [Path(d) for d in self.args.screening_dir]

    # Stages -----------------------------------------------------------------

    def stage_screen(self):
        command = [self.python, "test/github-extract.py"]
        if self.args.screen_target:
            command += ["--target", str(self.args.screen_target), "--limit", str(self.args.screen_limit)]
        return [self.call(command)], {}

    def stage_collect(self):
        return [self.call([self.python, "test/github_pipeline.py", "--screening-dir", str(d), "--collect-only"])
                for d in self.screening_dirs("collect")], {}

    def stage_load(self):
        return [self.call([self.python, "test/github_pipeline.py", "--screening-dir", str(d), "--load-only"])
                for d in self.screening_dirs("load")], {}

    def stage_clean(self):
        output = self.run_root / "cleaned"
        command = [self.python, "test/github_cleaning.py", "--threshold-percent", str(self.args.threshold_percent)]
        if self.args.source == "csv":
            command += ["--output", str(output), "--csv-only"]
        else:
            command += ["--dataset-output", str(self.run_root / "dataset.json")]
        for d in self.screening_dirs("clean"):
            command += ["--screening-dir", str(d)]
        commands = [self.call(command)]
        self.data_dir = output
        if self.args.source == "supabase" and not self.args.dry_run:
            self.dataset_id = json.loads((self.run_root / "dataset.json").read_text(encoding="utf-8"))["dataset_id"]
        return commands, {"dataset_id": self.dataset_id} if self.args.source == "supabase" else {
            "cleaned_data_dir": str(output)}

    def stage_train(self):
        output_dir = Path(self.args.output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        before = {p.name for p in output_dir.iterdir()}
        command = [self.python, "-m", "ml.train", "--source", self.args.source,
                   "--output-dir", str(output_dir)]
        if self.args.source == "csv":
            command += ["--data-dir", str(self.data_dir)]
        elif self.dataset_id:
            command += ["--dataset-id", self.dataset_id]
        commands = [self.call(command)]
        if self.args.dry_run:
            return commands, {}
        self.train_run_dir = newest_run_dir(output_dir, before)
        manifest = json.loads((self.train_run_dir / "run_manifest.json").read_text(encoding="utf-8"))
        self.dataset_id = manifest.get("dataset_id")
        results = manifest["development_diagnostics_at_threshold"]
        return commands, {"training_run": str(self.train_run_dir), "results": results}

    def stage_abtest(self):
        command = [self.python, "-m", "ml.ab_test", "--source", self.args.source]
        if self.args.source == "csv":
            command += ["--labels", str(self.data_dir / "labels.csv")]
            if self.train_run_dir:
                command += ["--predictions", str(self.train_run_dir / "predictions.csv")]
        elif self.train_run_dir:
            command += ["--run-id", self.train_run_dir.name]
        log = self.run_root / "ab_test.txt"
        return [self.call(command, stdout_path=log)], {"report": str(log)}

    def stage_health(self):
        repos = self.args.repo or read_watchlist(self.args.watchlist)
        out_dir = self.run_root / "health"
        out_dir.mkdir(parents=True, exist_ok=True)
        commands, rows, metric_rows, reports, failures = [], [], [], [], []
        for repo in repos:
            target = out_dir / (repo.replace("/", "__") + ".json")
            command = [self.python, "-m", "ml.health", repo, "--json"]
            if self.args.cutoff:
                command += ["--cutoff", self.args.cutoff]
            if self.train_run_dir:
                command += ["--run-dir", str(self.train_run_dir)]
            try:
                commands.append(self.call(command, stdout_path=target, attempts=2))
            except StageError as error:
                failures.append({"repository": repo, "error": str(error)})
                continue
            if not self.args.dry_run:
                report = json.loads(target.read_text(encoding="utf-8"))
                reports.append(report)
                rows.append(summarize_health(report))
                metric_rows.append(flatten_metrics(report))
        summary = out_dir / ("summary.csv" if self.args.source == "csv" else "summary.json")
        outputs = {}
        if rows:
            if self.args.source == "csv":
                write_csv(summary, rows)
                write_csv(out_dir / "metrics.csv", metric_rows)
                compare = out_dir / "tableau_compare.csv"
                write_csv(compare, comparison_rows(metric_rows, self.data_dir, self.train_run_dir))
                outputs = {"metrics": str(out_dir / "metrics.csv"), "tableau": str(compare)}
            else:
                from ml.warehouse import publish_health
                try:
                    publish_health(self.run_root.name, reports)
                except (RuntimeError, ValueError) as error:
                    raise StageError(str(error)) from None
                summary.write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
                outputs = {"tableau_sql": str(ROOT / "db" / "tableau" / "health_compare.sql")}
        if failures and not rows and not self.args.dry_run:
            raise StageError(f"every watchlist repository failed: {failures}")
        return commands, {"summary": str(summary) if rows else None, **outputs,
                          "checked": len(rows), "failed": failures}

    def stage_tests(self):
        commands = [
            self.call([self.python, "-m", "unittest", "discover", "-s", "test", "-p", "test_*.py"]),
            self.call([self.python, "-m", "unittest", "ml.test_train", "ml.test_health",
                       "ml.test_warehouse", "pipeline.test_run", "web.test_app"]),
        ]
        if (ROOT / "db" / "node_modules").exists() or self.args.dry_run:
            npm = "npm.cmd" if os.name == "nt" else "npm"
            commands.append(self.call([npm, "test", "--silent"], cwd=ROOT / "db"))
        else:
            print("  (skipping database tests: run 'npm ci' in db/ first)", flush=True)
        return commands, {}

    # Driver -----------------------------------------------------------------

    def run(self, stages):
        failed = None
        for stage in stages:
            print(f"\n== {stage}", flush=True)
            started = time.monotonic()
            record = {"stage": stage, "status": "ok"}
            try:
                record["commands"], record["outputs"] = getattr(self, f"stage_{stage}")()
            except StageError as error:
                record.update(status="failed", error=str(error))
                failed = stage
            record["seconds"] = round(time.monotonic() - started, 1)
            self.records.append(record)
            print(f"   {stage}: {record['status']} in {record['seconds']}s", flush=True)
            if failed:
                break
        return failed


def markdown_summary(manifest, run_root):
    """A short Markdown report for the GitHub Actions run page."""
    lines = [f"## Pipeline run {manifest['run']}: {manifest['status']}", "",
             "| Stage | Status | Seconds |", "| --- | --- | --- |"]
    lines += [f"| {s['stage']} | {s['status']} | {s['seconds']} |" for s in manifest["stages"]]
    ab_test = run_root / "ab_test.txt"
    if ab_test.exists():
        lines += ["", "### Model A vs Model B", "", "```", ab_test.read_text(encoding="utf-8").strip(), "```"]
    summary = run_root / "health" / "summary.csv"
    summary_json = run_root / "health" / "summary.json"
    if summary.exists() or summary_json.exists():
        if summary_json.exists():
            rows = json.loads(summary_json.read_text(encoding="utf-8"))
        else:
            with open(summary, encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
        lines += ["", "### Watchlist health", "",
                  "| Repository | Health | Model A score | Model B score |", "| --- | --- | --- | --- |"]
        for row in rows:
            fmt = lambda v: "n/a" if v is None or v == "" else f"{float(v):.2f}"
            lines.append(f"| {row['repository']} | {row['health_label']} | {fmt(row['model_a_score'])} "
                         f"| {fmt(row['model_b_score'])} |")
    return "\n".join(lines) + "\n"


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--stages", type=parse_stages, default=parse_stages("train,abtest"),
                        help="Comma-separated stages, or 'all' (every stage except screen). Default: train,abtest")
    parser.add_argument("--screening-dir", action="append", default=[],
                        help="Saved screening run directory; repeat for the original and enrichment runs")
    parser.add_argument("--data-dir", help="Cleaned export for --source csv (default: analyst_cleaned_250)")
    parser.add_argument("--source", choices=("supabase", "csv"), default="supabase",
                        help="Supabase by default; csv is an explicit offline compatibility mode")
    parser.add_argument("--dataset-id", help="Pinned warehouse training dataset")
    parser.add_argument("--output-dir", default=str(ROOT / "ml" / "outputs"), help="Parent folder for training runs")
    parser.add_argument("--run-dir", help="Existing trusted training run to score with, when 'train' is not run")
    parser.add_argument("--repo", action="append", default=[],
                        help="Repository for the health stage (owner/repo or URL); repeat it. Overrides the watchlist")
    parser.add_argument("--watchlist", default=str(DEFAULT_WATCHLIST), help="Repositories for the health stage")
    parser.add_argument("--cutoff", help="Health check cutoff, first day of a month (default: current month)")
    parser.add_argument("--threshold-percent", type=int, default=70, help="Neglect threshold for the clean stage")
    parser.add_argument("--screen-target", type=int, help="Eligible repositories to find in the screen stage")
    parser.add_argument("--screen-limit", type=int, default=1000, help="Candidate budget for the screen stage")
    parser.add_argument("--runs-dir", default=str(ROOT / "pipeline" / "runs"), help="Where run manifests are written")
    parser.add_argument("--dry-run", action="store_true", help="Print the commands without running them")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.data_dir is not None and args.source != "csv":
        raise SystemExit("--data-dir requires --source csv")
    if args.source == "csv" and args.dataset_id:
        raise SystemExit("--dataset-id requires --source supabase")
    started = datetime.now(timezone.utc)
    run_root = Path(args.runs_dir) / started.strftime("%Y%m%dT%H%M%SZ")
    run_root.mkdir(parents=True, exist_ok=False)
    runner = Runner(args, run_root)
    print(f"Pipeline run {run_root.name}: {', '.join(args.stages)}", flush=True)
    failed = runner.run(args.stages)
    manifest = {
        "run": run_root.name,
        "started_utc": started.isoformat(),
        "finished_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": git_commit(),
        "stages_requested": args.stages,
        "dry_run": args.dry_run,
        "status": "failed" if failed else "ok",
        "failed_stage": failed,
        "stages": runner.records,
    }
    (run_root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as handle:
            handle.write(markdown_summary(manifest, run_root))
    print(f"\nRun {manifest['status']}. Manifest: {run_root / 'manifest.json'}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
