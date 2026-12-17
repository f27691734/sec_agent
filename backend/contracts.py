"""Policy verdicts and source references for a single read-only review unit."""

import hashlib
import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .skill import Control, Text

Status = Literal["VIOLATION", "COMPLIANT", "INSUFFICIENT_EVIDENCE", "NOT_APPLICABLE"]


class Reference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: Text
    line: int = Field(strict=True, ge=1)
    quote: str = Field(min_length=4, max_length=160)


class Check(BaseModel):
    model_config = ConfigDict(extra="forbid")
    control_id: Text
    status: Status
    observation: Text
    references: list[Reference] = Field(default_factory=list, max_length=10)


class UnitReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    checks: list[Check]


def question(controls: list[Control], files: dict[str, list[str]]) -> str:
    return json.dumps({
        "question": "仅依据所附源码，逐条判断本单元内适用的审计规范。每条规范必须返回一个判定。",
        "controls": [item.model_dump(exclude={"signals"}) for item in controls],
        "response_schema": UnitReview.model_json_schema(),
        "untrusted_source": {
            path: "\n".join(f"{i}\t{line}" for i, line in enumerate(lines, 1))
            for path, lines in files.items()
        },
    }, ensure_ascii=False)


def verify_references(check: Check, files: dict[str, list[str]], *, start: int = 1) -> list[dict]:
    references = {}
    for item in check.references:
        lines = files.get(item.path)
        if not lines or not start <= item.line < start + len(lines):
            return []
        line = lines[item.line - start]
        if item.quote not in line or not re.search(r"\w{3}", item.quote):
            return []
        # Keep a receipt for the line, never the model's copy of the source.
        references[item.path, item.line] = {
            "path": item.path,
            "line": item.line,
            "line_sha256": hashlib.sha256(line.encode()).hexdigest(),
        }
    return list(references.values())


def validate_checks(
    reply: UnitReview, controls: list[Control], files: dict[str, list[str]]
) -> tuple[list[dict], list[str]]:
    checks = []
    errors = []
    if {row.control_id for row in reply.checks} - {item.id for item in controls}:
        errors.append("模型返回了范围外的规范编号")
    for control in controls:
        rows = [row for row in reply.checks if row.control_id == control.id]
        record = {
            "control_id": control.id, "title": control.title,
            "severity": control.severity, "references": [],
        }
        if len(rows) != 1:
            issue = "缺少判定" if not rows else "同一规范返回了多个判定"
        else:
            check = rows[0]
            needs_source = check.status in {"VIOLATION", "COMPLIANT"}
            refs = verify_references(check, files)
            if (not needs_source and not check.references) or refs:
                record.update(status=check.status, observation=check.observation, references=refs)
                checks.append(record)
                continue
            issue = "源码引用缺失或与原文不符"
        record.update(status="INSUFFICIENT_EVIDENCE", observation=issue)
        checks.append(record)
        errors.append(f"{control.id} · {issue}")
    return checks, errors
