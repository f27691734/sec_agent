import hashlib
import io
import json
import logging
import os
import shutil
import sqlite3
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, closing
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StrictBool
from starlette.concurrency import run_in_threadpool

from . import dashboard, review
from .archive import ARCHIVE_SUFFIXES, REPORT_FILES, REPORT_LIMIT, UPLOAD_LIMIT, ArchiveError, report_files

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.getenv("AUDIT_DATA_DIR", ROOT / ".audit-data")).resolve()
WEB = ROOT / "frontend/dist"
MAX_ACTIVE = 4
RETENTION_DAYS = 7
LOGGER = logging.getLogger(__name__)


def connection():
    db = sqlite3.connect(DATA / "audits.sqlite3", timeout=15)
    db.execute("PRAGMA foreign_keys=ON")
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
                report TEXT, error TEXT, scan_mode TEXT
            )
        """)
        # Older jobs have no recorded selection. Keep it distinct from the new upload default.
        if "scan_mode" not in {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}:
            db.execute("ALTER TABLE jobs ADD COLUMN scan_mode TEXT")
        db.execute("""
            CREATE TABLE IF NOT EXISTS report_files (
                job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
                filename TEXT NOT NULL, content BLOB NOT NULL, PRIMARY KEY(job_id, filename)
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
        "upload_limit_bytes": UPLOAD_LIMIT, "report_limit_bytes": REPORT_LIMIT,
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
            "SELECT id, name, bytes, scan_mode, status, stage, created_at, error, files, lines, found, confirmed, "
            "CASE WHEN EXISTS (SELECT 1 FROM import_counts WHERE job_id=jobs.id) THEN 'sn0w1e_skill' END AS source "
            "FROM jobs LEFT JOIN audit_counts ON jobs.id=audit_counts.job_id "
            "WHERE status != 'uploading' ORDER BY created_at DESC LIMIT 30"
        ).fetchall()
    return [dict(row) for row in rows]


@app.post("/api/audits", status_code=202)
async def upload(
    request: Request,
    filename: str = Query(min_length=1, max_length=200),
    scan_mode: Literal["deep", "standard", "quick", "threat"] = Query(
        "standard", description="用户选择的扫描模式，当前仅记录在任务中。"
    ),
):
    if len(request.query_params.getlist("scan_mode")) > 1:
        raise HTTPException(422, "每次上传只能选择一种扫描模式。")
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
            "INSERT INTO jobs(id, name, scan_mode, status, stage) VALUES (?, ?, ?, 'uploading', '接收软件包')",
            (job_id, name, scan_mode),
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


def save_import(data: bytes, zipped: bool, filename: str) -> tuple[dict, bool]:
    files = report_files(data, zipped)
    report = dashboard.imported_report(files)
    meta = report["metadata"]
    name = (meta["repo"] or filename).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if ch.isprintable()).strip()[:200] or "审计结果"
    status = "partial" if report["partial_reasons"] else "completed"
    # Stable across ZIP compression, enclosing directory and member order.
    digest = hashlib.sha256()
    for key in sorted(files):
        digest.update(key.encode() + b"\0" + hashlib.sha256(files[key]).digest())
    sha = digest.hexdigest()
    encoded = json.dumps(report, ensure_ascii=False, allow_nan=False)
    with connection() as db, db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT id FROM jobs JOIN import_counts ON jobs.id=import_counts.job_id "
            "WHERE sha256=? AND julianday(created_at) >= julianday('now', ?)",
            (sha, f"-{RETENTION_DAYS} days"),
        ).fetchone()
        if existing:
            job_id = existing["id"]
        else:
            job_id = str(uuid4())
            db.execute(
                "INSERT INTO jobs(id, name, bytes, sha256, status, stage, scan_mode, report) "
                "VALUES (?, ?, ?, ?, ?, '报告已导入', ?, ?)",
                (job_id, name, sum(map(len, files.values())), sha, status, meta["profile"], encoded),
            )
            db.executemany("INSERT INTO report_files VALUES (?, ?, ?)",
                           ((job_id, key, value) for key, value in files.items()))
            dashboard.record(db, job_id, report)
    return get_job(job_id), bool(existing)


@app.post(
    "/api/audits/import", status_code=201,
    responses={200: {"description": "已导入过相同文件，返回现有报告及人工确认状态。"}},
    openapi_extra={"requestBody": {"required": True, "content": {
        "application/zip": {"schema": {"type": "string", "format": "binary"}},
        "application/json": {"schema": {"oneOf": [
            {"type": "array", "items": {"type": "object"}},
            {"type": "object", "required": ["findings.json"], "properties": {k: {} for k in REPORT_FILES},
             "additionalProperties": False},
        ]}, "example": {"findings.json": [], "run-metadata.json": {"profile": "standard"}}},
    }}},
)
async def import_report(request: Request, response: Response, filename: str = Query("", max_length=255)):
    """导入已有 audit 结果。接受单次运行的 ZIP、findings 数组或按原始文件名组织的 JSON 对象。

    对象的值可使用原文件的 UTF-8 文本。也可直接提交解析后的 JSON，JSONL 可用行对象数组。
    同一组文件在保留期内按内容去重。响应的 report 包含统计、问题、覆盖台账摘要和规范判定。
    """
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type not in {"application/json", "application/zip"}:
        raise HTTPException(415, "请使用 application/json 或 application/zip 导入报告。")
    data = io.BytesIO()
    async for chunk in request.stream():
        if data.tell() + len(chunk) > REPORT_LIMIT:
            raise HTTPException(413, f"报告不得超过 {REPORT_LIMIT // 1024**2} MiB。")
        data.write(chunk)
    try:
        job, duplicate = await run_in_threadpool(save_import, data.getvalue(), content_type == "application/zip", filename)
    except ArchiveError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (UnicodeError, RecursionError) as exc:
        raise HTTPException(422, "文件编码或 JSON 嵌套层数异常。") from exc
    if duplicate:
        response.status_code = 200
    return {**job, "duplicate": duplicate}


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
        imported = report.get("source") == "sn0w1e_skill"
        if imported and report["findings"][index].get("verdict") == "rejected":
            raise HTTPException(409, "已排除项不计入人工确认。")
        state = "confirmed" if decision.confirmed else "pending_manual_review"
        report["findings"][index]["review_status"] = state
        if imported:
            report["summary"]["confirmed"] = sum(item.get("review_status") == "confirmed" for item in report["findings"])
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
    if report.get("source") == "sn0w1e_skill":
        return dashboard.imported_markdown(job)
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
    lines += ["", "## 发现问题", ""]
    for item in report["findings"]:
        lines.extend([
            f"### [{item['severity'].upper()}] {item['title']}",
            "",
            "- 人工确认状态：" + ("已确认为问题" if item.get("review_status") == "confirmed" else "待人工确认"),
            f"- 静态观察：{item['observation']}",
        ])
        if "references" in item:
            lines.append(f"- 规范：{item['control_id']}")
            if "unit_id" in item:
                lines.append(f"- 单元：{item['unit_id']}")
            for ref in item["references"]:
                lines.append(f"- `{ref['path']}:{ref['line']}` · 行 SHA-256 `{ref['line_sha256']}`")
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
            lines.extend([f"### {unit['id']} · {loaded} · {unit['duration_ms']} ms", ""])
            lines.extend(f"- `{path}`" for path in unit["paths"])
            for check in unit["checks"]:
                lines.append(
                    f"- {check['control_id']} · {VERDICTS[check['status']]} · {check['observation']}"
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
def download(job_id: UUID, format: str = Query("md", pattern="^(md|json|zip)$")):
    job = get_job(str(job_id))
    if not job["report"]:
        raise HTTPException(409, "报告尚不可下载。")
    if format == "zip":
        if job["report"].get("source") != "sn0w1e_skill":
            raise HTTPException(404, "此任务没有导入的原始文件。")
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as bundle, connection() as db:
            for row in db.execute("SELECT filename, content FROM report_files WHERE job_id=?", (str(job_id),)):
                if row["filename"] in REPORT_FILES:
                    bundle.writestr(row["filename"], row["content"])
        content = output.getvalue()
        media_type = "application/zip"
    else:
        content = markdown(job) if format == "md" else json.dumps(job, ensure_ascii=False, indent=2)
        media_type = "text/markdown" if format == "md" else "application/json"
    return Response(
        content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="audit-{job_id}.{format}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.get("/api/audits/{job_id}/architecture")
def architecture(job_id: UUID):
    """Read an existing run without consulting the upload or a server path supplied by the client."""
    job = get_job(str(job_id))
    report = job["report"] or {}
    if report.get("source") == "sn0w1e_skill":
        with connection() as db:
            row = db.execute(
                "SELECT substr(content,1,?) AS preview, length(content) AS size FROM report_files "
                "WHERE job_id=? AND filename='architecture.md'", (256 * 1024, job["id"])
            ).fetchone()
        if row and row["size"] > 256 * 1024:
            raise HTTPException(413, "架构文档超过 256 KiB，请下载原件查看。")
        content = row["preview"].decode("utf-8-sig") if row and row["preview"] else ""
    elif report.get("units") and not report.get("artifacts") and report.get("is_final"):
        content = dashboard.project_structure(report)
    else:
        content = report.get("artifacts", {}).get("architecture.md", "")
    if not content.strip():
        raise HTTPException(404, "这次审计没有可预览的 architecture.md。")
    if len(content.encode()) > 256 * 1024:
        raise HTTPException(413, "架构文档超过 256 KiB，请下载原件查看。")
    return {"format": "markdown", "content": content}


@app.get("/api/audits/{job_id}/artifacts/{filename}")
def artifact(job_id: UUID, filename: str):
    report = get_job(str(job_id))["report"]
    if report and report.get("source") == "sn0w1e_skill":
        if filename not in REPORT_FILES:
            raise HTTPException(404, "未知审计产物。")
        with connection() as db:
            row = db.execute("SELECT content FROM report_files WHERE job_id=? AND filename=?",
                             (str(job_id), filename)).fetchone()
        if not row:
            raise HTTPException(404, "未导入该文件。")
        types = {".json": "application/json", ".jsonl": "application/x-ndjson", ".md": "text/markdown"}
        return Response(row["content"], media_type=types[Path(filename).suffix], headers={
            "Content-Disposition": f'attachment; filename="{filename}"', "X-Content-Type-Options": "nosniff",
        })
    if (filename == "project-structure.md" and report and report.get("units")
            and not report.get("artifacts") and report.get("is_final")):
        return PlainTextResponse(dashboard.project_structure(report), headers={
            "Content-Disposition": 'attachment; filename="project-structure.md"',
            "X-Content-Type-Options": "nosniff",
        })
    if review.RUNTIME == "codeagent":
        raise HTTPException(404, "文本模式通过报告接口提供 Markdown 和 JSON。")
    from .sixphase import ARTIFACTS
    if filename not in ARTIFACTS:
        raise HTTPException(404, "未知审计产物。")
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
