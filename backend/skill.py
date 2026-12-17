"""Adapter for a pinned, unmodified Cloudflare skill and server-owned controls."""

import hashlib
import json
import os
import subprocess
import zipfile
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, ValidationError

ROOT = Path(__file__).resolve().parents[1]
REVISION, DIGEST = (ROOT / "scripts/skill.lock").read_text().split()
SKILL_NAME = "security-audit"
PLANNER = ROOT / "deploy/offline/planner.zip"
SKILL_TARGET = Path("skills") / SKILL_NAME
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Signal = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]{1,50}$")]


class ReviewError(RuntimeError):
    """An error safe to display to a caller."""


class Control(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Z][A-Z0-9_-]{0,47}$")
    title: Text
    requirement: Text
    exceptions: Text | None = None
    severity: Literal["critical", "high", "medium", "low"]
    signals: list[Signal] = Field(default_factory=list, max_length=32)


def load_controls() -> dict[str, Control]:
    paths = [ROOT / "knowledge/controls.json"]
    if extra := os.getenv("AUDIT_CONTROLS_FILE"):
        paths.append(Path(extra))
    controls = {}
    for path in paths:
        try:
            items = TypeAdapter(list[Control]).validate_json(path.read_bytes())
        except (OSError, ValidationError) as exc:
            raise ReviewError("无法读取审查规范，请核对服务端 JSON 文件及字段。") from exc
        for item in items:
            if item.id in controls:
                raise ReviewError(f"规范编号重复：{item.id}")
            controls[item.id] = item
    if not any(not item.signals for item in controls.values()):
        raise ReviewError("至少需要一条适用于全部单元的规范。")
    return controls


def install_skill(agent_dir: Path) -> Path:
    """Verify the offline snapshot before running its file planner."""
    target = agent_dir / SKILL_TARGET
    try:
        # Only the pinned, server-supplied archive is unpacked here. Its tree
        # must match the original lock before any Node code can run.
        with zipfile.ZipFile(PLANNER) as bundle:
            bundle.extractall(agent_dir)
        digest = hashlib.sha256()
        for entry in sorted(target.rglob("*"), key=lambda p: p.relative_to(target).parts):
            if entry.is_symlink():
                raise ReviewError("技能快照含符号链接。")
            if entry.is_file():
                digest.update(entry.relative_to(target).as_posix().encode() + b"\0")
                digest.update(hashlib.sha256(entry.read_bytes()).digest())
    except (OSError, zipfile.BadZipFile) as exc:
        raise ReviewError("无法准备 Cloudflare 技能快照。") from exc
    if digest.hexdigest() != DIGEST:
        raise ReviewError("Cloudflare 技能内容与固定版本不符，请检查安装。")
    return target


def plan_units(source: Path, skill: Path, controls: dict[str, Control]) -> dict:
    workspace = source.parent
    destination = workspace / "plan"
    # Native org-context selects the IDs. Resolve full definitions from the
    # immutable policy set, so a truncated topic cannot lose its exceptions.
    topics = ["# Approved controls"]
    for control in controls.values():
        if control.signals:
            topics.extend([f"## {control.id}", "Signals: " + ", ".join(control.signals), control.id])
    context = workspace / "controls.md"
    context.write_text("\n\n".join(topics), encoding="utf-8")
    try:
        result = subprocess.run(
            ["node", str(skill / "unit-review/plan-units.cjs"),
             "--repo", str(source), "--out", str(destination), "--no-threat-model",
             "--org-context", str(context), "--max-files", "8", "--max-bytes", "24000"],
            cwd=workspace, capture_output=True, timeout=60,
            env={"PATH": os.environ["PATH"], "GIT_CEILING_DIRECTORIES": str(workspace)},
        )
        if result.returncode == 10:
            raise ReviewError("软件包中没有可审查的源代码。")
        if result.returncode:
            raise ReviewError("Cloudflare 审计规划失败。")
        plan = json.loads((destination / "plan.json").read_bytes())
    except subprocess.TimeoutExpired as exc:
        raise ReviewError("Cloudflare 审计规划超时。") from exc
    except (OSError, ValueError) as exc:
        raise ReviewError("无法读取 Cloudflare 规划结果。") from exc
    if plan.get("org_context", {}).get("skipped"):
        raise ReviewError("Cloudflare 无法解析部分审查规范。")
    return plan
