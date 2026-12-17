"""Offline checks and synthetic acceptance test inside the packaged Web container."""
import http.client
import io
import json
import os
import sys
import time
from zipfile import ZipFile

from backend import main


def check_modes(health):
    if health["modes"] != ["audit", "threat"] or health["audit_execution"] != "manual":
        raise SystemExit("Unexpected deployment profile")
    if len(health["phases"]) != 6:
        raise SystemExit("Expected six phases")


def offline():
    if sys.version_info[:2] != (3, 12) or os.geteuid() == 0:
        raise SystemExit("Expected non-root Python 3.12")
    if not (main.WEB / "index.html").is_file():
        raise SystemExit("Missing web build")
    check_modes(main.health())
    print(json.dumps({"python": sys.version.split()[0], "modes": main.health()["modes"]}))


def api(path, content=None, method="GET"):
    conn = http.client.HTTPConnection("127.0.0.1", 8765, timeout=8)
    try:
        conn.request(method, path, content, {"Content-Type": "application/octet-stream"})
        response = conn.getresponse()
        if response.status not in (200, 201, 204):
            raise SystemExit(f"Web HTTP {response.status}")
        if response.status != 204:
            return json.loads(response.read())
    finally:
        conn.close()


def status():
    for _ in range(45):
        try:
            health = api("/api/health")
            check_modes(health)
            print(json.dumps(health, ensure_ascii=False))
            return
        except (OSError, http.client.HTTPException):
            time.sleep(1)
    raise SystemExit("web_unavailable")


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
        {"check": offline, "status": status, "verify": verify}[action]()
