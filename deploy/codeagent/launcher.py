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

if review.RUNTIME != "codeagent" or review.WORKFLOW_MODE not in {"controls", "standards"}:
    raise SystemExit("This package requires CodeAgent text mode.")
for relative in ("bin", "node/bin", "."):
    folder = Path("/home/runner/codeagentcli") / relative
    if not shutil.which("node") and (folder / "node").is_file():
        os.environ["PATH"] = str(folder) + os.pathsep + os.environ["PATH"]


def offline():
    if sys.version_info[:2] != (3, 12) or os.geteuid() == 0:
        raise SystemExit("Expected non-root Python 3.12")
    if not (main.WEB / "index.html").is_file():
        raise SystemExit("Missing web build")
    node = subprocess.check_output(["node", "--version"], text=True).strip()
    if int(node.lstrip("v").split(".")[0]) < 22:
        raise SystemExit("Node.js 22+ required")
    planner = skill.REVISION
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        snapshot = skill.install_skill(root / "agent")
        source = root / "source"
        source.mkdir()
        (source / "sample.py").write_text("LABEL = 1\n")
        if review.WORKFLOW_MODE == "standards":
            from backend.standards import REVISION, Inventory, limits
            planner = REVISION
            limits(review.MAX_UNITS, review.RUN_LIMIT_SECONDS)
            count = Inventory(source, snapshot).blocks
        else:
            count = len(review.source_units(skill.plan_units(source, snapshot, skill.load_controls())))
        if count != 1:
            raise SystemExit("Unexpected planner response")
    print(json.dumps({"python": sys.version.split()[0], "node": node, "planner": planner}))


def api(path, content=None):
    conn = http.client.HTTPConnection("127.0.0.1", 8765, timeout=8)
    try:
        conn.request("POST" if content else "GET", path, content, {"Content-Type": "application/octet-stream"})
        response = conn.getresponse()
        if response.status not in (200, 202):
            raise SystemExit(f"Web HTTP {response.status}")
        return json.loads(response.read())
    finally:
        conn.close()


def status():
    reason = "web_unavailable"
    for _ in range(45):
        try:
            health = api("/api/health")
            if health["runtime"] != "codeagent" or health["mode"] != review.WORKFLOW_MODE:
                raise SystemExit("Wrong deployment profile")
            if health["ready"]:
                print(json.dumps(health, ensure_ascii=False))
                return
            reason = health["reason"]
        except (OSError, http.client.HTTPException):
            pass
        time.sleep(1)
    raise SystemExit(reason)


def verify():
    status()
    data = io.BytesIO()
    with ZipFile(data, "w") as package:
        package.writestr("sample.py", "def square(value):\n    return value * value\n")
    path = "/api/audits/" + api("/api/audits?filename=synthetic.zip", data.getvalue())["id"]
    deadline = time.monotonic() + 660
    while time.monotonic() < deadline:
        job = api(path)
        if job["status"] == "failed":
            raise SystemExit(job["error"])
        if job["status"] in ("completed", "partial"):
            report = api(path + "/report?format=json")["report"]
            calls = report["units"][0].get("calls", [])
            print(json.dumps({"job": job["id"], "status": job["status"], "model": report["model"],
                              "counts": report["status_counts"], "calls": calls}, ensure_ascii=False))
            if review.WORKFLOW_MODE == "standards" and report.get("standards", {}).get("completed_checks") != 10:
                raise SystemExit("Missing enterprise checks")
            if not calls or report.get("runtime") != "codeagent" or job["status"] != "completed":
                raise SystemExit("Incomplete synthetic review")
            return
        time.sleep(2)
    raise SystemExit("Synthetic review timed out")


if __name__ == "__main__":
    action = sys.argv[1]
    if action == "serve":
        import uvicorn
        uvicorn.run(main.app, host="0.0.0.0", port=8765, access_log=False)
    else:
        {"check": offline, "status": status, "verify": verify}[action]()
