"""Pinned sn0w1e compliance rules and JSONL inventory, independent of agent tools."""

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

from .skill import ROOT, ReviewError

REVISION = "16b7c530eba29db290328b6752ad70491d7d84bd"
PACKAGE = ROOT / "knowledge/sn0w1e"
POLICY = "SECURITY-STANDARDS.md"
DIGESTS = {
    POLICY: "d7a6e5043b18981ccc6ba98bf0c4165fdb1af31a8e51e1119f8684f65e59a272",
    "standards-coverage.cjs": "6c6b0acbe0a8cb2bc20c2e06d16aaa5be2c00eed1bc47535929e85852d469853",
}
RULES = [f"SC-ORG-{i:02}" for i in range(1, 11)]


def limits(default_blocks, default_seconds):
    try:
        count = int(os.getenv("AUDIT_STANDARDS_MAX_BLOCKS", default_blocks))
        seconds = int(os.getenv("AUDIT_STANDARDS_TIMEOUT_SECONDS", default_seconds))
        if not (1 <= count <= 1000 and 1 <= seconds <= 86400):
            raise ValueError
    except ValueError:
        raise ReviewError("请将规范行段上限设为 1 至 1000，任务时限设为 1 至 86400 秒。") from None
    return count, seconds


def assets() -> dict[str, bytes]:
    try:
        data = {name: (PACKAGE / name).read_bytes() for name in DIGESTS}
    except OSError:
        raise ReviewError("缺少 sn0w1e 企业规范组件。") from None
    if any(hashlib.sha256(data[name]).hexdigest() != digest for name, digest in DIGESTS.items()):
        raise ReviewError("sn0w1e 企业规范组件与固定版本不符。")
    return data


def run_validator(source: Path, output, *, results: Path | None = None):
    workspace = source.parent
    command = ["node", str(ROOT / "scripts/standards.cjs"), str(workspace / "standards"), str(source)]
    if results:
        command.append(str(results))
    try:
        proc = subprocess.run(command, cwd=workspace, timeout=120, stdout=output, stderr=subprocess.PIPE,
                              env={"PATH": os.environ["PATH"]})
    except (subprocess.TimeoutExpired, OSError):
        raise ReviewError("企业规范清单处理超时或未能启动。") from None
    # The upstream CLI returns 1 for both incomplete coverage and invalid data.
    incomplete = results and proc.returncode == 1 and proc.stderr.endswith(
        b"FAIL: incomplete standards coverage or independent review\n"
    )
    if proc.returncode and not incomplete:
        raise ReviewError("企业规范清单校验失败，请检查文件路径、内容和行段是否一致。")
    return proc


def rows(path: Path):
    with path.open("rb") as stream:
        for line in stream:
            yield json.loads(line)


class Inventory:
    def __init__(self, source: Path, skill: Path):
        self.source = source
        folder = source.parent / "standards"
        folder.mkdir(mode=0o700)
        # Reuse only these helpers from the already validated, private Cloudflare copy.
        for name in ("safe-open.cjs", "safe-git.cjs", "target-files.cjs", "validate-coverage-ledger.cjs"):
            shutil.copyfile(skill / name, folder / name)
        data = assets()
        for name, content in data.items():
            (folder / name).write_bytes(content)
        self.policy = data[POLICY].decode()
        self.plan = folder / "plan.jsonl"
        self.results = folder / "results.jsonl"
        with self.plan.open("xb") as output:
            run_validator(source, output)
        records = rows(self.plan)
        if next(records, None) != {"rules": RULES, "scope": [], "policy_sha256": DIGESTS[POLICY]}:
            raise ReviewError("企业规范版本或检查范围不匹配。")
        self.files = Counter()
        self.lines = self.unreadable = 0
        self.examples = []
        for row in records:
            if "start" in row:
                self.files[row["path"]] += 1
                self.lines += row["end"] - row["start"] + 1
            elif not row.get("empty"):
                self.unreadable += 1
                if len(self.examples) < 50:
                    self.examples.append(display_path(row["path"]))
        self.blocks = sum(self.files.values())
        if not self.blocks:
            raise ReviewError("软件包中没有可检查的 UTF-8 文本。")

    def validate(self):
        proc = run_validator(self.source, subprocess.PIPE, results=self.results)
        prefix = b"Standards coverage: "
        if not proc.stdout.startswith(prefix):
            raise ReviewError("企业规范校验器未返回覆盖结果。")
        totals = json.loads(proc.stdout[len(prefix):])
        if totals["blocks"] != self.blocks or totals["checks"] != self.blocks * len(RULES):
            raise ReviewError("企业规范校验器返回的检查总数与清单不符。")
        return {**totals, "complete": proc.returncode == 0}


# Minimize text before either runtime sees it. Treat the configured internal
# model as trusted for source: lexical masking cannot classify arbitrary data.
PRIVATE_KEY = re.compile(r"-----BEGIN [^-\r\n]*PRIVATE KEY-----.*?(?:-----END [^-\r\n]*PRIVATE KEY-----|\Z)", re.S)
EMAIL = re.compile(r"(?i)[\w.+-]{1,128}@[\w.-]{1,255}\.[a-z]{2,}")
PHONE = re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)")
CREDENTIAL = re.compile(
    r"""(?ix)(\b[\w.-]{0,64}(?:password|passwd|secret|token|api[_-]?key|access[_-]?key|authorization|private[_-]?key|credential|pwd|\bsk)
        ["']?[ \t]*[:=][ \t]*)(?![=])[^\r\n]+"""
)
OPAQUE = re.compile(r"(?i)\b(?:bearer[ \t]+\S+|(?:sk-|gh[pousr]_|github_pat_|AKIA)[\w.-]{8,}|[\w+/=-]{32,})")
MARK = "[MASKED]"


def mask(text: str) -> str:
    def hide_key(match):
        return MARK + "".join(re.findall(r"\r\n|[\r\n]", match[0]))

    text = PRIVATE_KEY.sub(hide_key, text)
    text = CREDENTIAL.sub(lambda m: m[1] + MARK, text)
    if "@" in text:
        text = EMAIL.sub(MARK, text)
    return PHONE.sub(MARK, OPAQUE.sub(MARK, text))


def display_path(path: str) -> str:
    # Do not mistake a long directory tree for a single encoded credential.
    return "/".join(mask(part).replace("`", "_") for part in path.split("/"))


def read_lines(source: Path, row: dict):
    """Check the file before sending text and preserve physical line numbering."""
    raw = (source / row["path"]).read_bytes()
    if hashlib.sha256(raw).hexdigest() != row["sha256"]:
        raise ReviewError("检查期间源码发生变化。")
    # Limit memory on files with millions of blank lines. StringIO normalizes
    # LF, CR and CRLF without treating other Unicode characters as newlines.
    stream = io.StringIO(mask(raw.decode("utf-8")), newline=None)
    return (line.removesuffix("\n") for line in stream)
