import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import publish_dashboard as report


class DashboardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.entry = root / "ENTRY.md"
        self.entry.write_text("old")
        self.draft = root / "draft"
        self.draft.write_text("Agent Foundry {{dashboard_snapshot}}")
        self.center = root / "center.html"
        self.center.write_text("marks.push('activity');function liveView(){")
        (root / "scripts").mkdir()
        (root / "scripts/quality_home.html").write_text("<body>\n</body>")
        self.table = root / "CHECKLIST.md"
        self.table.write_text("|编号 · 项目 · 状态 · 责任 · 工作组|关联|关闭条件|\n|---|---|---|\n"
                              "|1 · A · 进行中 · B · C|A|D|\n")
        self.data = dict(state="stale", projectName="Assistant 问数",
                         tasks=[["1 · A · 进行中 · B · C","A","D"]],
                         scopes=[dict(state="stale",scope="tests",evidence="private")])
        self.options = dict(center=self.center,entry=self.entry,root=root,
                            read=lambda:self.data,check=lambda path:None)

    def test_no_implicit_publish(self):
        for mode in ("resume", "chat", "save", "handoff", "open"):
            with self.assertRaises(ValueError):
                report.publish(mode, **self.options)
        self.assertFalse(self.center.with_suffix(".lock").exists())

    def test_repeat_change_and_handoff(self):
        self.assertEqual(report.verify(self.center,self.entry),"untracked")
        first = report.publish("manual", **self.options)
        self.assertNotIn("private", self.center.read_text())
        self.assertFalse(report.publish("manual", **self.options)["changed"])
        self.data["scopes"][0]["state"] = self.data["state"] = "passed"
        new = report.publish("handoff", self.draft, **self.options)
        self.assertNotEqual(new["version"],first["version"])
        self.assertIn(new["version"], self.entry.read_text())
        self.assertFalse(report.publish("handoff", self.draft, **self.options)["changed"])
        self.assertEqual(report.verify(self.center,self.entry),"matched")
        self.data["scopes"][0]["version"] = "later"
        report.publish("manual", **self.options)
        self.assertEqual(report.verify(self.center,self.entry),"different_version")
        self.entry.write_text("changed" + self.entry.read_text())
        self.assertEqual(report.verify(self.center,self.entry),"entry_changed")

    def test_distinct_receipts_same_state(self):
        first = report.publish("manual", **self.options)
        self.data["scopes"][0]["version"] = "new"
        self.assertNotEqual(first["version"], report.publish("manual", **self.options)["version"])

    def test_inconsistent_inputs(self):
        old = self.center.read_bytes()
        for field, bad in (("state","passed"), ("tasks",[]), ("scopes",[]), ("projectName","other")):
            with patch.dict(self.data,{field:bad}), self.assertRaises(ValueError):
                report.publish("manual", **self.options)
        self.assertEqual(old,self.center.read_bytes())

    def test_changed_during_check(self):
        self.options["check"] = lambda _: self.table.write_text("changed")
        with self.assertRaises(RuntimeError):
            report.publish("handoff",self.draft,**self.options)
        self.assertEqual("old",self.entry.read_text())

    def test_failed_entry_restores_report(self):
        old = self.center.read_bytes()
        replace = report.replace

        def fail(path, data):
            if path == self.entry:
                raise OSError("write failed")
            replace(path,data)

        with patch.object(report,"replace",fail), self.assertRaises(OSError):
            report.publish("handoff", self.draft, **self.options)
        self.assertEqual(old,self.center.read_bytes())
        self.assertEqual("old",self.entry.read_text())
