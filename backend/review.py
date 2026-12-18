"""Per-upload workflow for source-only policy review."""

import hashlib
import json
import os
import shutil
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from .archive import unpack
from .codeagent import CodeAgent
from .policy import question, validate_checks
from .skill import DIGEST, REVISION, PLANNER, SKILL_NAME, ReviewError, install_skill, load_controls, plan_units

MAX_UNITS = 12
MAX_UNIT_BYTES = 48000
RUN_LIMIT_SECONDS = 900
RUNTIME = os.getenv("AUDIT_RUNTIME", "").strip().lower()
WORKFLOW_MODE = os.getenv("AUDIT_WORKFLOW_MODE", "controls").strip().lower()


def check_runtime():
    if RUNTIME != "codeagent":
        raise ReviewError("此服务未启用 CodeAgent 桥接。")
    if WORKFLOW_MODE != "controls":
        raise ReviewError("CodeAgent 文本桥接仅支持 controls 规范审查。")


def unavailable() -> str | None:
    try:
        check_runtime()
        if not PLANNER.is_file() or not shutil.which("node"):
            raise ReviewError("缺少离线规划组件或 Node.js。")
        load_controls()
        CodeAgent().health()
    except ReviewError as error:
        return str(error)
    return None


def elapsed_ms(start: float) -> int:
    return round((time.monotonic() - start) * 1000)


def source_units(plan: dict) -> list[dict]:
    """Limit input to code files retained by the upstream planner."""
    units = []
    other = []
    for unit in plan["units"]:
        paths = []
        for path in unit["files"]:
            if plan["files"][path]["kind"] == "code":
                paths.append(path)
            else:
                other.append(path)
        if paths:
            units.append({
                "id": unit["id"], "paths": paths,
                "bytes": sum(plan["files"][p]["bytes"] for p in paths),
                "topics": unit.get("org_context", []),
            })
    if other:
        plan["skipped"]["非源码文件"] = {"count": len(other), "files": other[:50]}
    if not units:
        raise ReviewError("未找到纳入审查范围的源代码文件。")
    return units


def review(
    workspace: Path, name: str, update: Callable[[str], None],
    *, publish: Callable[[dict], None] | None = None, tracker=None,
) -> dict:
    check_runtime()
    started = time.monotonic()
    deadline = started + RUN_LIMIT_SECONDS
    source = workspace / "source"
    update("解压软件包")
    unpack(workspace / "upload", source, name)
    update("校验技能版本与审查规范")
    controls = load_controls()
    definitions = [control.model_dump() for control in controls.values()]
    fingerprint = hashlib.sha256(json.dumps(definitions, sort_keys=True).encode()).hexdigest()
    agent_dir = workspace / "agent"
    skill = install_skill(agent_dir)
    runtime = CodeAgent(tracker)
    update("Cloudflare 划分源码单元并选择规范")
    plan = plan_units(source, skill, controls)
    units = source_units(plan)
    setup_ms = elapsed_ms(started)
    metadata = {
        "version": "1.0",
        "engine": "Cloudflare 文件规划 + CodeAgent 文本规范审查",
        "runtime": RUNTIME,
        "revision": REVISION, "model": runtime.model,
        "skill": {"name": SKILL_NAME, "mode": "planner-only", "sha256": DIGEST},
        "controls_sha256": fingerprint,
        "controls": [{"id": c.id, "title": c.title} for c in controls.values()],
        "method": "只读源码规范审查",
        "planned_files": sum(len(unit["paths"]) for unit in units),
        "planned_units": len(units),
        "skipped": plan["skipped"],
    }
    records = []
    gaps = []

    def snapshot(*, final: bool) -> dict:
        return summarize(
            metadata, records, gaps, final=final,
            timings={"setup": setup_ms, "total": elapsed_ms(started)},
        )

    attempts = 0
    for index, unit in enumerate(units, 1):
        paths = unit["paths"]
        selected = [
            control for control in controls.values()
            if not control.signals or control.id in unit["topics"]
        ]
        record = {
            "id": unit["id"], "paths": paths, "control_ids": [c.id for c in selected],
            "checks": [], "skill_loaded": False, "duration_ms": 0, "state": "skipped",
        }
        records.append(record)
        reason = None
        if unit["bytes"] > MAX_UNIT_BYTES:
            reason = "源文件超出单元输入上限"
        elif attempts >= MAX_UNITS:
            reason = "超出本次审查单元预算"
        elif time.monotonic() >= deadline:
            reason = "已达到任务时限"
        if reason:
            gaps.append({"unit": unit["id"], "reason": reason, "paths": paths})
            continue

        stage = "CodeAgent 文本规范审查"
        update(f"{stage} · 第 {index} / {len(units)} 单元")
        unit_start = time.monotonic()
        try:
            files = {
                path: (source / path).read_text(encoding="utf-8").split("\n")
                for path in paths
            }
            attempts += 1
            timeout = min(deadline - time.monotonic(), 600)
            result = runtime.check(question(selected, files), max(0.01, timeout))
            metadata["model"] = runtime.model
            record["calls"] = runtime.calls
            checks, errors = validate_checks(result, selected, files)
            record["checks"] = checks
            record["state"] = "partial" if errors else "completed"
            if errors:
                reason = "；".join(errors)
            else:
                # split("\n") preserves the final empty element after a trailing newline.
                record["reviewed_lines"] = sum(len(lines) - (lines[-1] == "") for lines in files.values())
        except (ReviewError, UnicodeDecodeError) as error:
            record["state"] = "failed"
            reason = str(error) if isinstance(error, ReviewError) else "源码编码不是 UTF-8"
        record["duration_ms"] = elapsed_ms(unit_start)
        if reason:
            gaps.append({"unit": unit["id"], "reason": reason, "paths": paths})
        if publish and record["state"] in {"completed", "partial"} and index < len(units):
            publish(snapshot(final=False))

    if not any(record["state"] in {"completed", "partial"} for record in records):
        failed = {row["id"] for row in records if row["state"] == "failed"}
        cause = next((g for g in gaps if g["unit"] in failed), gaps[0])
        raise ReviewError(cause["reason"])

    update("汇总规范判定与源码引用")
    return snapshot(final=True)


def summarize(metadata: dict, records: list[dict], gaps: list[dict], *, final: bool, timings: dict) -> dict:
    """Only include returned units in this snapshot, keeping the whole plan as the denominator."""
    reviewed = [p for r in records if r["state"] == "completed" for p in r["paths"]]
    counts = Counter()
    findings = []
    for record in records:
        for check in record["checks"]:
            counts[check["status"]] += 1
            if check["status"] != "VIOLATION":
                continue
            first = check["references"][0]
            findings.append({
                **check, "path": first["path"], "line": first["line"],
                "unit_id": record["id"], "review_status": "pending_manual_review",
            })
    severity_order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    findings.sort(key=lambda f: (severity_order[f["severity"]], f["path"], f["line"]))
    return {
        **metadata,
        "is_final": final,
        "pending_units": metadata["planned_units"] - len(records),
        "completed_units": sum(r["state"] == "completed" for r in records),
        "status_counts": dict(counts),
        "timings_ms": timings,
        "units": list(records), "reviewed": reviewed, "findings": findings,
        "reviewed_lines": sum(r.get("reviewed_lines", 0) for r in records),
        "gaps": list(gaps),
    }
