"""Keep only counts and opaque job IDs beyond the report retention period."""

import io
import json
import logging
import re
import sqlite3
from collections import Counter
from typing import get_args

from pydantic import ValidationError

from .archive import MIB, REPORT_FILES, ArchiveError, report_json
from .contracts import FINDINGS, LEDGER, Level, RunMetadata, StandardsHeader, StandardsRow

RULES = [f"SC-ORG-{i:02}" for i in range(1, 11)]
CHECK_STATES = ("pass", "fail", "uncertain", "not_applicable", "pending")


def standards_summary(data: bytes) -> tuple[dict, list[str]]:
    """Count each text range once. Missing decisions count as pending, never as passes."""
    rows = io.BytesIO(data)
    counts = Counter()
    by_rule = {key: dict.fromkeys(CHECK_STATES, 0) for key in RULES}
    file_ends = {}
    file_hashes = {}
    incomplete = set()
    issues = []
    gaps = []
    number = 1
    try:
        raw_header = rows.readline(MIB + 3)
        if len(raw_header.rstrip(b"\r\n")) > MIB:
            raise ArchiveError("规范表头超过 1 MiB。")
        header = StandardsHeader.model_validate(report_json(raw_header, "规范表头"))
        if header.rules != RULES:
            raise ArchiveError("规范表头应包含 SC-ORG-01 至 SC-ORG-10。")
        for number, raw in enumerate(iter(lambda: rows.readline(MIB + 3), b""), 2):
            if len(raw.rstrip(b"\r\n")) > MIB:
                raise ArchiveError(f"规范记录第 {number} 行超过 1 MiB。")
            row = StandardsRow.model_validate(report_json(raw, f"规范记录第 {number} 行"))
            path = row.path
            if row.start is None:
                if path in file_ends or row.end is not None or row.checks or sum(
                    (row.empty, bool(row.classification), bool(row.gap))
                ) != 1:
                    raise ArchiveError(f"规范记录第 {number} 行的文件状态无效或重复。")
                file_ends[path] = None
                if row.empty:
                    counts["empty"] += 1
                elif row.classification and row.non_text_reason:
                    counts["non_text"] += 1
                else:
                    gaps.append({"path": path, "reason": row.gap or "文件类型未确认"})
                continue
            previous = file_ends.get(path, 0)
            if file_hashes.setdefault(path, row.sha256) != row.sha256:
                raise ArchiveError(f"规范记录第 {number} 行的文件摘要与前一段不一致。")
            if (previous is None or row.start != previous + 1 or not row.end or row.end < row.start
                    or row.end - row.start >= 400 or row.classification or row.gap or row.empty
                    or row.non_text_reason or row.checks.keys() - by_rule.keys()):
                raise ArchiveError(f"规范记录第 {number} 行的范围不连续、重叠或规则编号无效。")
            file_ends[path] = row.end
            length = row.end - row.start + 1
            counts["blocks"] += 1
            counts["lines"] += length
            needs_review = False
            complete = True
            for rule in RULES:
                check = row.checks.get(rule)
                status = check.status if check else "pending"
                by_rule[rule][status] += 1
                counts[status] += 1
                if status == "pending":
                    complete = False
                if not check:
                    continue
                allowed = ("fail",) if check.deviations else ("uncertain",) if check.missing else ("pass", "not_applicable")
                if status != "pending" and status not in allowed:
                    raise ArchiveError(f"规范记录第 {number} 行判定与证据不一致。")
                if not (check.deviations or check.missing):
                    continue
                needs_review = True
                seen = set()
                for deviation in check.deviations:
                    key = (deviation.line, deviation.fact)
                    if not row.start <= deviation.line <= row.end or key in seen:
                        raise ArchiveError(f"规范记录第 {number} 行的偏差位置越界或重复。")
                    seen.add(key)
                counts["deviations"] += len(check.deviations)
                issues.append({"rule": rule, "path": path, "start": row.start, "end": row.end,
                               "verified": bool(row.agent_id and row.verified_by and row.agent_id != row.verified_by),
                               **check.model_dump()})
            if complete:
                counts["completed_lines"] += length
            else:
                incomplete.add(path)
            if needs_review and (not row.agent_id or not row.verified_by or row.verified_by == row.agent_id):
                gaps.append({"path": path, "reason": f"第 {row.start}–{row.end} 行缺少独立复核"})
    except ValidationError as exc:
        raise ArchiveError(f"standards-results.jsonl 第 {number} 行格式错误。") from exc
    paths = {path for path, end in file_ends.items() if end}
    completed = sorted(paths - incomplete)
    checks = counts["blocks"] * len(RULES)
    return {
        "policy_sha256": header.policy_sha256, "scope": header.scope, "by_rule": by_rule,
        "files": len(paths), "completed_files": len(completed), "checks": checks,
        "completed_checks": checks - counts["pending"], "gaps": gaps, "issues": issues,
        **{k: counts[k] for k in (*CHECK_STATES, "blocks", "lines", "completed_lines", "empty",
                                 "non_text", "deviations")},
    }, completed


def parse_document(files, name, default, validate):
    try:
        return validate(report_json(files.get(name, default), name))
    except ValidationError as exc:
        raise ArchiveError(f"{name} 字段格式与审计结果不符。") from exc


# 六阶段各阶段和数据流见 sixphase.py 的中文注释。
def imported_report(files: dict[str, bytes]) -> dict:
    """Normalize an existing run without reading a repository or calling a scanner."""
    records = parse_document(files, "findings.json", b"", FINDINGS.validate_python)
    meta = parse_document(files, "run-metadata.json", b"{}", RunMetadata.model_validate)
    ledger = parse_document(files, "coverage-ledger.json", b"[]", LEDGER.validate_python)
    if len({r.fingerprint for r in records}) != len(records):
        raise ArchiveError("findings.json 包含重复的问题指纹。")
    if len({unit.coverage_id for unit in ledger}) != len(ledger):
        raise ArchiveError("coverage-ledger.json 包含重复的覆盖单元。")
    by_status = Counter(unit.status for unit in ledger)
    reviewed = sorted({path for unit in ledger for path in unit.reviewed_paths})
    planned = set(reviewed).union(path for unit in ledger for path in unit.starting_paths)
    unresolved = [unit.model_dump() for unit in ledger if unit.status in
                  {"planned", "in_progress", "blocked", "deferred", "out_of_scope"} or unit.unresolved]
    coverage = {"counts": dict(by_status), "units": len(ledger), "files": len(planned),
                "reviewed_files": len(reviewed), "unresolved": unresolved}
    standards = None
    if "standards-results.jsonl" in files:
        standards, reviewed = standards_summary(files["standards-results.jsonl"])
    partial_reasons = []
    if meta.run_status not in {"complete", "completed"}:
        partial_reasons.append(meta.incomplete_reason or "未记录完整的审计终态")
    if meta.profile == "quick" or meta.scope_paths or (standards and standards["scope"]):
        partial_reasons.append("快速审计或限定范围审计")
    if not ledger or unresolved:
        partial_reasons.append("覆盖台账为空或缺失" if not ledger else "台账中存在未覆盖或未决项")
    if not standards or not standards["files"] or standards["pending"] or standards["gaps"]:
        partial_reasons.append("未提供规范检查记录" if not standards else "规范覆盖或复核不完整")
    verdicts = Counter(r.verdict for r in records)
    levels = Counter(r.severity.overall_severity for r in records if r.verdict == "static_confirmed")
    return {
        "source": "sn0w1e_skill", "is_final": True, "metadata": meta.model_dump(),
        "summary": {**{k: verdicts[k] for k in ("static_confirmed", "needs_validation", "rejected")},
                    "found": len(records) - verdicts["rejected"], "confirmed": 0,
                    "severity": {k: levels[k] for k in get_args(Level)},
                    "deviations": standards["deviations"] if standards else None},
        "findings": [dict(r.model_dump(), review_status="pending_manual_review")
                     if r.verdict != "rejected" else r.model_dump() for r in records],
        "coverage": coverage, "standards": standards, "partial_reasons": partial_reasons,
        "reviewed": reviewed, "reviewed_lines": standards["completed_lines"] if standards else None,
        "artifact_names": [name for name in REPORT_FILES if name in files],
    }


def md_text(value) -> str:
    # Report fields are untrusted plain text, including filenames and descriptions.
    return re.sub(r"([\\`*_{}\[\]<>!|&~])", r"\\\1", " ".join(str(value).splitlines()))


def imported_markdown(job: dict) -> str:
    report = job["report"]
    meta, summary, ledger = report["metadata"], report["summary"], report["coverage"]
    levels = {"critical": "严重", "high": "高危", "medium": "中危", "low": "低危", "informational": "信息"}
    lines = [
        "# 源码审计报告", "",
        f"- 项目：{md_text(meta['repo'] or job['name'])}",
        f"- 运行编号：{md_text(meta['run_id'] or '未提供')} · 档位：{meta['profile'] or '未提供'}",
        f"- 版本：{md_text(meta['source_ref'] or '未提供')}",
        f"- 导入时间：{job['created_at']} · 来源：sn0w1e_skill",
        "- 审计范围：" + md_text("、".join(meta["scope_paths"]) or "未限定或未提供"),
        "", "## 结果概览", "",
        f"- 发现问题 {summary['found']} · 人工确认 {summary['confirmed']}",
        f"- 静态确认 {summary['static_confirmed']} · 待验证 {summary['needs_validation']} · 已排除 {summary['rejected']}",
        "- 静态确认分级：" + " · ".join(f"{label} {summary['severity'][k]}" for k, label in levels.items()),
        f"- 覆盖单元 {ledger['units']} · 台账已审路径 {ledger['reviewed_files']}",
        "", "> 根据导入记录统计，未核对源码。已排除项和企业规范偏差不计入发现问题数。",
    ]
    lines.extend(f"- 部分覆盖：{md_text(reason)}" for reason in report["partial_reasons"])
    for verdict, label in (("static_confirmed", "静态确认"), ("needs_validation", "待验证"), ("rejected", "已排除")):
        lines += ["", f"## {label}（{summary[verdict]}）"]
        for item in report["findings"]:
            if item["verdict"] != verdict:
                continue
            lines += ["", "### " + md_text(item["title"]), "", "- 指纹：" + md_text(item["fingerprint"]),
                      "- 描述：" + md_text(item["description"])]
            if verdict != "rejected":
                lines.append("- 人工确认：" + ("已确认" if item["review_status"] == "confirmed" else "待确认"))
            if verdict == "static_confirmed":
                severity = item["severity"]
                lines += ["- 等级：" + levels[severity["overall_severity"]],
                          "- 根因：" + md_text(item["root_cause"]), "- 预期行为：" + md_text(item["intended_behavior"])]
                for key, rating in (("可能性", severity["likelihood"]), ("影响", severity["impact"]),
                                    ("置信度", item["confidence"])):
                    lines.append(f"- {key}：{rating['score']} · {md_text(rating['reason'])}")
                lines.extend(f"- 条件（{c['kind']}）：{md_text(c['description'])}" for c in item["conditions"])
            else:
                lines.append("- 推测根因：" + md_text(item["claimed_root_cause"]))
                lines.extend("- 缺失事实：" + md_text(b) for b in item.get("blockers", []))
                if verdict == "rejected":
                    lines.append("- 排除原因：" + md_text(item["reason"]))
            for ref in item["trace"] + item["evidence"]:
                kind = ref["kind"] + " · " + md_text(ref["scope"]) if "kind" in ref else "证据"
                lines.append(f"- {kind} · {md_text(ref['file'])}:{ref['line']} · {md_text(ref['description'])}")
    lines += ["", "## 覆盖台账", ""]
    lines.append(" · ".join(f"{k} {v}" for k, v in ledger["counts"].items()) or "未提供覆盖记录。")
    for unit in ledger["unresolved"]:
        lines.append(f"- {md_text(unit['coverage_id'])} · {unit['status']} · {md_text('、'.join(unit['unresolved']))}")
    lines += ["", "## 企业安全规范检查", ""]
    s = report["standards"]
    if not s:
        lines.append("未提供规范检查记录。")
    else:
        lines += [
            f"- 规范 SHA-256：{s['policy_sha256']}",
            "- 范围：" + md_text("、".join(s["scope"]) or "全部"),
            f"- 文本文件 {s['completed_files']}/{s['files']} · 行数 {s['completed_lines']}/{s['lines']} · "
            f"判定 {s['completed_checks']}/{s['checks']}",
            f"- 规范偏差 {s['deviations']} · 空文件 {s['empty']} · 非文本 {s['non_text']} · 缺口 {len(s['gaps'])}",
            "", "| 规则 | 通过 | 不符合 | 不确定 | 不适用 | 待处理 |", "|---|---:|---:|---:|---:|---:|",
        ]
        for rule, values in s["by_rule"].items():
            lines.append(f"| {rule} | " + " | ".join(str(values[key]) for key in CHECK_STATES) + " |")
        lines.append("")
        for issue in s["issues"]:
            path = md_text(issue["path"])
            lines.append(f"- {issue['rule']} · {path}:{issue['start']}–{issue['end']} · {issue['status']} · "
                         + md_text(issue["basis"]))
            lines.extend(f"  - 偏差 {path}:{d['line']} · {md_text(d['fact'])}" for d in issue["deviations"])
            lines.extend("  - 缺失事实：" + md_text(fact) for fact in issue["missing"])
        lines.extend(f"- 缺口：{md_text(g['path'])} · {md_text(g['reason'])}" for g in s["gaps"])
    return "\n".join(lines) + "\n"


def controls_markdown(job: dict) -> str:
    report = job["report"]
    labels = {"VIOLATION": "疑似不符合", "COMPLIANT": "符合",
              "INSUFFICIENT_EVIDENCE": "证据不足", "NOT_APPLICABLE": "不适用"}
    lines = ["# CodeAgent 规范审查", "", f"- 软件包：{md_text(job['name'])}",
             f"- CodeAgent 文本模式 · {md_text(report['model'])}",
             f"- 已审文件 {len(report['reviewed'])} / {report['planned_files']} · 已审行数 {report.get('reviewed_lines', '未知')}",
             f"- 已完成单元 {report['completed_units']} / {report['planned_units']}",
             f"- 规划组件版本：{report['revision']}", f"- 规范 SHA-256：{report['controls_sha256']}"]
    if not report["is_final"]:
        lines += ["", "> 阶段性报告，尚未完成全部审查。"]
    lines += ["", "## 需人工确认的规范偏差", ""]
    for item in report["findings"]:
        state = "已确认" if item.get("review_status") == "confirmed" else "待确认"
        lines += [f"### {md_text(item['title'])} · {state}", "", md_text(item["observation"]), ""]
        for ref in item["references"]:
            lines.append(f"- {md_text(ref['path'])}:{ref['line']} · 行摘要 {ref['line_sha256']}")
    if not report["findings"]:
        lines.append("已返回的结果中暂无待确认项。")
    lines += ["", "## 单元判定", ""]
    for unit in report["units"]:
        lines += [f"### {md_text(unit['id'])}", "", md_text("、".join(unit["paths"])), ""]
        for check in unit["checks"]:
            lines.append(f"- {md_text(check['control_id'])} · {labels[check['status']]} · {md_text(check['observation'])}")
    lines += ["", "## 覆盖缺口与筛除文件", ""]
    for gap in report["gaps"]:
        lines.append(f"- {md_text(gap['reason'])} · {md_text('、'.join(gap['paths']))}")
    for reason, group in report["skipped"].items():
        lines.append(f"- {md_text(reason)}（{group['count']}） · {md_text('、'.join(group['files']))}")
    return "\n".join(lines) + "\n"


def record(db: sqlite3.Connection, job_id: str, report: dict):
    files = len(report.get("reviewed", []))
    lines = report.get("reviewed_lines")
    if report.get("runtime") == "codeagent":
        findings = report["findings"]
        db.execute("INSERT OR IGNORE INTO codeagent_counts VALUES (?)", (job_id,))
    else:
        findings = [item for item in report["findings"] if item["verdict"] != "rejected"]
        db.execute("""INSERT OR IGNORE INTO import_counts
            (job_id, static_confirmed, needs_validation, rejected, deviations)
            VALUES (:job_id, :static_confirmed, :needs_validation, :rejected, :deviations)""",
            {"job_id": job_id, **report["summary"]})
    confirmed = sum(item.get("review_status") == "confirmed" for item in findings)
    db.execute("""
        INSERT INTO audit_counts(job_id, files, lines, found, confirmed)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(job_id) DO UPDATE SET
            files=excluded.files, lines=excluded.lines,
            found=excluded.found, confirmed=excluded.confirmed
    """, (job_id, files, lines, len(findings), confirmed))


def initialize(db: sqlite3.Connection):
    db.execute("CREATE TABLE IF NOT EXISTS codeagent_counts (job_id TEXT PRIMARY KEY)")
    db.execute("""
        CREATE TABLE IF NOT EXISTS import_counts (
            job_id TEXT PRIMARY KEY, static_confirmed INTEGER NOT NULL,
            needs_validation INTEGER NOT NULL, rejected INTEGER NOT NULL, deviations INTEGER
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS audit_counts (
            job_id TEXT PRIMARY KEY, files INTEGER NOT NULL, lines INTEGER,
            found INTEGER NOT NULL, confirmed INTEGER NOT NULL
        )
    """)
    # Recover existing reports once, before retention cleanup. Source files
    # are gone for older reports. Preserve unknown line counts as NULL.
    for row in db.execute("""
        SELECT id, report FROM jobs
        WHERE status IN ('completed', 'partial') AND report IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM import_counts WHERE job_id=jobs.id)
          AND NOT EXISTS (SELECT 1 FROM codeagent_counts WHERE job_id=jobs.id)
          AND (mode IS NULL OR mode IN ('audit','codeagent'))
    """):
        try:
            report = json.loads(row["report"])
            if report.get("source") == "sn0w1e_skill" or (
                report.get("runtime") == "codeagent" and report.get("is_final") and "units" in report
            ):
                record(db, row["id"], report)
        except (json.JSONDecodeError, TypeError, AttributeError, KeyError):
            logging.getLogger(__name__).warning("Skipping unreadable historical report %s", row["id"])


def totals(db: sqlite3.Connection) -> dict:
    result = dict(db.execute("""
        SELECT COALESCE(SUM(files), 0) AS files,
               COALESCE(SUM(lines), 0) AS lines,
               COALESCE(SUM(found), 0) AS found,
               COALESCE(SUM(confirmed), 0) AS confirmed,
               COALESCE(SUM(CASE WHEN lines IS NULL THEN files ELSE 0 END), 0) AS files_without_lines
        FROM audit_counts WHERE job_id IN (SELECT job_id FROM import_counts UNION SELECT job_id FROM codeagent_counts)
    """).fetchone())
    imports = db.execute("""
        SELECT count(*) AS reports, SUM(static_confirmed) AS static_confirmed,
               SUM(needs_validation) AS needs_validation, SUM(rejected) AS rejected,
               SUM(deviations) AS deviations, COUNT(deviations) AS with_standards
        FROM import_counts
    """).fetchone()
    if imports["reports"]:
        result["imports"] = dict(imports)
    return result
