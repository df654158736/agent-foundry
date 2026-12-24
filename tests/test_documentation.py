"""Public navigation and release checks, also runnable without pytest."""
import re
import tempfile
import tomllib
import unittest
from pathlib import Path
from zipfile import ZipFile

from foundry import __version__
from scripts.package_release import build

ROOT = Path(__file__).resolve().parents[1]


class DocumentationTests(unittest.TestCase):
    def test_versions_and_entrypoints(self):
        meta = tomllib.loads((ROOT / "pyproject.toml").read_text())
        self.assertEqual(meta["project"]["version"], __version__)
        for file in ("README.md", "docs/operations.md"):
            title = (ROOT / file).read_text().splitlines()[0]
            self.assertEqual(title.split()[-1].removeprefix("v"), __version__)
        for file in ("README.md", "AGENTS.md"):
            self.assertIn("(ENTRY.md)", (ROOT / file).read_text())
        readme = (ROOT / "README.md").read_text()
        self.assertIn("(gauge/README.md)", readme)
        self.assertNotIn("无页面", readme)

    def test_local_links(self):
        for name in ("README.md", "AGENTS.md", "ENTRY.md", "docs/operations.md",
                     "docs/adopt.md", "gauge/README.md"):
            page = ROOT / name
            text = re.sub(r"\x60\x60\x60.*?\x60\x60\x60", "", page.read_text(), flags=re.S)
            for link in re.findall(r"\[[^\]\n]+\]\(([^)\n]+)\)", text):
                if "://" in link:
                    continue
                path, _, fragment = link.partition("#")
                target = page.parent / path if path else page
                with self.subTest(page=name, link=link):
                    self.assertTrue(target.exists())
                    if fragment:
                        titles = re.findall(r"^#+ (.+)$", target.read_text(), re.M)
                        anchors = {re.sub(r"[^\w -]", "", t.lower()).replace(" ", "-") for t in titles}
                        self.assertIn(fragment, anchors)

    def test_release_contents(self):
        with tempfile.TemporaryDirectory() as folder, ZipFile(build(Path(folder))) as archive:
            paths = {item.split("/", 1)[1] for item in archive.namelist()}
            for item in ("ENTRY.md", "gauge/README.md", "scripts/restore_snapshot.py",
                         "scripts/publish_dashboard.py", "scripts/check_dashboard.cjs",
                         "scripts/delivery/flow.py", "scripts/delivery/maintenance.py",
                         "scripts/delivery/board.html", "scripts/delivery/GUIDE.md"):
                self.assertIn(item, paths)
            self.assertFalse(any(p.startswith(("gauge/packages/", ".runs/")) for p in paths))
