"""Worker side of the private controls-v1 bridge. Never use HTTP proxy or redirects."""
import http.client
import json
import os
import re
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import ValidationError

from .policy import UnitReview
from .skill import ReviewError

ERRORS = frozenset("""
bridge_auth_required bridge_failure codeagent_busy auth_error certificate_error nonzero_exit
cancelled deadline no_progress invalid_stream session_invalid session_mismatch missing_init_or_session
tool_policy output_limit line_limit duplicate_result empty_result missing_result result_error cli_error
bridge_answer_limit prompt_limit body_limit contract_json invalid_request
""".split())


class CodeAgent:
    def __init__(self, tracker=None):
        self.tracker = tracker
        self.key = os.getenv("AUDIT_CODEAGENT_KEY", "")
        if not self.key.isascii() or not self.key.isprintable() or len(self.key.strip()) < 32:
            raise ReviewError("CodeAgent 桥接密钥无效，至少需要 32 个 ASCII 字符。")
        try:
            url = urlsplit(os.getenv("AUDIT_CODEAGENT_URL", "http://codeagent:8091"))
            if (url.scheme not in {"http", "https"} or not url.hostname or url.username is not None
                    or url.query or url.fragment or url.path not in ("", "/")):
                raise ValueError
            self.host, self.port = url.hostname, url.port
            self.connection = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
        except ValueError:
            raise ReviewError("CodeAgent 桥接地址无效。") from None
        self.model = "客户端未报告"
        self.calls = []

    def request(self, method, path, data=None, timeout=3):
        body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode() if data else None
        if body and len(body) > 128000:
            raise ReviewError("CodeAgent · body_limit")
        conn = self.connection(self.host, self.port, timeout=timeout)
        try:
            conn.request(method, path, body, {"Content-Type": "application/json",
                                             "Authorization": "Bearer " + self.key})
            response = conn.getresponse()
            content = json.loads(response.read(128001 + 1024 * 1024))
            if not isinstance(content, dict):
                raise ValueError
            if response.status != 200 and not (path.startswith("/cancel/") and response.status == 202):
                code = content.get("error")
                if not isinstance(code, str) or code not in ERRORS:
                    code = "bridge_failure"
                raise ReviewError(f"CodeAgent · {code}")
            return content
        except (OSError, ValueError, RecursionError, http.client.HTTPException):
            raise ReviewError("CodeAgent · bridge_unavailable") from None
        finally:
            conn.close()

    def health(self):
        info = self.request("GET", "/health")
        if info.get("protocol") != "controls-v1":
            raise ReviewError("CodeAgent 桥接协议不兼容。")
        return info

    def check(self, payload, timeout):
        self.calls = []
        if timeout < 1:
            raise ReviewError("CodeAgent · deadline")
        seconds = min(int(timeout), 600)
        attempt = uuid4().hex
        body = {"attempt": attempt, "payload": json.loads(payload), "timeout": seconds}
        data = {}
        if self.tracker:
            self.tracker.begin(attempt, self.request)
        try:
            data = self.request("POST", "/invoke", body, seconds + 10)
        except ReviewError as exc:
            if "bridge_unavailable" in str(exc):
                try:
                    self.request("POST", "/cancel/" + attempt)
                except ReviewError:
                    pass
            raise
        finally:
            if self.tracker:
                self.tracker.finish(data.get("activity"))
        calls = data.get("calls")
        if not isinstance(calls, list) or not 1 <= len(calls) <= 2:
            raise ReviewError("CodeAgent · contract_metrics")
        for entry in calls:
            if not isinstance(entry, dict):
                raise ReviewError("CodeAgent · contract_metrics")
            model = entry.get("model")
            if isinstance(model, str) and re.fullmatch(r"[\w.:/@+-]{1,160}", model):
                self.model = model
            stats = {k: entry[k] for k in ("events", "duration_ms", "first_event_ms", "first_text_ms",
                                          "last_progress_ms") if type(entry.get(k)) is int}
            usage = entry.get("usage") or {}
            stats["usage"] = {k: usage[k] for k in ("input_tokens", "output_tokens",
                              "cache_read_input_tokens", "cache_creation_input_tokens")
                              if isinstance(usage, dict) and type(usage.get(k)) is int} or None
            self.calls.append({**stats, "model": self.model})
        try:
            return UnitReview.model_validate(data.get("reply"))
        except ValidationError:
            raise ReviewError("CodeAgent · contract_checks") from None
