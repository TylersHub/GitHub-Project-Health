"""Offline tests for the web front end. The health check subprocess is replaced
by a small fake script, so no GitHub access, token or database is needed."""

import json
import re
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from web import app as web

FAKE_REPORT = {
    "repository": "octo/demo", "url": "https://github.com/octo/demo", "language": "Python",
    "current_stars": 1234, "cutoff": "2026-12-01", "status": "measured",
    "health": {"status": "below_neglect_threshold", "label": "Below the maintenance-neglect threshold",
               "eligible_requests": 40, "neglected_requests": 6, "neglected_rate": 0.15,
               "minimum_eligible_requests": 5, "neglect_threshold_percent": 70},
    "metrics": {"issue_no_response_30d_fraction": 0.2, "days_since_last_commit": 3, "human_contributors": 12,
                "human_commits": 300, "open_issues": 25, "top_contributor_share": 0.4, "bf80": 4},
    "model": {"status": "exploratory", "decision_threshold": 0.5, "previously_seen_repo": False,
              "scores": {"model_a": {"score": 0.12, "flagged": False}, "model_b": {"score": 0.61, "flagged": True}}},
}


def wait_for(client, job_id, seconds=20):
    deadline = time.time() + seconds
    while time.time() < deadline:
        job = client.get(f"/api/checks/{job_id}").json()
        if job["status"] in ("done", "failed"):
            return job
        time.sleep(0.05)
    raise AssertionError("check did not finish")


class WebAppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        # A fake training run so the app does not train during tests.
        run = cls.tmp / "outputs" / "fake_run"
        run.mkdir(parents=True)
        (run / "run_manifest.json").write_text("{}", encoding="utf-8")
        (run / "results.csv").write_text(
            "model_id,accuracy,recall,precision,roc_auc,true_positive,false_positive,false_negative\n"
            "dummy,0.98,0,0,0.5,0,0,4\nmodel_a,0.915,0.75,0.158,0.940,3,16,1\n"
            "model_b,0.915,0.75,0.158,0.943,3,16,1\n", encoding="utf-8")
        # A fake ml.health: prints progress to stderr and the report (or a failure) as ml.health would.
        cls.fake = cls.tmp / "fake_health.py"
        cls.fake.write_text(
            "import json, sys\n"
            "repo = sys.argv[3]\n"
            "print('Collecting ' + repo, file=sys.stderr, flush=True)\n"
            "if repo.endswith('/broken'):\n"
            "    print('GitHub returned HTTP 404', file=sys.stderr); sys.exit(1)\n"
            "import pathlib\n"
            "flag = pathlib.Path(sys.argv[1])\n"
            "if repo.endswith('/flaky') and not flag.exists():\n"
            "    flag.write_text('x'); print('GitHub returned HTTP 502', file=sys.stderr); sys.exit(1)\n"
            f"report = json.loads({json.dumps(json.dumps(FAKE_REPORT))}); report['repository'] = repo\n"
            "print(json.dumps(report))\n", encoding="utf-8")
        cls.patches = [mock.patch.object(web, "OUTPUTS", cls.tmp / "outputs"),
                       mock.patch.dict(os.environ, {"GHPH_RETRY_DELAY": "0"})]
        for p in cls.patches:
            p.start()
        real_popen = web.subprocess.Popen

        def fake_popen(command, **kwargs):
            # command = [python, "-m", "ml.health", repo, "--json", "--run-dir", dir]
            return real_popen([sys.executable, str(cls.fake), str(cls.tmp / "flaky.flag"), "x", command[3]], **kwargs)
        cls.popen_patch = mock.patch.object(web.subprocess, "Popen", side_effect=fake_popen)
        cls.popen_patch.start()
        cls.client = TestClient(web.app)

    @classmethod
    def tearDownClass(cls):
        cls.popen_patch.stop()
        for p in cls.patches:
            p.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        web._jobs.clear()
        web._order.clear()

    def test_home_page_and_health(self):
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("<title>GitHub Project Health</title>", page.text)
        bundle = re.search(r'src="(/assets/[^"]+\.js)"', page.text)
        if bundle:  # the React build is present: its script must be served too
            self.assertEqual(self.client.get(bundle.group(1)).status_code, 200)
        self.assertEqual(self.client.get("/api/health").json()["trained_run"], "fake_run")

    def test_study_lists_250_repositories_and_model_results(self):
        data = self.client.get("/api/study").json()
        self.assertEqual(len(data["repositories"]), 250)
        self.assertEqual(sum(r["neglected"] for r in data["repositories"]) > 0, True)
        self.assertEqual(data["models"]["model_a"]["roc_auc"], "0.940")

    def test_check_runs_and_returns_the_report(self):
        started = self.client.post("/api/checks", json={"repository": "https://github.com/Octo/Demo"})
        self.assertEqual(started.status_code, 202)
        self.assertEqual(started.json()["repository"], "Octo/Demo")
        job = wait_for(self.client, started.json()["id"])
        self.assertEqual(job["status"], "done", job.get("error"))
        self.assertEqual(job["result"]["model"]["scores"]["model_b"]["flagged"], True)
        self.assertEqual(job["result"]["repository"], "Octo/Demo")

    def test_failed_check_reports_the_reason(self):
        job = wait_for(self.client, self.client.post("/api/checks", json={"repository": "octo/broken"}).json()["id"])
        self.assertEqual(job["status"], "failed")
        self.assertIn("HTTP 404", job["error"])

    def test_temporary_failure_is_retried_once(self):
        job = wait_for(self.client, self.client.post("/api/checks", json={"repository": "octo/flaky"}).json()["id"])
        self.assertEqual(job["status"], "done", job.get("error"))

    def test_streaming_check_returns_progress_then_result(self):
        with self.client.stream("POST", "/api/check", json={"repository": "octo/demo"}) as response:
            self.assertEqual(response.status_code, 200)
            events = [json.loads(line) for line in response.iter_lines() if line]
        self.assertEqual(events[0]["type"], "progress")
        self.assertEqual(events[-1]["type"], "result")
        self.assertEqual(events[-1]["report"]["model"]["scores"]["model_a"]["score"], 0.12)

    def test_streaming_check_reports_failures(self):
        with self.client.stream("POST", "/api/check", json={"repository": "octo/broken"}) as response:
            events = [json.loads(line) for line in response.iter_lines() if line]
        self.assertEqual(events[-1]["type"], "error")
        self.assertIn("HTTP 404", events[-1]["message"])

    def test_rejects_bad_repository_names(self):
        for bad in ("", "not a repo", "octo/../etc", "http://github.com/a/b", "a/b; rm -rf /"):
            response = self.client.post("/api/checks", json={"repository": bad})
            self.assertEqual(response.status_code, 422, bad)

    def test_unknown_check_is_404(self):
        self.assertEqual(self.client.get("/api/checks/nope").status_code, 404)

    def test_same_repository_is_not_started_twice(self):
        web._jobs["x"] = {"id": "x", "repository": "octo/demo", "status": "running", "started": time.time(),
                          "log": [], "finished": None}
        web._order.append("x")
        response = self.client.post("/api/checks", json={"repository": "OCTO/demo"})
        self.assertEqual(response.json()["id"], "x")


if __name__ == "__main__":
    unittest.main()
