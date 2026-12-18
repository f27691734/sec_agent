import errno
import gzip
import io
import json
import math
import os
import re
import stat
import tarfile
import zipfile
import zlib
from pathlib import Path
from typing import BinaryIO

MIB = 1024 * 1024


def quota(name: str, unit: int = 1) -> int:
    """Zero means no application quota. Honour explicit deployment settings."""
    value = int(os.getenv(name) or "0")
    if value < 0:
        raise ValueError(f"{name} must be non-negative")
    return value * unit


UPLOAD_LIMIT = quota("AUDIT_UPLOAD_MIB", MIB)
EXPANDED_LIMIT = quota("AUDIT_EXPANDED_MIB", MIB)
FILE_LIMIT = quota("AUDIT_FILE_MIB", MIB)
ENTRY_LIMIT = quota("AUDIT_ENTRY_LIMIT")
ARCHIVE_SUFFIXES = (".tar.gz", ".zip", ".tgz", ".tar")

# Imported results are data only. Never extract an archive into a working tree.
REPORT_FILES = (
    "findings.json", "run-metadata.json", "coverage-ledger.json", "standards-results.jsonl",
    "REPORT.md", "FINDINGS-DETAIL.md", "NEEDS-VALIDATION.md", "architecture.md",
)
REPORT_LIMIT = quota("AUDIT_REPORT_MIB", MIB)


class ArchiveError(ValueError):
    pass


def report_json(data: bytes, filename: str):
    def unique_fields(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError
        return result

    def invalid_constant(_):
        raise ValueError

    def finite_float(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError
        return number

    try:
        return json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique_fields,
                          parse_constant=invalid_constant, parse_float=finite_float)
    except (ValueError, RecursionError) as exc:
        raise ArchiveError(f"{filename} 含无效 JSON、重复字段或非 UTF-8 文本。") from exc


def report_files(data: bytes | BinaryIO, zipped: bool) -> dict[str, bytes]:
    """Accept one run ZIP, the raw findings array or a mapping of output filenames to contents."""
    files = {}
    try:
        if zipped:
            with zipfile.ZipFile(io.BytesIO(data) if isinstance(data, bytes) else data) as bundle:
                parent = None
                total = 0
                if ENTRY_LIMIT and len(bundle.infolist()) > ENTRY_LIMIT:
                    raise ArchiveError(f"报告包条目数超过 AUDIT_ENTRY_LIMIT（{ENTRY_LIMIT}）。")
                for item in bundle.infolist():
                    if item.is_dir():
                        continue
                    parts = safe_path(item.filename)
                    name = parts[-1]
                    if name not in REPORT_FILES or "__MACOSX" in parts:
                        continue
                    if name in files or (parent is not None and parts[:-1] != parent):
                        raise ArchiveError("请一次只导入一个审计目录，且每种文件只保留一份。")
                    parent = parts[:-1]
                    if item.flag_bits & 1 or stat.S_IFMT(item.external_attr >> 16) not in {0, stat.S_IFREG}:
                        raise ArchiveError("报告文件必须为未加密的普通文件。")
                    total += item.file_size
                    if REPORT_LIMIT and total > REPORT_LIMIT:
                        raise ArchiveError(f"报告解压后超过 AUDIT_REPORT_MIB（{REPORT_LIMIT // MIB} MiB）。")
                    files[name] = bundle.read(item)
        else:
            # Preserve the original bytes for a standalone findings.json.
            if not isinstance(data, bytes):
                data = data.read()
            if data.decode("utf-8-sig").lstrip().startswith("["):
                files["findings.json"] = data
            else:
                values = report_json(data, "报告")
                if not isinstance(values, dict) or not values.keys() <= set(REPORT_FILES):
                    raise ArchiveError("请按审计输出文件名提交报告，或直接提交 findings.json 数组。")
                for name, content in values.items():
                    if not isinstance(content, str):
                        if name.endswith(".json"):
                            content = json.dumps(content, ensure_ascii=False, allow_nan=False)
                        elif name.endswith(".jsonl") and isinstance(content, list):
                            content = "\n".join(json.dumps(row, ensure_ascii=False, allow_nan=False) for row in content)
                        else:
                            raise ArchiveError(f"{name} 内容格式错误。")
                    files[name] = content.encode()
        if "findings.json" not in files:
            raise ArchiveError("缺少 findings.json，请选择同一次审计的输出文件。")
        if REPORT_LIMIT and sum(map(len, files.values())) > REPORT_LIMIT:
            raise ArchiveError(f"报告内容超过 AUDIT_REPORT_MIB（{REPORT_LIMIT // MIB} MiB）。")
        for name, raw in files.items():
            if name.endswith(".md"):
                raw.decode("utf-8")
    except ArchiveError:
        raise
    except (ValueError, OSError, RuntimeError, EOFError, RecursionError, zipfile.BadZipFile, zlib.error) as exc:
        raise ArchiveError("无法读取报告，请检查 ZIP 完整性及文件编码。") from exc
    return files


def safe_path(name: str, *, skip_git: bool = False) -> tuple[str, ...]:
    while name.startswith("./"):
        name = name[2:]
    parts = tuple(name.rstrip("/").split("/"))
    if any(part in {"", ".", ".."} or re.search(r"[\\:\x00-\x1f\x7f]", part) for part in parts):
        raise ArchiveError("压缩包包含不受支持的文件路径。")
    if any(part.casefold() == ".git" for part in parts):
        if skip_git:
            return ()
        raise ArchiveError("压缩包包含不受支持的文件路径。")
    return parts


class Extractor:
    def __init__(self, root: Path):
        self.root = root
        self.count = 0
        self.total = 0
        self.seen: set[tuple[str, ...]] = set()

    def entry(self, name: str, size: int, directory: bool) -> Path | None:
        root_entry = directory and name in {".", "./"}
        parts = () if root_entry else safe_path(name, skip_git=True)
        self.count += 1
        if ENTRY_LIMIT and self.count > ENTRY_LIMIT:
            raise ArchiveError(f"压缩包条目数超过 AUDIT_ENTRY_LIMIT（{ENTRY_LIMIT}，含目录）。")
        if not parts and not root_entry:
            return None
        self.total += size
        if FILE_LIMIT and size > FILE_LIMIT:
            raise ArchiveError(f"单个文件为 {size} 字节，超过 AUDIT_FILE_MIB（{FILE_LIMIT // MIB} MiB）。")
        if EXPANDED_LIMIT and self.total > EXPANDED_LIMIT:
            raise ArchiveError(f"解压内容超过 AUDIT_EXPANDED_MIB（{EXPANDED_LIMIT // MIB} MiB）。")
        if size < 0 or parts in self.seen:
            raise ArchiveError("压缩包包含重复或无效的文件条目。")
        self.seen.add(parts)
        target = self.root.joinpath(*parts)
        if directory:
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
        return target

    def copy(self, stream, target: Path, size: int) -> None:
        with target.open("xb") as out:
            remaining = size
            while remaining:
                chunk = stream.read(min(65536, remaining))
                if not chunk:
                    raise ArchiveError("压缩包条目的实际长度与声明不符。")
                out.write(chunk)
                remaining -= len(chunk)
            if stream.read(1):
                raise ArchiveError("压缩包条目的实际长度与声明不符。")


def unpack(source: Path, root: Path, name: str) -> None:
    root.mkdir(mode=0o700)
    extractor = Extractor(root)
    try:
        if name.lower().endswith(".zip"):
            with zipfile.ZipFile(source) as archive:
                for item in archive.infolist():
                    kind = stat.S_IFMT(item.external_attr >> 16)
                    if kind not in {0, stat.S_IFREG, stat.S_IFDIR} or item.flag_bits & 1:
                        raise ArchiveError("压缩包仅支持普通文件和目录，且须为未加密格式。")
                    target = extractor.entry(item.filename, item.file_size, item.is_dir())
                    if target is not None and not item.is_dir():
                        with archive.open(item) as stream:
                            extractor.copy(stream, target, item.file_size)
        else:
            # Process the tar in one pass without materializing another copy on disk.
            compressed = name.lower().endswith((".tgz", ".tar.gz"))
            with (gzip.open(source, "rb") if compressed else source.open("rb")) as raw:
                with tarfile.open(fileobj=raw, mode="r|") as archive:
                    for item in archive:
                        if not (item.isdir() or item.isreg()) or item.issparse():
                            raise ArchiveError("压缩包仅支持普通文件和目录。")
                        target = extractor.entry(item.name, item.size, item.isdir())
                        if target is not None and item.isreg():
                            with archive.extractfile(item) as stream:
                                extractor.copy(stream, target, item.size)
                # Consume the trailer so gzip still verifies CRC and stream length.
                if compressed:
                    while raw.read(65536):
                        pass
    except (OSError, ValueError, EOFError, RuntimeError, zipfile.BadZipFile, tarfile.TarError, zlib.error) as error:
        if isinstance(error, ArchiveError):
            raise
        if getattr(error, "errno", None) in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)):
            raise ArchiveError("解压目录的可用空间或磁盘配额不足。") from error
        if getattr(error, "errno", None) == errno.ENAMETOOLONG:
            raise ArchiveError("解压路径超过服务器文件系统支持的长度。") from error
        raise ArchiveError("无法读取压缩包。请检查格式与文件完整性。") from error
