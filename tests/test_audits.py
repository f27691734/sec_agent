import io
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from backend import archive
from backend.archive import ArchiveError, Extractor, safe_path, unpack


def source_archive():
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("project/app.py", 'def greet():\n    return "hello"\n')
    return buffer.getvalue()


class ArchiveTests(unittest.TestCase):
    def test_path_rules(self):
        self.assertEqual(safe_path("./project/app.py"), ("project", "app.py"))
        for path in ("/absolute.py", "pkg/../app.py", "pkg/.git/config"):
            with self.subTest(path=path), self.assertRaises(ArchiveError):
                safe_path(path)

    def test_tar_created_from_current_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "test.tgz"
            with tarfile.open(source, "w:gz") as archive:
                folder = tarfile.TarInfo(".")
                folder.type = tarfile.DIRTYPE
                archive.addfile(folder)
                item = tarfile.TarInfo("./app.py")
                contents = b"print('hello')\n"
                item.size = len(contents)
                archive.addfile(item, io.BytesIO(contents))
            unpack(source, root / "unpacked", "test.tgz")
            self.assertFalse(source.with_suffix(".tar").exists())
            self.assertEqual((root / "unpacked/app.py").read_bytes(), contents)

    def test_no_default_caps_and_distinct_optional_errors(self):
        self.assertEqual((archive.UPLOAD_LIMIT, archive.FILE_LIMIT, archive.EXPANDED_LIMIT,
                          archive.ENTRY_LIMIT, archive.REPORT_LIMIT), (0, 0, 0, 0, 0))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            ext = Extractor(root)
            ext.count, ext.total = 100000, 4096 * archive.MIB
            long_path = "d/" * 26 + "x" * 244
            self.assertEqual(ext.entry(long_path, 33 * archive.MIB, False), root / long_path)
            for key in ("ENTRY_LIMIT", "FILE_LIMIT", "EXPANDED_LIMIT"):
                with self.subTest(key=key), patch.object(archive, key, 1):
                    with self.assertRaisesRegex(ArchiveError, key.split("_")[0]):
                        ext.entry("a", 3, False)

    def test_git_metadata_skipped_without_relaxing_path_safety(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            src = root / "project.zip"
            with ZipFile(src, "w") as z:
                z.writestr("project/.git/config", "private")
                z.writestr("project/app.py", "sample")
            unpack(src, root / "out", src.name)
            self.assertFalse((root / "out/project/.git").exists())
            self.assertEqual((root / "out/project/app.py").read_text(), "sample")
            with self.assertRaises(ArchiveError):
                safe_path("project/.git/../../outside", skip_git=True)
