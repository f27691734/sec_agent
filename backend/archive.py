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

MIB = 1024 * 1024
UPLOAD_LIMIT = int(os.getenv("AUDIT_UPLOAD_MIB", "1024")) * MIB
EXPANDED_LIMIT = int(os.getenv("AUDIT_EXPANDED_MIB", "4096")) * MIB
FILE_LIMIT = int(os.getenv("AUDIT_FILE_MIB", "32")) * MIB
ENTRY_LIMIT = int(os.getenv("AUDIT_ENTRY_LIMIT", "100000"))
ARCHIVE_SUFFIXES = (".tar.gz", ".zip", ".tgz", ".tar")

# Imported results are data only. Never extract an archive into a working tree.
REPORT_FILES = (
    "findings.json", "run-metadata.json", "coverage-ledger.json", "standards-results.jsonl",
    "REPORT.md", "FINDINGS-DETAIL.md", "NEEDS-VALIDATION.md", "architecture.md",
)
REPORT_LIMIT = min(UPLOAD_LIMIT, 128 * MIB)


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


def report_files(data: bytes, zipped: bool) -> dict[str, bytes]:
    """Accept one run ZIP, the raw findings array or a mapping of output filenames to contents."""
    files = {}
    try:
        if zipped:
            with zipfile.ZipFile(io.BytesIO(data)) as bundle:
                parent = None
                total = 0
                if len(bundle.infolist()) > ENTRY_LIMIT:
                    raise ArchiveError("报告包内文件过多。")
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
                    if total > REPORT_LIMIT:
                        raise ArchiveError("报告解压后超过大小上限。")
                    files[name] = bundle.read(item)
        else:
            # Preserve the original bytes for a standalone findings.json.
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
        if sum(map(len, files.values())) > REPORT_LIMIT:
            raise ArchiveError("报告内容超过大小上限。")
        for name, raw in files.items():
            if name.endswith(".json") and len(raw) > 5 * MIB:
                raise ArchiveError(f"{name} 超过 5 MiB。")
            if name.endswith(".md"):
                raw.decode("utf-8")
    except ArchiveError:
        raise
    except (ValueError, OSError, RuntimeError, EOFError, RecursionError, zipfile.BadZipFile, zlib.error) as exc:
        raise ArchiveError("无法读取报告，请检查 ZIP 完整性及文件编码。") from exc
    return files


def safe_path(name: str) -> tuple[str, ...]:
    while name.startswith("./"):
        name = name[2:]
    parts = tuple(name.rstrip("/").split("/"))
    if (
        len(parts) > 24
        or any(
            part in {"", ".", "..", ".git"}
            or len(part.encode("utf-8", "surrogatepass")) > 240
            or re.search(r"[\\:\x00-\x1f\x7f]", part)
            for part in parts
        )
    ):
        raise ArchiveError("压缩包包含不受支持的文件路径。")
    return parts


class Extractor:
    def __init__(self, root: Path):
        self.root = root
        self.count = 0
        self.total = 0
        self.seen: set[tuple[str, ...]] = set()

    def entry(self, name: str, size: int, directory: bool) -> Path:
        parts = () if directory and name in {".", "./"} else safe_path(name)
        self.count += 1
        self.total += size
        if self.count > ENTRY_LIMIT or size > FILE_LIMIT or self.total > EXPANDED_LIMIT:
            raise ArchiveError("压缩包的文件数量或解压体积超出限制。")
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
                    if not item.is_dir():
                        with archive.open(item) as stream:
                            extractor.copy(stream, target, item.file_size)
        else:
            # Bound the entire tar stream, including metadata that tarfile reads itself.
            raw_tar = source
            if name.lower().endswith((".tgz", ".tar.gz")):
                raw_tar = source.with_suffix(".tar")
                with gzip.open(source, "rb") as stream, raw_tar.open("xb") as out:
                    inflated = 0
                    while chunk := stream.read(65536):
                        inflated += len(chunk)
                        if inflated > EXPANDED_LIMIT + 4 * MIB:
                            raise ArchiveError("压缩包的解压体积超出限制。")
                        out.write(chunk)
            with tarfile.open(raw_tar, mode="r:") as archive:
                for item in archive:
                    if not (item.isdir() or item.isreg()) or item.issparse():
                        raise ArchiveError("压缩包仅支持普通文件和目录。")
                    target = extractor.entry(item.name, item.size, item.isdir())
                    if item.isreg():
                        with archive.extractfile(item) as stream:
                            extractor.copy(stream, target, item.size)
    except (OSError, ValueError, EOFError, RuntimeError, zipfile.BadZipFile, tarfile.TarError) as error:
        if isinstance(error, ArchiveError):
            raise
        raise ArchiveError("无法读取压缩包。请检查格式与文件完整性。") from error
