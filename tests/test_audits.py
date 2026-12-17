import io
import tarfile
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from backend.archive import ArchiveError, safe_path, unpack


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
            self.assertEqual((root / "unpacked/app.py").read_bytes(), contents)
