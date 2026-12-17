import gzip
import os
import re
import stat
import tarfile
import zipfile
from pathlib import Path

MIB = 1024 * 1024
UPLOAD_LIMIT = int(os.getenv("AUDIT_UPLOAD_MIB", "1024")) * MIB
EXPANDED_LIMIT = int(os.getenv("AUDIT_EXPANDED_MIB", "4096")) * MIB
FILE_LIMIT = int(os.getenv("AUDIT_FILE_MIB", "32")) * MIB
ENTRY_LIMIT = int(os.getenv("AUDIT_ENTRY_LIMIT", "100000"))
ARCHIVE_SUFFIXES = (".tar.gz", ".zip", ".tgz", ".tar")


class ArchiveError(ValueError):
    pass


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
