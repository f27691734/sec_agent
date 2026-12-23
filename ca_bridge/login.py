"""One browser authorization per personal CLI home. Never persist the URL or CLI output."""
import os
import re
import selectors
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from .cli import environment, release

ANSI = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]")
URL = re.compile(r"""https?://[^\s<>"'\x00-\x1f]+""")
PENDING = {"starting", "waiting", "cancelling"}


def allowed_hosts(raw=None):
    hosts = set()
    if raw is None:
        raw = os.getenv("SEC_AGENT_LOGIN_HOSTS", "")
    for item in raw.lower().split(","):
        host = item.strip()
        if not host:
            continue
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]*(?::[0-9]{1,5})?", host):
            raise ValueError("Invalid SEC_AGENT_LOGIN_HOSTS")
        domain, _, port = host.partition(":")
        if (domain in {"localhost", "0.0.0.0"} or domain.startswith("127.") or
                any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                    for label in domain.split(".")) or (port and not 1 <= int(port) <= 65535)):
            raise ValueError("Invalid SEC_AGENT_LOGIN_HOSTS")
        hosts.add(host)
    return hosts


def trusted_url(value, hosts):
    if not value.isascii() or "\\" in value or "#" in value or len(value) > 8192:
        return False
    try:
        parts = urlsplit(value)
        if (parts.scheme != "https" or parts.netloc.lower() not in hosts or
                parts.username is not None or parts.port == 0):
            return False
        for key, target in parse_qsl(parts.query, max_num_fields=100):
            if key.lower() in {"access_token", "id_token", "refresh_token", "password", "client_secret"}:
                return False
            if key.lower() in {"redirect_uri", "callback", "redirect_url"}:
                if urlsplit(target).hostname in {"localhost", "127.0.0.1", "0.0.0.0", "::1"}:
                    return False
        return True
    except ValueError:
        return False


class BrowserLogin:
    """Methods invoked by Bridge use its lock, also held when publishing transitions."""
    def __init__(self, binary, lock, timeout=300):
        self.hosts = allowed_hosts()
        self.binary, self.lock, self.timeout = binary, lock, timeout
        self.owner = self.url = None
        self.cancel = threading.Event()
        self.state = "idle" if self.hosts else "disabled"
        if self.hosts and (Path.home() / ".cac" / ".credentials.json").is_file():
            self.state = "previous"

    @property
    def busy(self):
        return self.state in PENDING

    def action(self, action, owner, active):
        with self.lock:
            if not self.hosts:
                return {"state": "disabled"}
            if self.busy and owner != self.owner:
                return {"state": "busy"}
            if action == "start" and not self.busy:
                if active:
                    return {"state": "busy"}
                self.owner, self.state, self.url = owner, "starting", None
                self.cancel = threading.Event()
                threading.Thread(target=self._worker, daemon=True, name="codeagent-login").start()
            if action == "cancel" and self.busy:
                self.cancel.set()
                self.state = "cancelling"
                self.url = None
            result = {"state": self.state}
            if self.url and self.state == "waiting":
                result["url"] = self.url
            return result

    def _worker(self):
        state = "failed"
        try:
            with tempfile.TemporaryDirectory(prefix="personal-auth-") as cwd:
                with subprocess.Popen([self.binary, "auth", "login"], cwd=cwd,
                                      env={**environment(self.binary), "NO_COLOR": "1"},
                                      stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, start_new_session=True) as proc:
                    try:
                        state = self._wait(proc)
                    finally:
                        release(proc)
        except (OSError, ValueError, subprocess.SubprocessError):
            state = "failed"
        finally:
            with self.lock:
                self.state = "cancelled" if self.cancel.is_set() else state
                self.url = None

    def _wait(self, proc):
        deadline = time.monotonic() + self.timeout
        pending = b""
        rejected = False
        with selectors.DefaultSelector() as sel:
            sel.register(proc.stdout, selectors.EVENT_READ)
            while time.monotonic() < deadline:
                if self.cancel.is_set():
                    return "cancelled"
                if not sel.select(0.2):
                    continue
                chunk = os.read(proc.stdout.fileno(), 4096)
                if not chunk:
                    # A link alone does not imply successful authorization.
                    code = proc.poll()
                    while code is None and time.monotonic() < deadline and not self.cancel.wait(0.1):
                        code = proc.poll()
                    if code is None:
                        return "expired"
                    if self.url and code == 0:
                        return "completed"
                    return "untrusted" if rejected and not self.url else "failed"
                if self.url:
                    continue
                pending += chunk
                lines = re.split(rb"[\r\n]", pending)
                pending = lines.pop()
                if len(pending) > 16384:
                    return "failed"
                for line in lines:
                    text = ANSI.sub(b"", line).decode(errors="replace")
                    for match in URL.finditer(text):
                        value = match.group()
                        if not trusted_url(value, self.hosts):
                            rejected = True
                            continue
                        with self.lock:
                            if not self.cancel.is_set():
                                self.url, self.state = value, "waiting"
                        break
                    if self.url:
                        break
            return "untrusted" if rejected and not self.url else "expired"
