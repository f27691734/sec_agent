"""Linux adapter for the authenticated CodeAgent text CLI. No tool or file access requested."""
import json
import os
import re
import selectors
import shutil
import signal
import stat
import subprocess
import tempfile
import time
from pathlib import Path
from uuid import UUID

LIMIT = 8 * 1024 * 1024
LINE_LIMIT = 512 * 1024
USAGE = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
FLAGS = ("--output-format", "--verbose", "--tools", "--strict-mcp-config", "--mcp-config",
         "--disable-slash-commands", "--setting-sources", "--resume")


class Failure(Exception):
    """Only a fixed diagnostic code may leave the bridge."""


def session_id(raw):
    try:
        value = UUID(raw)
        if not value.int:
            raise ValueError
        return str(value)
    except (TypeError, ValueError, AttributeError):
        raise Failure("session_invalid") from None


def check_login(home):
    cac = home / ".cac"
    if cac.is_symlink() or not cac.is_dir():
        raise Failure("cac_mount_missing")
    try:
        info = cac.stat()
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise Failure("cac_permissions_invalid")
        if not os.access(cac, os.R_OK | os.W_OK | os.X_OK) or not any(cac.iterdir()):
            raise Failure("cac_empty_or_inaccessible")
    except OSError:
        raise Failure("cac_empty_or_inaccessible") from None


def environment(binary):
    names = ("HOME", "PATH", "USER", "LANG", "LC_ALL", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS",
             "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy")
    env = {k: os.environ[k] for k in names if k in os.environ}
    env.update(CLI_INSTALL_DIR=str(Path(binary).parent), DISABLE_AUTOUPDATER="1")
    return env


def preflight():
    binary = shutil.which(os.getenv("AUDIT_CODEAGENT_BIN", "/home/runner/codeagentcli/codeagent"))
    if not binary or os.geteuid() == 0:
        raise Failure("cli_unavailable" if not binary else "root_forbidden")
    check_login(Path.home())
    def inspect(flag):
        try:
            return subprocess.run([binary, flag], env=environment(binary), timeout=20,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, check=True).stdout.decode(errors="replace")
        except (OSError, subprocess.SubprocessError):
            raise Failure("cli_unavailable") from None
    version = re.search(r"\b\d+(?:\.\d+){2,4}\b", inspect("--version"))
    help_text = inspect("--help")
    missing = [flag for flag in (*FLAGS, "-p") if not re.search(
        r"(?<![\w-])" + re.escape(flag) + r"(?![\w-])", help_text)]
    if missing:
        raise Failure("required_flags_missing")
    return binary, {"version": version[0] if version else None,
                    "partial": "--include-partial-messages" in help_text}


def diagnostic(data):
    text = data.lower()
    if any(s in text for s in ("certificate", "self signed", "unable to verify", "cert_has_expired")):
        return "certificate_error"
    if any(s in text for s in ("unauthorized", "not logged in", "authentication", "login required", "401")):
        return "auth_error"
    return None


class Stream:
    def __init__(self, resume=None):
        self.session = session_id(resume) if resume else None
        self.started = self.last = time.monotonic()
        self.stats = {"events": 0, "model": None, "first_event_ms": None,
                      "first_text_ms": None, "last_progress_ms": None}
        self.initialized = False
        self.answer = None
        self.usage = {}

    def elapsed(self):
        return round((time.monotonic() - self.started) * 1000)

    def feed(self, raw):
        if len(raw) > LINE_LIMIT:
            raise Failure("line_limit")
        if not raw.strip():
            return
        try:
            event = json.loads(raw)
        except (ValueError, RecursionError):
            raise Failure("invalid_stream") from None
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            raise Failure("invalid_stream")
        kind = event["type"]
        now = self.elapsed()
        if not self.stats["events"]:
            self.stats["first_event_ms"] = now
        self.stats["events"] += 1
        for key in ("session_id", "sessionId"):
            if key in event:
                identity = session_id(event[key])
                if self.session and identity != self.session:
                    raise Failure("session_mismatch")
                self.session = identity
        if kind == "system" and event.get("subtype") == "init":
            if self.initialized or event.get("tools") != []:
                raise Failure("tool_policy")
            self.initialized = True
            model = event.get("model")
            if isinstance(model, str) and re.fullmatch(r"[\w.:/@+-]{1,160}", model):
                self.stats["model"] = model
        if kind in ("tool_use", "tool_result", "tool_call", "tool") or event.get("parent_tool_use_id"):
            raise Failure("tool_policy")
        # Inspect events, never accumulate intermediate text or reasoning.
        text_seen = False
        pending = [event]
        while pending:
            item = pending.pop()
            if isinstance(item, dict):
                if item.get("type") in ("tool_use", "tool_result", "server_tool_use", "input_json_delta",
                                        "tool_call", "mcp_tool_use") or item.get("tool_calls"):
                    raise Failure("tool_policy")
                if item.get("type") in ("text", "text_delta") and isinstance(item.get("text"), str):
                    text_seen |= bool(item["text"].strip())
                pending.extend(item.values())
            elif isinstance(item, list):
                pending.extend(item)
        if kind == "error":
            raise Failure(diagnostic(str(event)) or "cli_error")
        if kind == "result":
            if self.answer is not None:
                raise Failure("duplicate_result")
            if event.get("subtype") != "success" or event.get("is_error"):
                raise Failure(diagnostic(str(event.get("result"))) or "result_error")
            if not self.initialized or not (event.get("session_id") or event.get("sessionId")):
                raise Failure("missing_init_or_session")
            answer = event.get("result")
            if not isinstance(answer, str) or not answer.strip():
                raise Failure("empty_result")
            if len(answer) > 16000:
                raise Failure("bridge_answer_limit")
            self.answer = answer
            usage = event.get("usage")
            if isinstance(usage, dict):
                self.usage = {k: usage[k] for k in USAGE if type(usage.get(k)) is int and usage[k] >= 0}
            text_seen = True
        if text_seen and kind in ("assistant", "stream_event", "result"):
            self.last = time.monotonic()
            self.stats["last_progress_ms"] = now
            if self.stats["first_text_ms"] is None:
                self.stats["first_text_ms"] = now

    def finish(self, code, hint=None):
        if code:
            raise Failure(hint or "nonzero_exit")
        if self.answer is None:
            raise Failure("missing_result")
        return {"answer": self.answer, "session_id": self.session, "metrics": {
            **self.stats, "duration_ms": self.elapsed(), "usage": self.usage or None,
        }}


def release(proc):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            break
        try:
            proc.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            continue
    proc.wait(timeout=2)


def invoke(binary, partial, cwd, prompt, cancel, progress, *, resume=None, timeout=600, idle=480, monitor=None):
    data = prompt.encode()
    if len(data) > 64000:
        raise Failure("prompt_limit")
    stream = Stream(resume)
    args = [binary, "-p", "--output-format", "stream-json", "--verbose", "--tools", "",
            "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
            "--disable-slash-commands", "--setting-sources", "user"]
    if partial:
        args.append("--include-partial-messages")
    if resume:
        args.extend(["--resume", stream.session])
    env = environment(binary)
    env["TMPDIR"] = str(cwd)
    with selectors.DefaultSelector() as sel, tempfile.TemporaryFile(dir=cwd) as incoming:
        incoming.write(data)
        incoming.seek(0)
        with subprocess.Popen(args, cwd=cwd, env=env, stdin=incoming, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, start_new_session=True) as proc:
            try:
                sel.register(proc.stdout, selectors.EVENT_READ)
                sel.register(proc.stderr, selectors.EVENT_READ)
                count, buffer, hint = 0, b"", None
                while sel.get_map() or proc.poll() is None:
                    now = time.monotonic()
                    if cancel.is_set():
                        raise Failure("cancelled")
                    if now - stream.started >= timeout:
                        raise Failure("deadline")
                    if now - stream.last >= idle:
                        raise Failure("no_progress")
                    for key, _ in sel.select(0.2):
                        block = os.read(key.fd, 65536)
                        if not block:
                            sel.unregister(key.fileobj)
                            continue
                        count += len(block)
                        if count > LIMIT:
                            raise Failure("output_limit")
                        if key.fileobj is proc.stderr:
                            hint = hint or diagnostic(block.decode(errors="ignore"))
                            continue
                        *lines, buffer = (buffer + block).split(b"\n")
                        if len(buffer) > LINE_LIMIT:
                            raise Failure("line_limit")
                        for line in lines:
                            stream.feed(line)
                        if monitor and stream.initialized:
                            monitor.bind(stream.session)
                        progress(dict(stream.stats))
                if buffer:
                    stream.feed(buffer)
                if monitor and stream.initialized:
                    monitor.bind(stream.session)
                return stream.finish(proc.returncode, hint)
            finally:
                release(proc)
