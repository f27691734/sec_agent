"""Data contracts for six-phase audit reports."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, field_validator, model_validator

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
