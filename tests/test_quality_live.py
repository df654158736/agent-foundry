import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from tempfile import TemporaryDirectory

from foundry.quality_run import digest
from scripts.quality_server import project_status, task_rows


def setup_project(base, name):
    root = base / name
    (root / "tests").mkdir(parents=True)
    (root / "pytest.ini").write_text("[pytest]\n")
    (root / "tests/test_example.py").write_text("def test_example(): assert True\n")
    baseline = base / "baseline.json"
    baseline.write_text(json.dumps(dict(nodes={"tests/test_example.py::test_example": "passed"},
                                        status=0, files=["tests/test_example.py"])))
    profile = base / (name + ".json")
    profile.write_text(json.dumps(dict(project=str(root), suite="tests", store=str(base / "store"),
                                       baseline=str(baseline), sha256=digest(baseline))))
    return name, str(profile), sys.executable


def execute(entry):
    name, profile, python = entry
    return subprocess.run([python, "-m", "pytest", "-q", "-p", "foundry.pytest_plugin", "tests"],
                          cwd=Path(profile).parent / name,
                          env=dict(os.environ, FOUNDRY_PYTEST_PROFILE=profile)).returncode


class LiveTest(unittest.TestCase):
    def test_checklist_refresh(self):
        with TemporaryDirectory() as path:
            source = Path(path) / "CHECKLIST.md"
            source.write_text("|1 研发|A|原条件|\n|F01|描述|反例|证据|\n")
            self.assertEqual(task_rows(source), [["1 研发", "A", "原条件"]])
            source.write_text("|10 · 示例 · 阻塞 · 研发 · 联调|B|相同输入复验|\n")
            self.assertEqual(task_rows(source), [["10 · 示例 · 阻塞 · 研发 · 联调", "B", "相同输入复验"]])

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires pytest")
    def test_project_isolation_and_freshness(self):
        from unittest.mock import patch
        with TemporaryDirectory() as path, patch.dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1])):
            base = Path(path)
            a, b = (setup_project(base, name) for name in ("first", "second"))
            self.assertEqual(execute(a), 0)
            self.assertEqual(project_status(b)["state"], "missing")
            self.assertEqual(execute(b), 0)
            self.assertEqual(execute(a), 0)
            row = project_status(a)["scopes"][0]
            self.assertTrue(row["comparison"]["same_inputs"])
            self.assertEqual(row["history_count"], 2)
            self.assertNotIn("evidence", row)
            (base / "first/tests/test_example.py").write_text("def test_example(): assert False\n")
            self.assertEqual(project_status(a)["state"], "stale")
            self.assertEqual(execute(a), 1)
            current = project_status(a)
            self.assertEqual(current["state"], "failed")
            self.assertFalse(current["scopes"][0]["comparison"]["same_inputs"])
            self.assertEqual(project_status(b)["state"], "passed")
