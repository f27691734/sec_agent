"""Offline checks and synthetic acceptance test inside the packaged Web container."""
import http.client
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from zipfile import ZipFile

from backend import main, review, skill

AGENT = review.RUNTIME == "codeagent"
if AGENT and not shutil.which("node"):
    for folder in ("bin", "node/bin", "."):
        location = Path("/home/runner/codeagentcli") / folder
        if (location / "node").is_file():
            os.environ["PATH"] = str(location) + os.pathsep + os.environ["PATH"]
            break


def check_modes(health):
    modes = ["audit", "threat"] + (["codeagent"] if AGENT else [])
    if health["modes"] != modes or health["audit_execution"] != "manual":
        raise SystemExit("Unexpected deployment profile")
    if len(health["phases"]) != 6:
        raise SystemExit("Expected six phases")


def offline():
    if sys.version_info[:2] != (3, 12) or os.geteuid() == 0:
        raise SystemExit("Expected non-root Python 3.12")
    if not (main.WEB / "index.html").is_file():
        raise SystemExit("Missing web build")
    check_modes(main.health())
    if AGENT:
        review.check_runtime()
        if not shutil.which("node") or int(subprocess.check_output(["node", "-p", "process.versions.node.split('.')[0]"])) < 22:
            raise SystemExit("Node.js 22+ required for the planner")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            source.mkdir()
            (source / "sample.py").write_text("LABEL = 1\n")
            snapshot = skill.install_skill(root / "agent")
            if len(review.source_units(skill.plan_units(source, snapshot, skill.load_controls()))) != 1:
                raise SystemExit("Unexpected planner response")
        print(json.dumps({"planner": skill.REVISION}))
    print(json.dumps({"python": sys.version.split()[0], "modes": main.health()["modes"]}))


def api(path, content=None, method="GET"):
    conn = http.client.HTTPConnection("127.0.0.1", 8765, timeout=8)
    try:
        conn.request(method, path, content, {"Content-Type": "application/octet-stream"})
        response = conn.getresponse()
        if response.status not in (200, 201, 202, 204):
            raise SystemExit(f"Web HTTP {response.status}")
        if response.status != 204:
            return json.loads(response.read())
    finally:
        conn.close()


def status():
    reason = "web_unavailable"
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        try:
            health = api("/api/health")
            check_modes(health)
            if AGENT and not health["codeagent"]["ready"]:
                reason = health["codeagent"]["reason"]
                time.sleep(1)
                continue
            print(json.dumps(health, ensure_ascii=False))
            return
        except (OSError, http.client.HTTPException):
            time.sleep(1)
    raise SystemExit(reason)


def verify_agent():
    if not AGENT:
        raise SystemExit("CodeAgent is disabled")
    status()
    data = io.BytesIO()
    with ZipFile(data, "w") as package:
        package.writestr("sample.py", "def square(value):\n    return value * value\n")
    job = api("/api/audits?filename=synthetic.zip&mode=codeagent", data.getvalue(), "POST")
    path = "/api/audits/" + job["id"]
    deadline = time.monotonic() + 930
    while time.monotonic() < deadline:
        job = api(path)
        if job["status"] == "failed":
            api(path, method="DELETE")
            raise SystemExit(job["error"])
        if job["status"] in ("completed", "partial"):
            report = api(path + "/report?format=json")["report"]
            calls = report["units"][0].get("calls", [])
            print(json.dumps({"job": job["id"], "status": job["status"], "model": report["model"], "calls": calls}))
            api(path, method="DELETE")
            if not calls or report.get("runtime") != "codeagent" or job["status"] != "completed":
                raise SystemExit("Incomplete CodeAgent check")
            return
        time.sleep(2)
    raise SystemExit("CodeAgent check timed out")


def verify():
    status()
    data = io.BytesIO()
    with ZipFile(data, "w") as package:
        package.writestr("README.md", "# Synthetic example")
    for mode, expected in (("audit", "waiting"), ("threat", "draft")):
        job = api(f"/api/audits?filename=synthetic.zip&mode={mode}", data.getvalue(), "POST")
        path = "/api/audits/" + job["id"]
        try:
            saved = api(path)
            if saved["mode"] != mode or saved["status"] != expected:
                raise SystemExit(f"Unexpected {mode} task")
            if mode == "threat" and not saved["report"]["content"]:
                raise SystemExit("Empty model draft")
            print(json.dumps({"mode": mode, "status": saved["status"]}))
        finally:
            api(path, method="DELETE")


if __name__ == "__main__":
    action = sys.argv[1]
    if action == "serve":
        import uvicorn
        uvicorn.run(main.app, host="0.0.0.0", port=8765, access_log=False)
    else:
        {"check": offline, "status": status, "verify": verify, "verify-agent": verify_agent}[action]()
