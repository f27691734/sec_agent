"""Keep only counts and opaque job IDs beyond the report retention period."""

import json
import logging
import sqlite3


def record(db: sqlite3.Connection, job_id: str, report: dict):
    files = len(report.get("reviewed", []))
    lines = report.get("reviewed_lines") if files else 0
    findings = report.get("findings") or report.get("six_phase_findings", [])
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
    return dict(db.execute("""
        SELECT COALESCE(SUM(files), 0) AS files,
               COALESCE(SUM(lines), 0) AS lines,
               COALESCE(SUM(found), 0) AS found,
               COALESCE(SUM(confirmed), 0) AS confirmed,
               COALESCE(SUM(CASE WHEN lines IS NULL THEN files ELSE 0 END), 0) AS files_without_lines
        FROM audit_counts
    """).fetchone())
