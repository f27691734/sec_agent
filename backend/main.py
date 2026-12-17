import hashlib
import json
import logging
import os
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, closing
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StrictBool

from . import dashboard, review
from .archive import ARCHIVE_SUFFIXES, UPLOAD_LIMIT, ArchiveError

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.getenv("AUDIT_DATA_DIR", ROOT / ".audit-data")).resolve()
WEB = ROOT / "frontend/dist"
MAX_ACTIVE = 4
RETENTION_DAYS = 7
LOGGER = logging.getLogger(__name__)


def connection():
    db = sqlite3.connect(DATA / "audits.sqlite3", timeout=15)
    db.row_factory = sqlite3.Row
    return closing(db)


@asynccontextmanager
async def lifespan(app: FastAPI):
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    (DATA / "jobs").mkdir(exist_ok=True, mode=0o700)
    with connection() as db, db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, bytes INTEGER NOT NULL DEFAULT 0,
                sha256 TEXT, status TEXT NOT NULL, stage TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                report TEXT, error TEXT
            )
        """)
        dashboard.initialize(db)
        db.execute(
            "UPDATE jobs SET status='failed', stage='任务中断', error=? "
            "WHERE status IN ('uploading','queued','running')",
            ("服务已重启，请重新上传软件包。",),
        )
        db.execute(
            "DELETE FROM jobs WHERE julianday(created_at) < julianday('now', ?)",
            (f"-{RETENTION_DAYS} days",),
        )
    for folder in (DATA / "jobs").iterdir():
        if folder.is_dir() and not folder.is_symlink():
            shutil.rmtree(folder)
    with ThreadPoolExecutor(max_workers=1) as executor:
        app.state.executor = executor
        yield


app = FastAPI(title="Sec Agent", version="1.0.0", lifespan=lifespan)


@app.middleware("http")
async def audit_cache_control(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


def get_job(job_id: str, report: bool = True) -> dict:
    with connection() as db:
        row = db.execute(
            "SELECT * FROM jobs WHERE id=? AND julianday(created_at) >= julianday('now', ?)",
            (job_id, f"-{RETENTION_DAYS} days"),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "找不到该审计任务。")
    data = dict(row)
    raw_report = data.pop("report")
    if report:
        data["report"] = json.loads(raw_report) if raw_report else None
    return data


def execute(job_id: str, workspace: Path, name: str):
    def update(stage: str):
        with connection() as db, db:
            db.execute("UPDATE jobs SET status='running', stage=? WHERE id=?", (stage, job_id))

    def publish(snapshot: dict):
        with connection() as db, db:
            db.execute(
                "UPDATE jobs SET report=? WHERE id=? AND status='running'",
                (json.dumps(snapshot, ensure_ascii=False), job_id),
            )

    try:
        result = review.review(workspace, name, update, publish=publish)
        partial = bool(result["gaps"] or result["status_counts"].get("INSUFFICIENT_EVIDENCE"))
        status = "partial" if partial else "completed"
        with connection() as db, db:
            db.execute(
                "UPDATE jobs SET status=?, stage=?, report=? WHERE id=?",
                (status, "报告已生成", json.dumps(result, ensure_ascii=False), job_id),
            )
            dashboard.record(db, job_id, result)
    except (ArchiveError, review.ReviewError) as error:
        fail(job_id, str(error))
    except Exception:
        LOGGER.exception("Audit adapter failed for job %s", job_id)
        fail(job_id, "审计服务发生内部错误。")
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


def fail(job_id: str, message: str):
    with connection() as db, db:
        db.execute(
            "UPDATE jobs SET status='failed', stage='审计失败', error=? WHERE id=?",
            (message, job_id),
        )


@app.get("/api/health")
def health():
    reason = review.unavailable()
    return {
        "ready": reason is None, "reason": reason, "runtime": review.RUNTIME,
        "model": None if review.RUNTIME == "codeagent" else review.model_name() or None,
        "version": app.version, "skill": "security-audit", "mode": review.WORKFLOW_MODE,
        "upload_limit_bytes": UPLOAD_LIMIT,
    }


@app.get("/api/dashboard")
def overview():
    with connection() as db:
        return dashboard.totals(db)


@app.get("/api/audits")
def audits():
    with connection() as db, db:
        db.execute(
            "DELETE FROM jobs WHERE status IN ('completed','partial','failed') "
            "AND julianday(created_at) < julianday('now', ?)",
            (f"-{RETENTION_DAYS} days",),
        )
        rows = db.execute(
            "SELECT id, name, bytes, status, stage, created_at, error, files, lines, found, confirmed "
            "FROM jobs LEFT JOIN audit_counts ON jobs.id=audit_counts.job_id "
            "WHERE status != 'uploading' ORDER BY created_at DESC LIMIT 30"
        ).fetchall()
    return [dict(row) for row in rows]


@app.post("/api/audits", status_code=202)
async def upload(request: Request, filename: str = Query(min_length=1, max_length=200)):
    if reason := review.unavailable():
        raise HTTPException(503, reason)
    name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    if not name.lower().endswith(ARCHIVE_SUFFIXES) or any(ord(ch) < 32 for ch in name):
        raise HTTPException(415, "请上传 ZIP、TAR、TAR.GZ 或 TGZ 格式的源码包。")
    if request.headers.get("content-type", "").split(";", 1)[0] != "application/octet-stream":
        raise HTTPException(415, "上传请求须使用 application/octet-stream。")
    length = request.headers.get("content-length")
    if length and (not length.isdecimal() or len(length) > 10 or int(length) > UPLOAD_LIMIT):
        raise HTTPException(413, f"软件包不能超过 {UPLOAD_LIMIT // (1024 * 1024)} MiB。")

    job_id = str(uuid4())
    workspace = DATA / "jobs" / job_id
    with connection() as db, db:
        db.execute("BEGIN IMMEDIATE")
        active = db.execute(
            "SELECT count(*) FROM jobs WHERE status IN ('uploading','queued','running')"
        ).fetchone()[0]
        if active >= MAX_ACTIVE:
            raise HTTPException(429, "审计队列已满，请稍后再试。")
        db.execute(
            "INSERT INTO jobs(id, name, status, stage) VALUES (?, ?, 'uploading', '接收软件包')",
            (job_id, name),
        )
    size = 0
    digest = hashlib.sha256()
    try:
        workspace.mkdir(mode=0o700)
        with (workspace / "upload").open("xb") as file:
            async for chunk in request.stream():
                size += len(chunk)
                if size > UPLOAD_LIMIT:
                    raise HTTPException(413, f"软件包不能超过 {UPLOAD_LIMIT // (1024 * 1024)} MiB。")
                digest.update(chunk)
                file.write(chunk)
        if size == 0:
            raise HTTPException(400, "软件包为空。")
        with connection() as db, db:
            db.execute(
                "UPDATE jobs SET bytes=?, sha256=?, status='queued', stage='等待审计' WHERE id=?",
                (size, digest.hexdigest(), job_id),
            )
        app.state.executor.submit(execute, job_id, workspace, name)
    except BaseException:
        with connection() as db, db:
            db.execute("DELETE FROM jobs WHERE id=?", (job_id,))
        shutil.rmtree(workspace, ignore_errors=True)
        raise
    return get_job(job_id)


@app.get("/api/audits/{job_id}")
def status(job_id: UUID):
    return get_job(str(job_id))


class Confirmation(BaseModel):
    confirmed: StrictBool


@app.put("/api/audits/{job_id}/findings/{index}/confirmation")
def confirm_finding(job_id: UUID, index: int, decision: Confirmation):
    # Only terminal reports have an immutable finding order. Serialize edits
    # so concurrent decisions on different findings cannot overwrite one another.
    key = str(job_id)
    with connection() as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT status, report FROM jobs WHERE id=? AND julianday(created_at) >= julianday('now', ?)",
            (key, f"-{RETENTION_DAYS} days"),
        ).fetchone()
        if not row:
            raise HTTPException(404, "找不到该审计任务。")
        report = json.loads(row["report"]) if row["report"] else {}
        if row["status"] not in ("completed", "partial") or not report.get("is_final", True):
            raise HTTPException(409, "仅可确认最终报告中的问题。")
        if not 0 <= index < len(report.get("findings", [])):
            raise HTTPException(404, "该问题不存在。")
        state = "confirmed" if decision.confirmed else "pending_manual_review"
        report["findings"][index]["review_status"] = state
        db.execute("UPDATE jobs SET report=? WHERE id=?", (json.dumps(report, ensure_ascii=False), key))
        dashboard.record(db, key, report)
        return {"review_status": state, "totals": dashboard.totals(db)}


VERDICTS = {
    "VIOLATION": "疑似不符合",
    "COMPLIANT": "符合",
    "INSUFFICIENT_EVIDENCE": "证据不足",
    "NOT_APPLICABLE": "不适用",
}


def markdown(job: dict) -> str:
    report = job["report"]
    if "artifacts" in report:
        return report["artifacts"]["REPORT.md"]
    lines = [
        "# 软件包静态审计报告",
        "",
        "> 以下为静态规范审查结果。人工确认状态由审计人员标记。",
        "",
        f"- 软件包：{job['name']}",
        f"- 创建时间：{job['created_at']}",
        f"- SHA-256：{job['sha256']}",
        f"- 审计引擎：{report['engine']} (`{report['revision']}`)",
        f"- 模型：{report['model']}",
        f"- 已审文件：{len(report['reviewed'])} / {report['planned_files']} 个规划文件",
    ]
    if "reviewed_lines" in report:
        lines.append(f"- 已审代码行数：{report['reviewed_lines']}")
    if report.get("is_final") is False:
        state = "任务已中断" if job["status"] == "failed" else "任务进行中"
        lines += ["", f"> 阶段性结果 · {state}，尚有 {report['pending_units']} 个单元未返回。", ""]
    elif job.get("status") == "partial":
        lines += ["", "> 任务已结束，仅部分覆盖。请查看证据不足项和审计范围。", ""]
    if "units" in report:
        lines.extend([
            f"- 技能模式：{report['skill']['mode']}",
            f"- 规范集 SHA-256：{report['controls_sha256']}",
            f"- 已完成单元：{report['completed_units']} / {report['planned_units']}",
            f"- 总用时：{report['timings_ms']['total']} ms",
            "- 规范判定：" + "，".join(
                f"{label} {report['status_counts'].get(key, 0)}" for key, label in VERDICTS.items()
            ),
        ])
    is_standards = report.get("skill", {}).get("mode") == "standards"
    if is_standards:
        lines += ["", "## 企业安全规范自查", "",
                  f"- 计划检查 {report['planned_lines']} 行，每个行段核对 10 条规范。"]
        if totals := report.get("standards"):
            lines += [
                f"- 有效判定 {totals['completed_checks']} / {totals['checks']}，待检查 {totals['pending']}。",
                f"- 已检查 {totals['completed_lines']} / {totals['lines']} 行，规范偏差位置 {totals['deviations']} 处。",
                "- 行段与复核覆盖：" + ("完整" if totals["complete"] else "有缺口"),
            ]
        lines.append("- 偏差单独列出，不做漏洞评级。复核使用同一模型的新会话，结果仍需人工确认。")
    lines += ["", "## 发现问题", ""]
    for item in report["findings"]:
        lines.extend([
            f"### [{item.get('severity', '规范偏差').upper()}] {item['title']}",
            "",
            "- 人工确认状态：" + ("已确认为问题" if item.get("review_status") == "confirmed" else "待人工确认"),
            f"- 静态观察：{item['observation']}",
        ])
        if "references" in item:
            lines.append(f"- 规范：{item['control_id']}")
            if "unit_id" in item:
                lines.append(f"- 单元：{item['unit_id']}")
            label = "脱敏行" if is_standards else "行"
            for ref in item["references"]:
                lines.append(f"- `{ref['path']}:{ref['line']}` · {label} SHA-256 `{ref['line_sha256']}`")
        else:
            lines.append(f"- 文件位置：`{item['path']}:{item['line']}`")
        lines.append("")
    if not report["findings"]:
        lines += ["已返回结果中暂无待确认项。请一并查看证据不足项和覆盖范围。", ""]
    if "units" in report:
        lines.extend(["## 单元判定", ""])
        for unit in report["units"]:
            loaded = "已核验技能" if unit["skill_loaded"] else "无有效技能回执"
            if report.get("runtime") == "codeagent":
                loaded = "CodeAgent 文本模式 · 仅使用上游文件规划"
            if is_standards:
                loaded = f"第 {unit['start']}–{unit['end']} 行"
                if unit.get("second_review"):
                    loaded += " · " + ("复核一致" if unit["second_review"] == "matched" else "复核未通过")
            lines.extend([f"### {unit['id']} · {loaded} · {unit['duration_ms']} ms", ""])
            lines.extend(f"- `{path}`" for path in unit["paths"])
            for check in unit["checks"]:
                title = " " + check["title"] if is_standards else ""
                lines.append(
                    f"- {check['control_id']}{title} · {VERDICTS[check['status']]} · {check['observation']}"
                )
            lines.append("")
    lines.extend(["## 审计范围", "", "### 已审文件", ""])
    lines.extend(f"- `{path}`" for path in report["reviewed"])
    for group in report["gaps"]:
        lines += ["", f"### {group['reason']}", ""]
        lines.extend(f"- `{path}`" for path in group["paths"])
    for reason, group in report["skipped"].items():
        lines += ["", f"### Cloudflare 筛除 · {reason}（{group['count']} 个）", ""]
        lines.extend(f"- `{path}`" for path in group["files"])
    return "\n".join(lines) + "\n"


@app.get("/api/audits/{job_id}/report")
def download(job_id: UUID, format: str = Query("md", pattern="^(md|json)$")):
    job = get_job(str(job_id))
    if not job["report"]:
        raise HTTPException(409, "报告尚不可下载。")
    content = markdown(job) if format == "md" else json.dumps(job, ensure_ascii=False, indent=2)
    media_type = "text/markdown" if format == "md" else "application/json"
    return PlainTextResponse(
        content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="audit-{job_id}.{format}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.get("/api/audits/{job_id}/artifacts/{filename}")
def artifact(job_id: UUID, filename: str):
    if review.RUNTIME == "codeagent":
        raise HTTPException(404, "文本模式通过报告接口提供 Markdown 和 JSON。")
    from .sixphase import ARTIFACTS
    if filename not in ARTIFACTS:
        raise HTTPException(404, "未知审计产物。")
    report = get_job(str(job_id))["report"]
    if not report or filename not in report.get("artifacts", {}):
        raise HTTPException(409, "审计产物尚不可用。")
    return PlainTextResponse(
        report["artifacts"][filename],
        media_type="application/json" if filename.endswith(".json") else "text/markdown",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


if (WEB / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=WEB / "assets"), name="assets")


@app.get("/", include_in_schema=False)
def index():
    if (WEB / "index.html").is_file():
        return FileResponse(WEB / "index.html")
    return HTMLResponse("Run npm run build in frontend/ or use the Vite development server.", status_code=503)
