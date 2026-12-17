"""Per-upload workflow for source-only policy review."""

import hashlib
import json
import os
import shutil
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from . import standards, standards_review
from .agent import OpenCode, executable, model_name, provider_config
from .archive import unpack
from .codeagent import CodeAgent
from .contracts import question, validate_checks
from .skill import DIGEST, REVISION, SKILL, SKILL_NAME, ReviewError, install_skill, load_controls, plan_units

MAX_UNITS = 12
MAX_UNIT_BYTES = 48000
RUN_LIMIT_SECONDS = 900
UNIT_LIMIT_SECONDS = 180
RUNTIME = os.getenv("AUDIT_RUNTIME", "opencode").strip().lower()
WORKFLOW_MODE = os.getenv("AUDIT_WORKFLOW_MODE", "controls" if RUNTIME == "codeagent" else "guidance").strip().lower()


def check_runtime():
    if RUNTIME == "codeagent":
        if WORKFLOW_MODE not in {"controls", "standards"}:
            raise ReviewError("CodeAgent 文本桥接仅支持 controls 或 standards 规范审查，未启动任务。")
    elif RUNTIME != "opencode" or WORKFLOW_MODE not in {"guidance", "standards"}:
        raise ReviewError("请核对 AUDIT_RUNTIME 和 AUDIT_WORKFLOW_MODE。")


def unavailable() -> str | None:
    if not (SKILL / "SKILL.md").is_file() or not shutil.which("node"):
        return "服务端尚未安装 Cloudflare 审计技能或 Node.js。"
    try:
        check_runtime()
        if RUNTIME == "codeagent":
            CodeAgent().health()
        elif not executable():
            return "服务端尚未配置 OpenCode。"
        else:
            provider_config(model_name())
        if WORKFLOW_MODE == "standards":
            standards.limits(MAX_UNITS, RUN_LIMIT_SECONDS)
            standards.assets()
        else:
            load_controls()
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
    *, publish: Callable[[dict], None] | None = None,
) -> dict:
    check_runtime()
    text_mode = RUNTIME == "codeagent"
    started = time.monotonic()
    deadline = started + RUN_LIMIT_SECONDS
    source = workspace / "source"
    update("解压软件包")
    unpack(workspace / "upload", source, name)
    update("校验技能版本与审查规范")
    agent_dir = workspace / "agent"
    skill = install_skill(agent_dir)
    runtime = CodeAgent() if text_mode else OpenCode(agent_dir, skill)
    if WORKFLOW_MODE == "standards":
        blocks, seconds = standards.limits(MAX_UNITS, RUN_LIMIT_SECONDS)
        return standards_review.run(
            source, skill, runtime, RUNTIME, update, publish, started=started, deadline=started + seconds,
            max_units=blocks, unit_timeout=600 if text_mode else UNIT_LIMIT_SECONDS, summarize=summarize,
        )
    controls = load_controls()
    definitions = [control.model_dump() for control in controls.values()]
    fingerprint = hashlib.sha256(json.dumps(definitions, sort_keys=True).encode()).hexdigest()
    update("Cloudflare 划分源码单元并选择规范")
    plan = plan_units(source, skill, controls)
    units = source_units(plan)
    setup_ms = elapsed_ms(started)
    metadata = {
        "version": "1.0",
        "engine": "Cloudflare 文件规划 + CodeAgent 文本规范审查" if text_mode else "Cloudflare security-audit-skill + OpenCode",
        "runtime": RUNTIME,
        "revision": REVISION, "model": runtime.model,
        "skill": {"name": SKILL_NAME, "mode": "planner-only" if text_mode else "guidance", "sha256": DIGEST},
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

        stage = "CodeAgent 文本规范审查" if text_mode else "OpenCode 加载原版 Skill 并核对规范"
        update(f"{stage} · 第 {index} / {len(units)} 单元")
        unit_start = time.monotonic()
        try:
            files = {
                path: (source / path).read_text(encoding="utf-8").split("\n")
                for path in paths
            }
            attempts += 1
            timeout = min(deadline - time.monotonic(), 600 if text_mode else UNIT_LIMIT_SECONDS)
            result = runtime.check(question(selected, files), max(0.01, timeout))
            if text_mode:
                metadata["model"] = runtime.model
                record["calls"] = runtime.calls
            else:
                record["skill_loaded"] = True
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
    findings.sort(key=lambda f: (severity_order.get(f.get("severity"), 4), f["path"], f["line"]))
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
