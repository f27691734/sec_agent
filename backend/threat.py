"""Local, editable threat-model worksheets. Never execute project files."""

import re
from collections import Counter
from pathlib import Path

from .archive import ArchiveError
from .dashboard import md_text

MAX_DOCUMENT = 256 * 1024
LOCATIONS = ("THREAT-MODEL.md", "docs/threat-model.md", "docs/security/threat-model.md",
             ".security/threat-model.md")
IGNORED = {"node_modules", "vendor", "third_party", "test", "tests", "__tests__", "fixtures"}


def existing_model(root: Path, paths: list[Path]) -> Path | None:
    for location in LOCATIONS:
        if (root / location).is_file():
            return root / location
    options = [p for p in paths if re.fullmatch(r"threat[ _-]?model\.(?:md|markdown|txt)", p.name, re.I)
               and IGNORED.isdisjoint(p.relative_to(root).parts[:-1])]
    return min(options, key=lambda p: (len(p.parts), p.as_posix()), default=None)


def draft(root: Path, paths: list[Path], project: str) -> dict:
    original = existing_model(root, paths)
    if original:
        if original.stat().st_size > MAX_DOCUMENT:
            raise ArchiveError("已有威胁模型超过 256 KiB。")
        try:
            content = original.read_text(encoding="utf-8-sig")
        except UnicodeError as exc:
            raise ArchiveError("威胁模型须为 UTF-8 文本。") from exc
        if not content.strip() or "\0" in content:
            raise ArchiveError("已有威胁模型为空或含非法字符。")
        return {"content": content, "original_path": original.relative_to(root).as_posix(),
                "original": content, "revision": 1}

    files = [p.relative_to(root) for p in paths if IGNORED.isdisjoint(p.relative_to(root).parts[:-1])]
    groups = Counter(p.parts[0] if len(p.parts) > 1 else "." for p in files)
    manifests = sorted({p.name for p in files if p.name in {
        "package.json", "go.mod", "Cargo.toml", "pom.xml", "pyproject.toml", "requirements.txt",
        "Dockerfile", "build.gradle", "Gemfile", "composer.json",
    }})
    sections = [
        "# " + md_text(project) + " · 威胁模型草稿", "",
        "> 根据目录清单整理。标记 (assumed) 的内容需由项目负责人核实。", "",
        "## System", "", f"清单包含 {len(files)} 个文件。请补充业务用途、部署边界和外部依赖。",
        "项目清单文件：" + ("、".join(manifests) or "未识别") + "。", "",
        "## Principals", "", "- (assumed) 业务用户、维护人员。请核实各自的权限和身份来源。", "",
        "## Assets", "", "- (assumed) 业务数据、身份信息和服务配置。请标注责任人及保密要求。", "",
        "## Wanted", "", "- (assumed) 重点保障数据访问边界及关键操作的可追溯性。", "",
        "## Not wanted", "", "<!-- 仅填写负责人明确排除的范围及理由。 -->", "",
        "## Validation", "", "- 请注明负责人接受的设计依据、审批记录和验收条件。", "",
        "## Surfaces", "", "以下为目录清单，需确认每个组件的实际职责和数据流向。", "",
        "| 路径 | 文件数 | 信任边界 |", "| --- | ---: | --- |",
    ]
    for folder, count in sorted(groups.items(), key=lambda x: (-x[1], x[0]))[:50]:
        sections.append(f"| {md_text(folder)} | {count} | 待确认 |")
    if len(groups) > 50:
        sections.extend(["", f"另有 {len(groups) - 50} 个目录未列出。"])
    sections.extend(["", "## Global invariants", "",
                     "- (assumed) 每类数据的访问均需符合已批准的权限范围。请注明负责组件。", ""])
    return {"content": "\n".join(sections), "original_path": None, "original": None, "revision": 1}
