import hashlib
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from scripts import restore_snapshot


class RestoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.archive = root / "new.zip"
        self.target = root / ".runs/handoff"
        location = patch.object(restore_snapshot, "__file__", str(root / "scripts/restore_snapshot.py"))
        location.start()
        self.addCleanup(location.stop)
        self.digest = self.fixture("v1")

    def fixture(self, version):
        digest = hashlib.sha256(b"example").hexdigest()
        with ZipFile(self.archive, "w") as z:
            z.writestr("ENTRY.md", f"example\n<!-- foundry-handoff v1 {digest} -->\n")
            z.writestr("center.html", '\nconst published={"version":"' + version + '"}\n</script>')
            z.writestr("SPEC.md", "example")
            z.writestr("CHECKLIST.md", "example")
        return hashlib.sha256(self.archive.read_bytes()).hexdigest()

    def restore(self, *args):
        with patch.object(sys, "argv", ["restore_snapshot.py", *args]):
            restore_snapshot.main()

    def test_digest_and_no_overwrite(self):
        with self.assertRaisesRegex(SystemExit, "Unexpected"):
            self.restore(str(self.archive))
        self.assertFalse(self.target.exists())
        self.restore(str(self.archive), "--sha256", self.digest)
        with self.assertRaisesRegex(SystemExit, "preserved"):
            self.restore(str(self.archive), "--sha256", self.digest)

    def test_invalid_snapshot_does_not_block_retry(self):
        digest = self.fixture("other")
        with self.assertRaisesRegex(SystemExit, "do not match"):
            self.restore(str(self.archive), "--sha256", digest)
        self.assertFalse(self.target.exists())

    def test_remote_port(self):
        def copy(command, check):
            self.assertTrue(check)
            self.assertEqual(command[:-1], ["scp", "-P", "2222", "--", "user@host:file.zip"])
            shutil.copyfile(self.archive, command[-1])

        with patch.object(restore_snapshot.subprocess, "run", side_effect=copy):
            self.restore("--port", "2222", "user@host:file.zip", "--sha256", self.digest)
        self.assertTrue((self.target / "ENTRY.md").is_file())
