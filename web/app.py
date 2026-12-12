"""Web front end for GitHub Project Health.

Type a public GitHub repository and the page runs the same health check as
``python -m ml.health``: it downloads that repository's history, builds the
study features with the warehouse SQL in a local database, and scores it with
the trained Model A and Model B. The page also shows where the repository sits
among the 250 study repositories.

Run it in Docker (see docs/web.md):

    docker compose up -d web
    open http://localhost:8000
"""

import csv
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, field_validator

ROOT = Path(__file__).resolve().parents[1]
DIST = Path(__file__).resolve().parent / "frontend" / "dist"
STATIC = DIST if (DIST / "index.html").exists() else Path(__file__).resolve().parent / "static"
OUTPUTS = Path(os.environ.get("GHPH_ML_OUTPUTS", ROOT / "ml" / "outputs"))
STUDY_CSV = ROOT / "analyst_cleaned_250" / "ghph_cleaned.csv"
CHECK_TIMEOUT_SECONDS = int(os.environ.get("GHPH_CHECK_TIMEOUT", 1800))
MAX_RUNNING = 2
MAX_KEPT = 50

sys.path.insert(0, str(ROOT))
from ml.health import REPO_NAME, repo_name  # noqa: E402  (validation shared with the CLI)

app = FastAPI(title="GitHub Project Health", docs_url="/api/docs", redoc_url=None)
_jobs = {}
_order = deque()
_lock = threading.Lock()
_train_lock = threading.Lock()


# Training run ------------------------------------------------------------------

def latest_run_dir():
    """Newest complete training run under ml/outputs, or None."""
    if not OUTPUTS.exists():
        return None
    runs = [p for p in OUTPUTS.iterdir() if (p / "run_manifest.json").exists() and (p / "results.csv").exists()]
    return max(runs, key=lambda p: p.stat().st_mtime) if runs else None


def ensure_run_dir():
    """Use the newest training run, training one first if none exists (about a second)."""
    with _train_lock:
        run = latest_run_dir()
        if run is None:
            OUTPUTS.mkdir(parents=True, exist_ok=True)
            subprocess.run([sys.executable, "ml/train.py", "--output-dir", str(OUTPUTS)],
                           cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
            run = latest_run_dir()
        return run


def read_results(run):
    with open(run / "results.csv", encoding="utf-8") as handle:
        rows = {row["model_id"]: row for row in csv.DictReader(handle)}
    keep = ("accuracy", "recall", "precision", "roc_auc", "true_positive", "false_positive", "false_negative")
    return {name: {k: row.get(k) for k in keep} for name, row in rows.items()}


# Health check jobs -------------------------------------------------------------

class CheckRequest(BaseModel):
    repository: str

    @field_validator("repository")
    @classmethod
    def valid_repository(cls, value):
        try:
            return repo_name(value.strip())
        except Exception as error:  # argparse.ArgumentTypeError or ValueError
            raise ValueError("Enter a public repository as owner/repo, for example pallets/flask.") from error


PERMANENT_ERRORS = ("HTTP 404", "HTTP 401", "HTTP 403", "private", "not found", "Use owner/repo", "rate limit")


def _run_check(job_ref, repository, run_dir):
    """Run the check, retrying once after a temporary failure (GitHub hiccup, network blip)."""
    job = job_ref if isinstance(job_ref, dict) else _jobs[job_ref]
    _attempt(job, repository, run_dir)
    if job["status"] == "failed" and not any(m.lower() in (job["error"] or "").lower() for m in PERMANENT_ERRORS):
        job["progress"] = f"First attempt failed ({job['error']}). Retrying once."
        job.update(status="running", error=None, finished=None)
        time.sleep(float(os.environ.get("GHPH_RETRY_DELAY", 15)))
        _attempt(job, repository, run_dir)


def _attempt(job, repository, run_dir):
    job["status"] = "running"
    command = [sys.executable, "-m", "ml.health", repository, "--json", "--run-dir", str(run_dir)]
    job.setdefault("log", deque(maxlen=40))
    try:
        process = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        job["pid"] = process.pid

        def follow_progress():
            for line in process.stderr:
                line = line.strip()
                if line:
                    job["progress"] = line[:200]
                    job["log"].append(line[:300])

        reader = threading.Thread(target=follow_progress, daemon=True)
        reader.start()
        timed_out = threading.Event()
        timer = threading.Timer(CHECK_TIMEOUT_SECONDS, lambda: (timed_out.set(), process.kill()))
        timer.start()
        stdout = process.stdout.read()
        process.wait()
        timer.cancel()
        reader.join(timeout=5)
        if timed_out.is_set():
            raise subprocess.TimeoutExpired(command, CHECK_TIMEOUT_SECONDS)
        if process.returncode != 0:
            last = next((l for l in reversed(job["log"]) if l), "The health check stopped without a message.")
            raise RuntimeError(last)
        job["result"] = json.loads(stdout)
        job["status"] = "done"
    except subprocess.TimeoutExpired:
        job.update(status="failed", error=f"The check took longer than {CHECK_TIMEOUT_SECONDS // 60} minutes.")
    except Exception as error:  # reported to the page, never raised
        job.update(status="failed", error=str(error)[:400])
    finally:
        job["finished"] = time.time()


def _public(job):
    return {key: job.get(key) for key in
            ("id", "repository", "status", "progress", "error", "result", "started", "finished")} | {
        "elapsed_seconds": round((job.get("finished") or time.time()) - job["started"], 1)}


@app.post("/api/checks", status_code=202)
def start_check(request: CheckRequest):
    repository = request.repository
    with _lock:
        for job in _jobs.values():
            if job["repository"].lower() == repository.lower() and job["status"] in ("queued", "running"):
                return _public(job)
        if sum(j["status"] in ("queued", "running") for j in _jobs.values()) >= MAX_RUNNING:
            raise HTTPException(429, "Two checks are already running. Try again when one finishes.")
        job_id = uuid.uuid4().hex[:12]
        _jobs[job_id] = {"id": job_id, "repository": repository, "status": "queued", "progress": None,
                         "error": None, "result": None, "started": time.time(), "finished": None,
                         "log": deque(maxlen=40)}
        _order.append(job_id)
        while len(_order) > MAX_KEPT:
            _jobs.pop(_order.popleft(), None)
    try:
        run_dir = ensure_run_dir()
    except Exception as error:
        _jobs[job_id].update(status="failed", error=f"Could not train the models: {error}", finished=time.time())
        return _public(_jobs[job_id])
    threading.Thread(target=_run_check, args=(job_id, repository, run_dir), daemon=True).start()
    return _public(_jobs[job_id])


_running = threading.BoundedSemaphore(MAX_RUNNING)


@app.post("/api/check")
def stream_check(request: CheckRequest):
    """Run one check and stream its progress and result as JSON lines, in a single request.

    Works on hosts that keep nothing between requests (Vercel containers). Each line is one
    object: {"type": "progress", "text": ...}, then {"type": "result", "report": ...} or
    {"type": "error", "message": ...}. A heartbeat line every 10 seconds keeps the connection open.
    """
    repository = request.repository
    if not _running.acquire(blocking=False):
        raise HTTPException(429, "Two checks are already running. Try again when one finishes.")
    try:
        run_dir = ensure_run_dir()
    except Exception as error:
        _running.release()
        raise HTTPException(500, f"Could not load the trained models: {error}") from error

    def events():
        try:
            job = {"id": "stream", "repository": repository, "status": "queued", "progress": None, "error": None,
                   "result": None, "started": time.time(), "finished": None, "log": deque(maxlen=40)}
            worker = threading.Thread(target=_run_check, args=(job, repository, run_dir), daemon=True)
            worker.start()
            sent, last_beat = None, time.time()
            yield json.dumps({"type": "progress", "text": f"Started checking {repository}"}) + "\n"
            while worker.is_alive():
                worker.join(timeout=1)
                if job.get("progress") and job["progress"] != sent:
                    sent = job["progress"]
                    yield json.dumps({"type": "progress", "text": sent}) + "\n"
                    last_beat = time.time()
                elif time.time() - last_beat > 10:
                    yield json.dumps({"type": "heartbeat", "elapsed": round(time.time() - job["started"])}) + "\n"
                    last_beat = time.time()
            if job["status"] == "done":
                yield json.dumps({"type": "result", "report": job["result"]}) + "\n"
            else:
                yield json.dumps({"type": "error", "message": job.get("error") or "The check stopped without a message."}) + "\n"
        finally:
            _running.release()

    return StreamingResponse(events(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/checks/{job_id}")
def get_check(job_id: str):
    job = _jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "No check with that id. Checks are kept until the server restarts.")
    return _public(job)


@app.get("/api/checks")
def recent_checks():
    return [_public(_jobs[j]) | {"result": None} for j in reversed(_order) if j in _jobs][:10]


# Study context -----------------------------------------------------------------

@app.get("/api/study")
def study():
    """The 250 study repositories (for the comparison strip) and the model results."""
    with open(STUDY_CSV, encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    def num(value):
        return float(value) if value not in ("", None) else None
    repos = [{"repository": r["full_name"], "neglected": r["maintenance_neglected"] == "1",
              "unanswered": num(r["issue_no_response_30d_fraction"]),
              "days_since_last_commit": num(r["days_since_last_commit"]),
              "human_contributors": num(r["human_contributors"]), "human_commits": num(r["human_commits"]),
              "open_issues": num(r["open_issues"]), "bf80": num(r["bf80"]),
              "top_contributor_share": num(r["top_contributor_share"])} for r in rows]
    run = latest_run_dir()
    if run and (run / "predictions.csv").exists():
        scores = {}
        with open(run / "predictions.csv", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                scores.setdefault(row["repo_id"], {})[row["model_id"]] = float(row["score_class_1"])
        for repo, row in zip(repos, rows):
            repo["model_a"] = scores.get(row["repo_id"], {}).get("model_a")
            repo["model_b"] = scores.get(row["repo_id"], {}).get("model_b")
            repo["in_development_set"] = row["repo_id"] in scores
    return {"repositories": repos,
            "models": read_results(run) if run else None,
            "training_run": run.name if run else None}


@app.get("/api/health")
def health():
    return {"ok": True, "trained_run": (latest_run_dir() or Path("")).name or None,
            "github_token": bool(os.environ.get("GITHUB_TOKEN"))}


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


if (STATIC / "assets").exists():
    app.mount("/assets", StaticFiles(directory=STATIC / "assets"), name="assets")
