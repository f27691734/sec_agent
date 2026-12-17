"""Contracts for policy review units and previously generated audit reports."""

import hashlib
import json
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, field_validator, model_validator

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


def verify_references(check: Check, files: dict[str, list[str]]) -> list[dict]:
    references = {}
    for item in check.references:
        lines = files.get(item.path)
        if not lines or item.line > len(lines):
            return []
        line = lines[item.line - 1]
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


# sn0w1e_skill audit output (16b7c53). These are data contracts only.
Prose = Annotated[str, StringConstraints(min_length=1, pattern=r"\S")]
Level = Literal["critical", "high", "medium", "low", "informational"]
Line = Annotated[int, Field(ge=1, le=2**53 - 1)]


class ReportObject(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class Evidence(ReportObject):
    file: Prose
    line: Line
    description: Prose


class Trace(Evidence):
    kind: Literal["entrypoint", "propagation", "sink"]
    scope: Prose


class Condition(ReportObject):
    kind: Literal["authentication_level", "authorization_role", "user_interaction", "system_configuration",
                  "network_routing", "environmental_dependency", "data_state", "timing_dependency",
                  "third_party_dependency"]
    description: Prose


class Rating(ReportObject):
    score: Level
    reason: Prose


class Confidence(ReportObject):
    score: Literal["low", "medium", "high"]
    reason: Prose


class Severity(ReportObject):
    likelihood: Rating
    impact: Rating
    overall_severity: Level

    @model_validator(mode="after")
    def impact_cap(self):
        levels = ("informational", "low", "medium", "high", "critical")
        if levels.index(self.overall_severity) > levels.index(self.impact.score):
            raise ValueError("等级超过影响上限")
        return self


class Finding(ReportObject):
    fingerprint: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]*$")
    title: Prose
    description: Prose
    trace: list[Trace] = Field(min_length=1)
    evidence: list[Evidence] = Field(min_length=1)

    @field_validator("trace")
    @classmethod
    def trace_order(cls, items):
        kinds = [item.kind for item in items]
        if len(items) == 1:
            if kinds[0] == "propagation":
                raise ValueError("单条路径应为入口或终点")
        elif kinds != ["entrypoint", *(["propagation"] * (len(items) - 2)), "sink"]:
            raise ValueError("路径顺序无效")
        return items

    @field_validator("trace", "evidence", "conditions", "blockers", check_fields=False)
    @classmethod
    def unique_items(cls, items):
        if len(set(items)) != len(items):
            raise ValueError("重复条目")
        return items


class StaticFinding(Finding):
    verdict: Literal["static_confirmed"]
    root_cause: Prose
    intended_behavior: Prose
    conditions: list[Condition]
    severity: Severity
    confidence: Confidence


class PendingFinding(Finding):
    verdict: Literal["needs_validation"]
    claimed_root_cause: Prose
    blockers: list[Prose] = Field(min_length=1)


class RejectedFinding(Finding):
    verdict: Literal["rejected"]
    claimed_root_cause: Prose
    reason: Prose


AuditFinding = Annotated[StaticFinding | PendingFinding | RejectedFinding, Field(discriminator="verdict")]
FINDINGS = TypeAdapter(Annotated[list[AuditFinding], Field(max_length=1000)])


class RunMetadata(BaseModel):
    model_config = ConfigDict(strict=True)
    repo: Prose | None = None
    run_id: str | int | None = None
    profile: Literal["quick", "standard", "deep"] | None = None
    source_ref: str | dict | None = None
    scope_paths: list[Prose] = Field(default_factory=list)
    run_status: Literal["complete", "incomplete", "in_progress", "completed"] | None = None
    incomplete_reason: str | None = None


class CoverageUnit(BaseModel):
    model_config = ConfigDict(strict=True)
    coverage_id: Prose
    status: Literal["planned", "in_progress", "covered", "candidate", "blocked",
                    "deferred", "out_of_scope", "not_applicable"]
    starting_paths: list[Prose] = Field(default_factory=list)
    reviewed_paths: list[Prose] = Field(default_factory=list)
    unresolved: list[Prose] = Field(default_factory=list)


LEDGER = TypeAdapter(Annotated[list[CoverageUnit], Field(max_length=10000)])


class Deviation(ReportObject):
    line: Line
    fact: Prose


class RuleDecision(ReportObject):
    status: Literal["pass", "fail", "uncertain", "not_applicable", "pending"]
    basis: Prose
    deviations: list[Deviation]
    missing: list[Prose]


class StandardsHeader(ReportObject):
    policy_sha256: str = Field(pattern="^[a-f0-9]{64}$")
    scope: list[Prose]
    rules: list[Prose]


class StandardsRow(ReportObject):
    path: Prose
    sha256: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")
    start: Line | None = None
    end: Line | None = None
    agent_id: Prose | None = None
    verified_by: Prose | None = None
    checks: dict[str, RuleDecision] = Field(default_factory=dict)
    empty: bool = False
    classification: Literal["non-utf8", "contains-nul"] | None = None
    non_text_reason: Prose | None = None
    gap: Prose | None = None
