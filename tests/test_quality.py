import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from foundry.evaluation import run
from foundry.project import extension, initialize, upgrade
from foundry.provenance import CONTEXT_FIELDS
from foundry.review import record
from foundry.quality import check_scorer, contract, impact
from foundry.verification import toolset, verify


class QualityTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = initialize(Path(directory.name) / "sample", example=True)
        self.spec, self.items = contract(self.root)
        self.caps = self.spec["capabilities"]

    def test_matrix(self):
        path = self.root / "evals/quality.json"
        for field, value in (("normal", "missing"), ("variant", "deleted"), ("allowed", " "), ("tools", [])):
            with self.subTest(field=field):
                broken = self.spec | {"capabilities": [self.caps[0] | {field: value}]}
                path.write_text(json.dumps(broken))
                with self.assertRaises(ValueError):
                    contract(self.root)

    def test_upgrade(self):
        new = upgrade(self.root, self.root.parent / "new")
        self.assertIn("quality verify", (new / "docs/quality.md").read_text())
        self.assertEqual(contract(new), (self.spec, self.items))
        self.assertEqual(check_scorer(new, self.caps, self.items), 4)

    def test_false_positive_oracle(self):
        (self.root / "evals/oracle.py").write_text("def assess(*args): return {'ok': True}")
        with self.assertRaisesRegex(ValueError, "wrong"):
            check_scorer(self.root, self.caps, self.items)

    def test_tools(self):
        spec = self.spec | {"target": "external", "tools": ["lookup_window", "disabled"]}
        policy = dict(kind="tool_policy", installed=spec["tools"], registered=spec["tools"],
                      selected=spec["selected"], bound=spec["selected"])
        event = dict(kind="model_input", tools=[dict(name="lookup_window")])
        self.assertEqual(toolset([policy, event], spec, 1), set())
        for events in ([event], [policy], [policy | {"bound": []}, event],
                       [policy, event, event | {"tools": []}],
                       [policy, event, dict(kind="tool_request", tool="disabled")],
                       [policy, event | {"tools": event["tools"] + [{"name": "extra"}]}]):
            with self.assertRaises(ValueError):
                toolset(events, spec, 1)

    def test_complete_and_unchanged(self):
        folder, ok = run(self.root, True)
        self.assertTrue(ok)
        self.assertEqual(verify(self.root, folder, "fixture", self.spec, self.items)["called"], ["lookup_window"])
        with self.assertRaisesRegex(ValueError, "模式"):
            verify(self.root, folder, "live", self.spec, self.items)
        (folder / "attempt-1/delivery.json").write_text("[]")
        with self.assertRaisesRegex(ValueError, "证据变更"):
            verify(self.root, folder, "fixture", self.spec, self.items)
        (self.root / "business/system.md").write_text("changed")
        with self.assertRaisesRegex(ValueError, "业务已变更"):
            verify(self.root, folder, "fixture", self.spec, self.items)

    def test_live_gate_with_mock_model_and_synthetic_reviews(self):
        context = self.root / "context.json"
        context.write_text(json.dumps(dict.fromkeys(CONTEXT_FIELDS, "test-reference")))
        with patch("foundry.evaluation.live_model", extension(self.root / "evals/simulation.py").make_model):
            folder, ok = run(self.root, False, context_path=context)
        self.assertTrue(ok)
        report = json.loads((folder / "run.json").read_text())
        with self.assertRaisesRegex(ValueError, "复核"):
            verify(self.root, folder, "live", self.spec, self.items)
        for i, key in enumerate(self.items, 1):
            (folder / f"attempt-{i}/test-review.txt").write_text("test")
            record(folder, report, dict(run=report["run"], case=key, revision=1,
                                       reviewer="synthetic", reason="unit test only",
                                       business="pass", delivery="pass", process="pass",
                                       efficiency="pass", evidence=["test-review.txt"]))
        verify(self.root, folder, "live", self.spec, self.items)
        (folder / "attempt-1/test-review.txt").write_text("changed")
        with self.assertRaisesRegex(ValueError, "复核"):
            verify(self.root, folder, "live", self.spec, self.items)

    def test_subset(self):
        folder, _ = run(self.root, True, "shift")
        with self.assertRaisesRegex(ValueError, "完整用例集"):
            verify(self.root, folder, "fixture", self.spec, self.items)

    def test_unmapped_change_requires_all(self):
        def git(*args):
            subprocess.run(["git", "-C", self.root, *args], check=True, capture_output=True)
        git("init")
        git("add", ".")
        git("-c", "user.name=test", "-c", "user.email=test@example.org", "commit", "-m", "base")
        (self.root / "unknown").touch()
        (self.root / "business/system.md").write_text("test")
        result = impact(self.root, self.caps, "HEAD")
        self.assertEqual(result["unmapped"], ["unknown"])
        self.assertEqual(result["changed"]["business/system.md"], ["window"])
        self.assertEqual(result["retest"], ["window"])
