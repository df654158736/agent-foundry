"""Check the consumer from the actual standalone framework distribution."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from foundry.project import initialize
from scripts.package_release import build


class OfflineConsumer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        archive = build(self.root)
        with ZipFile(archive) as package:
            package.extractall(self.root)
        self.tools = self.root / archive.stem / "scripts/delivery"
        self.entry = (sys.executable, "-IB", self.tools / "flow.py")
        self.env = dict(HOME=str(self.root), XDG_DATA_HOME=str(self.root / "data"),
                        XDG_BIN_HOME=str(self.root / "bin"), PATH=os.environ["PATH"])

    def call(self, *args, ok=True, data=None):
        p = subprocess.run(args, cwd=self.root, env=self.env, input=data, text=True, capture_output=True)
        self.assertEqual(p.returncode == 0, ok, (args, p.stderr))
        if ok:
            return json.loads(p.stdout)

    def test_standalone(self):
        pin = self.call(*self.entry, "check")
        installed = self.call(*self.entry, "install")
        self.assertEqual((installed["framework"], installed["version"]), ("agent", pin["version"]))
        cli = self.root / "bin/delivery"
        self.call(cli, "--framework", "delivery", "--version", ok=False)
        project = self.root / "demo"
        initialize(project)
        subprocess.run(["git", "init", "-q", project], check=True)
        config = (project / ".delivery/project.json").read_text()
        self.assertEqual(self.call(cli, "--version", "--root", project), installed)
        self.call(cli, "bind", "--root", project, data=config)
        self.call(*self.entry, "--framework=delivery", "--version", ok=False)
        self.assertFalse((project / "scripts/delivery").exists())
        self.assertEqual(self.call(*self.entry, "status", "--root", project)["project"], project.name)
        self.assertNotIn("](../scripts/delivery/", (project / "docs/adopt.md").read_text())
        page = self.call(cli, "dashboard", "--root", project, "--no-open")
        self.assertEqual(self.call(cli, "verify", project, "--out", page), "matched")
        self.assertEqual(self.call(cli, "dashboard", "--refresh", "--root", project, "--no-open"), page)

    def test_install_preserves_an_existing_unrelated_entry(self):
        cli = self.root / "bin/delivery"
        cli.parent.mkdir()
        cli.write_text("existing launcher")
        self.call(*self.entry, "install", ok=False)
        self.assertEqual(cli.read_text(), "existing launcher")
        self.assertFalse((self.root / "data/codex-delivery/agent/active.json").exists())

    def test_invalid_pin_or_bytes(self):
        lock = self.tools / "core.lock.json"
        pin = json.loads(lock.read_text())
        for field, value in (("version", "99.0.0"), ("protocol", 99), ("source", "unknown")):
            lock.write_text(json.dumps({**pin, field: value}))
            self.call(*self.entry, "install", ok=False)
        lock.write_text(json.dumps(pin))
        with (self.tools / "core.zip").open("ab") as out:
            out.write(b"tampered")
        self.call(*self.entry, "install", ok=False)
        self.assertFalse((self.root / "data").exists())
