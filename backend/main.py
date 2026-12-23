import hashlib
import io
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, closing, contextmanager
from itertools import islice
from pathlib import Path
from threading import Lock
from typing import BinaryIO, Literal
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StrictBool
from starlette.concurrency import run_in_threadpool

from . import activity, dashboard, login, review, threat
from .archive import ARCHIVE_SUFFIXES, REPORT_FILES, REPORT_LIMIT, UPLOAD_LIMIT, ArchiveError, report_files, unpack

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.getenv("AUDIT_DATA_DIR", ROOT / ".audit-data")).resolve()
WEB = ROOT / "frontend/dist"
RETENTION_DAYS = int(os.getenv("AUDIT_RETENTION_DAYS") or "0")
_trackers: dict[str, activity.Tracker] = {}
_db_writer = Lock()
if RETENTION_DAYS < 0:
    raise ValueError("AUDIT_RETENTION_DAYS must be non-negative")
PHASES = ("架构与范围", "覆盖与规范", "候选复核", "结果整理", "记录复核", "报告交付")
Profile = Literal["quick", "standard", "deep"]
ACTIVE = ("queued", "running")


def connection():
    db = sqlite3.connect(DATA / "audits.sqlite3")
    db.execute("PRAGMA foreign_keys=ON")
    db.row_factory = sqlite3.Row
    return closing(db)


@contextmanager
def write_db():
    # SQLite has one writer. Wait for the previous local transaction before
    # opening another, without keeping a connection open for a model call.
    with _db_writer, connection() as db, db:
        yield db


@asynccontextmanager
async def lifespan(app: FastAPI):
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    (DATA / "jobs").mkdir(exist_ok=True, mode=0o700)
    with write_db() as db:
        db.execute("PRAGMA journal_mode=WAL")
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

        columns = {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}
        for column in ("mode TEXT", "phase INTEGER", "result_sha TEXT", "agent_activity TEXT",
                       "run_started_ms INTEGER", "run_elapsed_ms INTEGER"):
            if column.split()[0] not in columns:
                db.execute("ALTER TABLE jobs ADD COLUMN " + column)
        dashboard.initialize(db)
        # Old scan_mode values on policy jobs were labels only. Never relabel those as six-phase runs.
        db.execute("""UPDATE jobs SET mode='audit', result_sha=sha256
                      WHERE mode IS NULL AND id IN (SELECT job_id FROM import_counts)""")
        db.execute("""UPDATE jobs SET mode='codeagent'
                      WHERE mode IS NULL AND id IN (SELECT job_id FROM codeagent_counts)""")
        db.execute("""UPDATE jobs SET status='failed',stage='任务中断',error='服务已重启，请重新上传软件包。'
                      WHERE mode='codeagent' AND status IN ('queued','running')""")
        purge_expired(db)
    for path in (DATA / "jobs").glob("codeagent-*"):
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
    with ThreadPoolExecutor(thread_name_prefix="controls") as executor:
        app.state.executor = executor
        yield


def purge_expired(db):
    if not RETENTION_DAYS:
        return
    db.execute("DELETE FROM jobs WHERE mode IS NOT NULL AND status NOT IN ('queued','running') "
               "AND julianday(created_at) < julianday('now', ?)",
               (f"-{RETENTION_DAYS} days",))


app = FastAPI(title="Sec Agent", version="2.0.0", lifespan=lifespan)
app.include_router(login.router)


@app.middleware("http")
async def audit_cache_control(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


def get_job(key: str, db=None) -> dict:
    if db is None:
        with connection() as conn:
            return get_job(key, conn)
    row = db.execute(
        """SELECT * FROM jobs WHERE id=? AND mode IS NOT NULL AND
           (?=0 OR status IN ('queued','running') OR julianday(created_at) >= julianday('now', ?))""",
        (key, RETENTION_DAYS, f"-{RETENTION_DAYS} days"),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "找不到任务或已过期。")
    job = dict(row)
    if job["agent_activity"]:
        job["agent_activity"] = json.loads(job["agent_activity"])
    if job["report"]:
        job["report"] = json.loads(job["report"])
    return job


@app.get("/api/health")
def health():
    modes = ["audit", "threat"]
    enabled = review.RUNTIME == "codeagent"
    if enabled:
        modes.append("codeagent")
    info = {}
    reason = review.unavailable(info)
    return {"modes": modes, "audit_execution": "manual", "phases": PHASES,
            "codeagent": {"enabled": enabled, "ready": reason is None, "reason": reason,
                          "browser_login": bool(info.get("browser_login"))},
            "upload_limit_bytes": UPLOAD_LIMIT, "report_limit_bytes": REPORT_LIMIT,
            "retention_days": RETENTION_DAYS}


@app.get("/api/dashboard")
def overview():
    with connection() as db:
        return dashboard.totals(db)


@app.get("/api/audits")
def audits():
    if RETENTION_DAYS:
        with write_db() as db:
            purge_expired(db)
    with connection() as db:
        rows = db.execute("""
            SELECT id, name, mode, scan_mode, phase, status, stage, created_at, bytes, files, lines, found, confirmed,
                   CASE WHEN result_sha IS NOT NULL THEN 'sn0w1e_skill' END AS source
            FROM jobs LEFT JOIN audit_counts ON jobs.id=audit_counts.job_id
            WHERE mode IS NOT NULL ORDER BY created_at DESC, jobs.rowid DESC
        """).fetchall()
    return [dict(row) for row in rows]


def register(folder: Path, name: str, size: int, sha: str, mode: str, profile: str | None):
    root = folder / "source"
    unpack(folder / "upload", root, name)
    entries = list(root.iterdir())
    if len(entries) == 1 and entries[0].is_dir() and entries[0].name not in {"docs", ".security"}:
        root = entries[0]
    # A manual registration only needs a non-empty workspace.
    files = (p for p in root.rglob("*") if p.is_file())
    paths = list(files if mode == "threat" else islice(files, 1))
    if not paths:
        raise ArchiveError("项目中没有文件。")
    key = str(uuid4())
    if mode == "threat":
        model = threat.draft(root, paths, name)
        status, stage, phase = "draft", "模型草稿", None
        report = json.dumps(model, ensure_ascii=False)
    else:
        # 这里只登记项目摘要。阶段由人工记录，不启动审计或按上传成功推断完成。
        status, stage, phase, report = "waiting", PHASES[0], 1, None
    with write_db() as db:
        db.execute("""INSERT INTO jobs(id,name,bytes,sha256,mode,scan_mode,status,stage,phase,report)
                      VALUES (?,?,?,?,?,?,?,?,?,?)""",
                   (key, name, size, sha, mode, profile, status, stage, phase, report))
    return get_job(key)


def execute_controls(key: str, workspace: Path, name: str):
    started = time.monotonic()
    tracker = _trackers[key] = activity.Tracker()

    def stats():
        summary = tracker.summary()
        return (json.dumps(summary) if summary else None, review.elapsed_ms(started))

    def update(stage):
        with write_db() as db:
            db.execute("UPDATE jobs SET status='running', stage=? WHERE id=?", (stage, key))

    def publish(snapshot):
        with write_db() as db:
            db.execute("UPDATE jobs SET report=?,agent_activity=? WHERE id=? AND status='running'",
                       (json.dumps(snapshot, ensure_ascii=False), stats()[0], key))

    try:
        with write_db() as db:
            db.execute("UPDATE jobs SET run_started_ms=? WHERE id=?", (time.time_ns() // 1_000_000, key))
        result = review.review(workspace, name, update, publish=publish, tracker=tracker)
        partial = result["gaps"] or result["status_counts"].get("INSUFFICIENT_EVIDENCE")
        with write_db() as db:
            db.execute("""UPDATE jobs SET status=?,stage='报告已生成',report=?,agent_activity=?,
                          run_elapsed_ms=? WHERE id=?""",
                       ("partial" if partial else "completed", json.dumps(result, ensure_ascii=False), *stats(), key))
            dashboard.record(db, key, result)
        return
    except (ArchiveError, review.ReviewError) as exc:
        reason = str(exc)
    except Exception:
        logging.getLogger(__name__).exception("CodeAgent task %s failed", key)
        reason = "规范审查发生内部错误。"
    finally:
        _trackers.pop(key, None)
        shutil.rmtree(workspace, ignore_errors=True)
    with write_db() as db:
        db.execute("""UPDATE jobs SET status='failed',stage='审查失败',error=?,agent_activity=?,
                      run_elapsed_ms=? WHERE id=?""", (reason, *stats(), key))


def enqueue_controls(folder: Path, name: str, size: int, sha: str):
    key = str(uuid4())
    workspace = DATA / "jobs" / ("codeagent-" + key)
    with write_db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""INSERT INTO jobs(id,name,bytes,sha256,mode,status,stage)
                      VALUES (?,?,?,?,'codeagent','queued','等待 CodeAgent 规范审查')""", (key, name, size, sha))
        job = get_job(key, db)
    try:
        # Move only the completed upload. The request's temporary directory is released immediately.
        workspace.mkdir(mode=0o700)
        (folder / "upload").rename(workspace / "upload")
        app.state.executor.submit(execute_controls, key, workspace, name)
    except Exception:
        shutil.rmtree(workspace, ignore_errors=True)
        with write_db() as db:
            db.execute("DELETE FROM jobs WHERE id=?", (key,))
        raise
    return job


@app.post("/api/audits", status_code=201, responses={202: {"description": "CodeAgent 规范审查已入队"}})
async def upload(request: Request, response: Response, filename: str = Query(min_length=1),
                 mode: Literal["audit", "threat", "codeagent"] | None = None, profile: Profile | None = None,
                 scan_mode: Literal["quick", "standard", "deep", "threat"] | None = None):
    """登记六阶段项目、创建威胁模型草稿或显式提交 CodeAgent 规范审查。"""
    if any(len(request.query_params.getlist(k)) > 1 for k in ("mode", "profile", "scan_mode", "filename")):
        raise HTTPException(422, "请勿重复传递参数。")
    if scan_mode:
        if mode or profile:
            raise HTTPException(422, "scan_mode 与 mode、profile 不可混用。")
        if scan_mode == "threat":
            mode = "threat"
        else:
            profile = scan_mode
    mode = mode or "audit"
    if mode == "threat" and profile:
        raise HTTPException(422, "威胁建模没有审计档位。")
    if mode == "codeagent" and profile:
        raise HTTPException(422, "CodeAgent 规范审查没有审计档位。")
    if mode == "audit":
        profile = profile or "standard"
    if not filename.lower().endswith(ARCHIVE_SUFFIXES) or not filename.isprintable() or any(
            c in filename for c in "/\\"):
        raise HTTPException(415, "请选择 ZIP、TAR、TAR.GZ 或 TGZ 文件。")
    if request.headers.get("content-type", "").split(";")[0] != "application/octet-stream":
        raise HTTPException(415, "请使用 application/octet-stream。")
    if mode == "codeagent":
        if reason := await run_in_threadpool(review.unavailable):
            raise HTTPException(503, reason)
    with tempfile.TemporaryDirectory(dir=DATA / "jobs") as temp:
        folder = Path(temp)
        digest = hashlib.sha256()
        size = 0
        with (folder / "upload").open("xb") as stream:
            async for chunk in request.stream():
                size += len(chunk)
                if UPLOAD_LIMIT and size > UPLOAD_LIMIT:
                    raise HTTPException(413, f"源码包超过 AUDIT_UPLOAD_MIB（{UPLOAD_LIMIT // 1024**2} MiB）。")
                digest.update(chunk)
                stream.write(chunk)
        try:
            if mode == "codeagent":
                if not size:
                    raise HTTPException(400, "软件包为空。")
                response.status_code = 202
                return await run_in_threadpool(enqueue_controls, folder, filename, size, digest.hexdigest())
            return await run_in_threadpool(register, folder, filename, size, digest.hexdigest(), mode, profile)
        except (ArchiveError, UnicodeError) as exc:
            raise HTTPException(422, str(exc)) from exc


@app.put("/api/audits/{job_id}/phase")
def set_phase(job_id: UUID, phase: int = Query(ge=1, le=6)):
    with write_db() as db:
        db.execute("BEGIN IMMEDIATE")
        job = get_job(str(job_id), db)
        if job["status"] != "waiting":
            raise HTTPException(409, "仅待提交的审计任务可以记录阶段。")
        db.execute("UPDATE jobs SET phase=?,stage=? WHERE id=?", (phase, PHASES[phase - 1], job["id"]))
        return get_job(job["id"], db)


class ModelEdit(BaseModel, extra="forbid"):
    content: str
    revision: int
    final: StrictBool = False


@app.put("/api/audits/{job_id}/threat-model")
def edit_model(job_id: UUID, edit: ModelEdit):
    if not edit.content.strip() or "\0" in edit.content:
        raise HTTPException(422, "模型不能为空或含非法字符。")
    with write_db() as db:
        db.execute("BEGIN IMMEDIATE")
        job = get_job(str(job_id), db)
        if job["mode"] != "threat":
            raise HTTPException(409, "该任务不是威胁建模。")
        model = job["report"]
        if model["revision"] != edit.revision:
            raise HTTPException(409, "模型已更新，请保留本地内容后刷新。")
        model.update(content=edit.content, revision=edit.revision + 1)
        status, stage = ("completed", "已确认") if edit.final else ("draft", "模型草稿")
        db.execute("UPDATE jobs SET report=?,status=?,stage=? WHERE id=?",
                   (json.dumps(model, ensure_ascii=False), status, stage, job["id"]))
        return get_job(job["id"], db)


@app.delete("/api/audits/{job_id}", status_code=204)
def delete(job_id: UUID):
    with write_db() as db:
        db.execute("BEGIN IMMEDIATE")
        job = get_job(str(job_id), db)
        if job["status"] in ACTIVE:
            raise HTTPException(409, "审查未结束，暂时无法删除。")
        key = job["id"]
        db.execute("DELETE FROM jobs WHERE id=?", (key,))
        db.execute("DELETE FROM audit_counts WHERE job_id=?", (key,))
        db.execute("DELETE FROM import_counts WHERE job_id=?", (key,))
        db.execute("DELETE FROM codeagent_counts WHERE job_id=?", (key,))


def save_import(data: bytes | BinaryIO, zipped: bool, filename: str, target: UUID | None) -> tuple[dict, bool]:
    files = report_files(data, zipped)
    report = dashboard.imported_report(files)
    meta = report["metadata"]
    name = (meta["repo"] or filename).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if ch.isprintable()).strip() or "审计结果"
    status = "partial" if report["partial_reasons"] else "completed"
    # Stable across ZIP compression, enclosing directory and member order.
    digest = hashlib.sha256()
    for key in sorted(files):
        digest.update(key.encode() + b"\0" + hashlib.sha256(files[key]).digest())
    sha = digest.hexdigest()
    encoded = json.dumps(report, ensure_ascii=False, allow_nan=False)
    with write_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if target:
            job = get_job(str(target), db)
            if job["mode"] != "audit":
                raise HTTPException(409, "仅六阶段任务可以提交审计结果。")
            if job["result_sha"] == sha:
                return job, True
            if job["status"] != "waiting":
                raise HTTPException(409, "此任务已有报告，不能覆盖。")
            if meta["profile"] and meta["profile"] != job["scan_mode"]:
                raise HTTPException(409, "报告档位与任务不一致。")
            job_id = job["id"]
            db.execute("""UPDATE jobs SET result_sha=?,report=?,status=?,stage='报告已导入',phase=NULL
                          WHERE id=?""", (sha, encoded, status, job_id))
        else:
            purge_expired(db)
            existing = db.execute(
                "SELECT id FROM jobs WHERE mode='audit' AND result_sha=? ORDER BY rowid DESC LIMIT 1", (sha,),
            ).fetchone()
            if existing:
                return get_job(existing["id"], db), True
            job_id = str(uuid4())
            db.execute("""INSERT INTO jobs(id,name,bytes,result_sha,status,stage,mode,scan_mode,report)
                          VALUES (?,?,?,?,?,'报告已导入','audit',?,?)""",
                       (job_id, name, sum(map(len, files.values())), sha, status, meta["profile"], encoded))
        db.executemany("INSERT INTO report_files VALUES (?, ?, ?)",
                       ((job_id, key, value) for key, value in files.items()))
        dashboard.record(db, job_id, report)
        return get_job(job_id, db), False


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
async def import_report(request: Request, response: Response, filename: str = Query(""),
                        target: UUID | None = None):
    """导入已有 audit 结果。接受单次运行的 ZIP、findings 数组或按原始文件名组织的 JSON 对象。

    对象的值可使用原文件的 UTF-8 文本。也可直接提交解析后的 JSON，JSONL 可用行对象数组。
    指定 target 时仅提交到该待处理任务。独立导入在保留期内按内容去重。响应的 report 包含统计、问题、覆盖台账摘要和规范判定。
    """
    if len(request.query_params.getlist("target")) > 1:
        raise HTTPException(422, "每次只能提交给一个任务。")
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type not in {"application/json", "application/zip"}:
        raise HTTPException(415, "请使用 application/json 或 application/zip 导入报告。")
    try:
        with tempfile.TemporaryFile(dir=DATA / "jobs") as data:
            async for chunk in request.stream():
                if REPORT_LIMIT and data.tell() + len(chunk) > REPORT_LIMIT:
                    raise HTTPException(413, f"报告超过 AUDIT_REPORT_MIB（{REPORT_LIMIT // 1024**2} MiB）。")
                data.write(chunk)
            data.seek(0)
            job, duplicate = await run_in_threadpool(save_import, data, content_type == "application/zip", filename, target)
    except ArchiveError as exc:
        raise HTTPException(422, str(exc)) from exc
    except sqlite3.DataError as exc:
        raise HTTPException(413, "报告超过当前 SQLite 支持的单条记录大小。") from exc
    except (UnicodeError, RecursionError) as exc:
        raise HTTPException(422, "文件编码或 JSON 嵌套层数异常。") from exc
    if duplicate:
        response.status_code = 200
    return {**job, "duplicate": duplicate}


@app.get("/api/audits/{job_id}")
def status(job_id: UUID):
    job = get_job(str(job_id))
    tracker = _trackers.get(job["id"])
    if tracker and job["status"] == "running":
        job["agent_activity"] = tracker.summary(live=True) or job["agent_activity"]
        job["run_elapsed_ms"] = max(0, time.time_ns() // 1_000_000 - job["run_started_ms"])
    return job


def save_activity(job_id, summary):
    with write_db() as db:
        db.execute("BEGIN IMMEDIATE")
        job = get_job(str(job_id), db)
        if job["mode"] != "audit" or (job["agent_activity"] or {}).get("source") == "bridge":
            raise HTTPException(409, "仅支持为没有自动统计的审计任务补录数据。")
        db.execute("UPDATE jobs SET agent_activity=? WHERE id=?",
                   (json.dumps(summary) if summary else None, job["id"]))
        return get_job(job["id"], db)


@app.put("/api/audits/{job_id}/activity")
async def import_activity(job_id: UUID, request: Request):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "text/plain":
        raise HTTPException(415, "请使用 text/plain 提交脱敏统计行。")
    body = await request.body()
    try:
        summary = await run_in_threadpool(activity.parse_summary, body.decode())
    except (ValueError, OverflowError):
        raise HTTPException(422, "运行统计格式有误，请检查委派编号、角色和活动时间。") from None
    return await run_in_threadpool(save_activity, job_id, summary)


@app.delete("/api/audits/{job_id}/activity")
def remove_activity(job_id: UUID):
    return save_activity(job_id, None)


class Confirmation(BaseModel):
    confirmed: StrictBool


@app.put("/api/audits/{job_id}/findings/{index}/confirmation")
def confirm_finding(job_id: UUID, index: int, decision: Confirmation):
    # Only terminal reports have an immutable finding order. Serialize edits
    # so concurrent decisions on different findings cannot overwrite one another.
    key = str(job_id)
    with write_db() as db:
        db.execute("BEGIN IMMEDIATE")
        job = get_job(key, db)
        report = job["report"]
        if (job["mode"] not in ("audit", "codeagent") or job["status"] not in ("completed", "partial")
                or not report or not report.get("is_final", True)):
            raise HTTPException(409, "仅可确认最终审计报告中的问题。")
        if not 0 <= index < len(report.get("findings", [])):
            raise HTTPException(404, "该问题不存在。")
        if report["findings"][index].get("verdict") == "rejected":
            raise HTTPException(409, "已排除项不计入人工确认。")
        state = "confirmed" if decision.confirmed else "pending_manual_review"
        report["findings"][index]["review_status"] = state
        if job["mode"] == "audit":
            report["summary"]["confirmed"] = sum(item.get("review_status") == "confirmed" for item in report["findings"])
        db.execute("UPDATE jobs SET report=? WHERE id=?", (json.dumps(report, ensure_ascii=False), key))
        dashboard.record(db, key, report)
        return {"review_status": state, "totals": dashboard.totals(db)}


@app.get("/api/audits/{job_id}/report")
def download(job_id: UUID, format: str = Query("md", pattern="^(md|json|zip)$")):
    job = get_job(str(job_id))
    if not job["report"]:
        raise HTTPException(409, "报告尚不可下载。")
    if job["mode"] == "threat" and format == "md":
        return PlainTextResponse(job["report"]["content"], media_type="text/markdown", headers={
            "Content-Disposition": 'attachment; filename="THREAT-MODEL.md"', "X-Content-Type-Options": "nosniff",
        })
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
        render = dashboard.controls_markdown if job["mode"] == "codeagent" else dashboard.imported_markdown
        content = render(job) if format == "md" else json.dumps(job, ensure_ascii=False, indent=2)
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
                "SELECT content FROM report_files WHERE job_id=? AND filename='architecture.md'", (job["id"],)
            ).fetchone()
        content = row["content"].decode("utf-8-sig") if row else ""
    else:
        raise HTTPException(404, "该任务没有架构报告。")
    if not content.strip():
        raise HTTPException(404, "这次审计没有可预览的 architecture.md。")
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
    raise HTTPException(404, "未导入该文件。")


if (WEB / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=WEB / "assets"), name="assets")


@app.get("/", include_in_schema=False)
def index():
    if (WEB / "index.html").is_file():
        return FileResponse(WEB / "index.html")
    return HTMLResponse("Run npm run build in frontend/ or use the Vite development server.", status_code=503)
