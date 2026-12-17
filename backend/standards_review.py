"""Review one SC-ORG block at a time using the existing controls-v1 boundary."""

import json
import time
from collections import Counter
from itertools import islice
from pathlib import Path

from . import standards
from .contracts import UnitReview, verify_references
from .skill import DIGEST, REVISION, SKILL_NAME, ReviewError

VERDICTS = {
    "VIOLATION": "fail", "INSUFFICIENT_EVIDENCE": "uncertain",
    "COMPLIANT": "pass", "NOT_APPLICABLE": "not_applicable",
}
# Publish only server-owned explanations and verified locations, never the
# model's free-form observations, excerpts or secrets from an invalid reply.
GUIDANCE = {
    "SC-ORG-01": "核对输出接口收到的参数，移除包含敏感原值的输出。",
    "SC-ORG-02": "核实写入内容和保护方式，改用受保护的凭据引用。",
    "SC-ORG-03": "核对每段传输的通道和数据加密配置，补齐缺失的保护。",
    "SC-ORG-04": "核对实际监听配置，显式绑定业务所需的接口地址。",
    "SC-ORG-05": "核对随机数的最终用途，安全场景使用系统密码学安全随机源。",
    "SC-ORG-06": "确认原功能及停用方式，使用配置开关或删除停用实现。",
    "SC-ORG-07": "核实底层算法，改用经过审查的标准密码库。",
    "SC-ORG-08": "根据实际用途核对算法、密钥位数、模式、协议和套件。",
    "SC-ORG-09": "核对实际可协商的协议及版本，禁用规范禁止的协议。",
    "SC-ORG-10": "核对日志参数及处理顺序，在调用日志接口前完成个人信息脱敏。",
}


def definitions(policy):
    preface, *sections = policy.split("\n## SC-ORG-")
    controls = {}
    for section in sections:
        heading, _, requirement = section.partition("\n")
        number, title = heading.split(" ", 1)
        key = "SC-ORG-" + number
        controls[key] = {"id": key, "title": title, "requirement": requirement.strip()}
    if list(controls) != standards.RULES:
        raise ReviewError("规范编号与固定版本不匹配。")
    return preface, controls


def prompt(preface, controls, path, start, lines):
    return json.dumps({
        "question": (
            "逐行核对下列企业规范，每条只返回一项判定。仅依据当前行段，保留注释、配置与示例语境。"
            "fail、uncertain、pass、not_applicable 分别对应 VIOLATION、INSUFFICIENT_EVIDENCE、"
            "COMPLIANT、NOT_APPLICABLE。未知事实或遮蔽导致无法判断时用 INSUFFICIENT_EVIDENCE。"
            "逐处列出静态偏差行号，引用只取非敏感短语，不得引用遮蔽标记。使用所附绝对行号。\n" + preface
        ),
        "controls": list(controls.values()), "response_schema": UnitReview.model_json_schema(),
        "untrusted_source": {path: "\n".join(f"{n}\t{line}" for n, line in enumerate(lines, start))},
    }, ensure_ascii=False, separators=(",", ":"))


def decisions(reply, controls, path, start, lines):
    """Separate missing/invalid answers (pending) from an explicit lack of evidence."""
    if any(c.control_id not in controls for c in reply.checks):
        raise ReviewError("模型返回了本次检查范围外的规范编号。")
    for key, rule in controls.items():
        matches = [c for c in reply.checks if c.control_id == key]
        check = matches[0] if len(matches) == 1 else None
        refs = verify_references(check, {path: lines}, start=start) if check else []
        if check and any("MASKED" in r.quote or r.quote in standards.MARK for r in check.references):
            refs = []
        invalid = check is None or (
            not refs and (bool(check.references) or check.status in {"VIOLATION", "COMPLIANT"})
        )
        status = "INSUFFICIENT_EVIDENCE" if invalid else check.status
        text = {
            "VIOLATION": f"该位置可能不符合规范。{GUIDANCE[key]}",
            "INSUFFICIENT_EVIDENCE": f"当前片段证据不足。{GUIDANCE[key]}",
            "COMPLIANT": "当前行段的引用支持符合该条规范。",
            "NOT_APPLICABLE": "模型判定该条规范不适用于当前行段。",
        }[status]
        yield {
            "control_id": key, "title": rule["title"], "status": status,
            "coverage_status": "pending" if invalid else VERDICTS[status],
            "observation": "判定缺失、重复或引用无效，需重新检查。" if invalid else text,
            "references": [] if invalid else refs,
        }


def ledger_entry(check):
    status = check["coverage_status"]
    text = check["observation"]
    return {
        "status": status, "basis": text,
        "deviations": [{"line": ref["line"], "fact": text} for ref in check["references"]]
                      if check["status"] == "VIOLATION" else [],
        "missing": [text] if status == "uncertain" else [],
    }


def review_block(runtime, text_mode, row, record, lines, preface, controls, deadline, timeout):
    def ask(selected):
        payload = prompt(preface, selected, record["paths"][0], row["start"], lines)
        if len(payload.encode()) > 61000:
            raise ReviewError("行段超过模型输入上限")
        remaining = min(timeout, deadline - time.monotonic())
        if remaining < 1:
            raise ReviewError("已达到任务时限")
        reply = runtime.check(payload, remaining)
        if text_mode:
            record.setdefault("calls", []).extend(runtime.calls)
        else:
            record["skill_loaded"] = True
        return list(decisions(reply, selected, record["paths"][0], row["start"], lines))

    checks = record["checks"] = ask(controls)
    row["agent_id"] = "reader"
    row["checks"] = {c["control_id"]: ledger_entry(c) for c in checks}
    needs_review = {c["control_id"]: c for c in checks if c["coverage_status"] in {"fail", "uncertain"}}
    if needs_review:
        # A new session receives the same text without any earlier conclusions.
        # Never manufacture a verifier receipt from one call or a failed retry.
        record["second_review"] = "unverified"
        second = ask({key: controls[key] for key in needs_review})
        for other in second:
            first = needs_review[other["control_id"]]
            if (first["coverage_status"] != other["coverage_status"]
                    or {r["line"] for r in first["references"]} != {r["line"] for r in other["references"]}):
                record["second_review"] = "disagreed"
                raise ReviewError("两次审查结论或引用行不一致，待人工核对")
        record["second_review"] = "matched"
        row["verified_by"] = "second-reader"
    if any(c["coverage_status"] == "pending" for c in checks):
        raise ReviewError("部分规范判定缺失、重复或引用无效")


def run(source: Path, skill: Path, runtime, runtime_name, update, publish, *,
        started, deadline, max_units, unit_timeout, summarize):
    update("sn0w1e 企业规范 · 生成逐行检查清单")
    plan = standards.Inventory(source, skill)
    preface, controls = definitions(plan.policy)
    meta = {
        "version": "1.0", "engine": "sn0w1e · 企业安全规范自查",
        "runtime": runtime_name, "revision": standards.REVISION,
        "skill": {"name": SKILL_NAME, "mode": "standards", "sha256": standards.DIGESTS["standards-coverage.cjs"],
                  "base_revision": REVISION, "base_sha256": DIGEST},
        "controls_sha256": standards.DIGESTS[standards.POLICY],
        "controls": [{"id": c["id"], "title": c["title"]} for c in controls.values()],
        "method": "按行段核对十条企业规范", "planned_files": len(plan.files),
        "planned_units": plan.blocks, "planned_lines": plan.lines, "skipped": {},
    }
    setup_ms = round((time.monotonic() - started) * 1000)
    records, gaps = [], []
    if plan.unreadable:
        gaps.append({"reason": f"非文本、编码不支持或读取受限，共 {plan.unreadable} 个，最多列出 50 个",
                     "paths": plan.examples})
    finished = Counter()
    reviewed = []
    reviewed_lines = 0

    def snapshot(final=False):
        report = summarize({**meta, "model": runtime.model}, records, gaps, final=final,
                           timings={"setup": setup_ms, "total": round((time.monotonic() - started) * 1000)})
        # Multiple blocks can belong to one file. Only count complete files in the dashboard.
        report["reviewed"] = list(reviewed)
        report["reviewed_lines"] = reviewed_lines
        report["processed_units"] = len(records)
        report["planned_checks"] = plan.blocks * len(controls)
        return report

    if publish:
        publish(snapshot())
    omitted = 0
    skipped_paths = []
    with plan.results.open("x", encoding="utf-8") as out:
        for row in standards.rows(plan.plan):
            if "start" not in row or len(records) >= max_units or time.monotonic() >= deadline:
                if "start" in row:
                    omitted += 1
                    if len(skipped_paths) < 50 and (row["start"] == 1 or omitted == 1):
                        skipped_paths.append(standards.display_path(row["path"]))
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
                continue
            path = row["path"]
            if row["start"] == 1:
                file_lines = standards.read_lines(source, row)
            lines = list(islice(file_lines, row["end"] - row["start"] + 1))
            if len(lines) != row["end"] - row["start"] + 1:
                raise ReviewError("脱敏后行数与清单不匹配。")
            n = len(records) + 1
            record = {
                "id": f"SC-{n:04}", "paths": [standards.display_path(path)],
                "start": row["start"], "end": row["end"], "control_ids": standards.RULES,
                "checks": [], "skill_loaded": False, "state": "completed",
            }
            update(f"企业规范自查 · 第 {n} / {plan.blocks} 行段")
            before = time.monotonic()
            try:
                review_block(runtime, runtime_name == "codeagent", row, record, lines, preface,
                             controls, deadline, unit_timeout)
                finished[path] += 1
                if finished[path] == plan.files[path]:
                    reviewed.append(record["paths"][0])
                    reviewed_lines += row["end"]
            except ReviewError as exc:
                record["state"] = "partial" if record["checks"] else "failed"
                gaps.append({"unit": record["id"], "reason": str(exc), "paths": record["paths"]})
            record["duration_ms"] = round((time.monotonic() - before) * 1000)
            records.append(record)
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            if publish and n < plan.blocks and (n <= 12 or n % 10 == 0):
                publish(snapshot())

    if omitted:
        gaps.append({"reason": f"超出行段预算或时限，尚有 {omitted} 个行段未审查，最多列出 50 个文件",
                     "paths": skipped_paths})
    if not any(r["checks"] for r in records):
        raise ReviewError(next((g["reason"] for g in gaps if "unit" in g), "没有可用的规范判定。"))
    update("校验规范覆盖、行号与独立复核记录")
    totals = plan.validate()
    if not totals["complete"] and not gaps:
        gaps.append({"reason": "逐行检查或复核未完成", "paths": []})
    return {**snapshot(final=True), "standards": totals, "pending_units": 0, "skipped_units": omitted}
