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


# 六阶段审计导读（仅供学习）
# 以下描述外部 Skill 如何形成报告。下方 imported_report 从已有文件开始读取，
# 不会启动六阶段审计。源码上传走 review.py 的规范审查，两条路径相互独立。
# 可对照 tests/test_report_import.py 中的 sample() 阅读，不需要运行模型。
#
# 第一阶段　确定范围，理解架构
# 输入是本次授权的源码快照、审计档位和可选的已有威胁模型。
# run-metadata.json 记录版本和范围，architecture.md 描述系统、角色、模块及边界。
# coverage-ledger.json 列出计划检查的单元，standards-results.jsonl 列出文本行区间。
# 架构文档回答“系统如何组成”。只有计划，还不能据此认定任何单元已完成。
#
# 第二阶段　记录检查结果和覆盖缺口
# 审查者在同一次阅读中分别记录候选问题和十条企业规范的判断，主 Agent 汇总。
# 台账按单元记录实际读过的路径和未决事项，规范记录按文件、行区间和条款统计。
# 例如一个 420 行的文本文件分为 1–400 和 401–420 两段，共应有 20 项条款判断。
# 如果后一段只回答了 9 项，已回答 19/20，完成检查的行数仍为 400/420。
# 某项规范偏差即使没有对应的候选问题，仍应保留。
#
# 第三阶段　独立复核候选问题
# 另一位审查者核对原始证据和反证。fingerprint 用于识别同一问题，避免重复计数。
# 源码足以支持结论时记 static_confirmed 并评级。关键部署事实缺失时记
# needs_validation 并在 blockers 中列明缺口。证据推翻候选时记 rejected 和 reason。
# 存在偏差或缺失事实的规范记录也需要独立复核，即使候选问题数为零。
#
# 第四阶段　整理结构化结果
# findings.json 是问题数组，按 verdict 使用不同字段，规范偏差仍留在 JSONL。
# 原审计端核对源码位置、问题记录和覆盖台账。导入端只能检查提交文件中的数据，
# 例如字段类型、路径顺序、等级和指纹是否重复，无法证明原始源码与证据一致。
#
# 第五阶段　复核最终记录
# 第三阶段关心“结论是否成立”，此处还要核对“写进最终文件的内容是否准确”。
# 例如待验证项不能被汇总成高危。若结论发生实质变化，应重新复核并校验相关记录。
# quick 合并两次复核，standard 和 deep 分开进行。页面上的人工确认是独立的后续操作，
# review_status 不会改写导入时的 verdict，也不能补齐缺失的独立复核。
#
# 第六阶段　生成报告并说明限制
# REPORT.md 汇总等级、规范偏差和覆盖缺口，FINDINGS-DETAIL.md 收录静态确认详情，
# NEEDS-VALIDATION.md 列明待验证项。即使 findings.json 为空，也要单独查看覆盖情况。
# 本工程用结构化文件生成看板，架构页单独读取 architecture.md，原件可独立下载。
# 导入示例中三条记录各属一种结论，页面显示发现问题 2 个、静态确认 1 个、
# 待验证 1 个、已排除 1 个。初次导入时人工确认为 0，规范偏差另计。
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


def project_structure(report: dict) -> str:
    """Summarize only retained planner paths. Never reopen the deleted source tree."""
    paths = {path for unit in report["units"] for path in unit["paths"]}
    reviewed = set(report["reviewed"])
    folders = Counter()
    covered = Counter()
    extensions = Counter()
    for path in sorted(paths):
        folder, _, name = path.rpartition("/")
        folders[folder or "."] += 1
        if path in reviewed:
            covered[folder or "."] += 1
        extensions[name.rpartition(".")[2].lower() if "." in name else "无扩展名"] += 1
    lines = [
        "根据规范审查的文件清单汇总，仅展示纳入计划的路径，不推断组件依赖和信任边界。",
        "", f"已审 {len(paths & reviewed)} / {len(paths)} 个文件，共 {len(folders)} 个目录。",
        "", "## 文件类型", "", "| 扩展名 | 文件数 |", "| --- | ---: |",
    ]
    for suffix, count in extensions.most_common(20):
        lines.append(f"| {md_text(suffix)} | {count} |")
    if len(extensions) > 20:
        lines.append(f"| 其他 | {sum(n for _, n in extensions.most_common()[20:])} |")
    lines.extend(["", "## 目录分布", "", "| 目录 | 计划 | 已审 |", "| --- | ---: | ---: |"])
    for folder, count in folders.most_common(50):
        lines.append(f"| {md_text(folder)} | {count} | {covered[folder]} |")
    if len(folders) > 50:
        lines.extend(["", "仅列出文件数最多的 50 个目录。"])
    return "\n".join(lines) + "\n"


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


def record(db: sqlite3.Connection, job_id: str, report: dict):
    files = len(report.get("reviewed", []))
    lines = report.get("reviewed_lines") if files else 0
    findings = report.get("findings") or report.get("six_phase_findings", [])
    if report.get("source") == "sn0w1e_skill":
        # A partially reviewed file can contribute complete ranges, but not a whole file.
        lines = report.get("reviewed_lines")
        findings = [item for item in findings if item["verdict"] != "rejected"]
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
          AND NOT EXISTS (SELECT 1 FROM audit_counts WHERE job_id=jobs.id)
    """):
        try:
            report = json.loads(row["report"])
            if report.get("is_final", True):
                record(db, row["id"], report)
        except (json.JSONDecodeError, TypeError, AttributeError):
            logging.getLogger(__name__).warning("Skipping unreadable historical report %s", row["id"])


def totals(db: sqlite3.Connection) -> dict:
    result = dict(db.execute("""
        SELECT COALESCE(SUM(files), 0) AS files,
               COALESCE(SUM(lines), 0) AS lines,
               COALESCE(SUM(found), 0) AS found,
               COALESCE(SUM(confirmed), 0) AS confirmed,
               COALESCE(SUM(CASE WHEN lines IS NULL THEN files ELSE 0 END), 0) AS files_without_lines
        FROM audit_counts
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
