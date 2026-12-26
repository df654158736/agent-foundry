"""Independent counterexamples for new evidence and interaction seams."""
import json
from pathlib import Path
import tempfile
import unittest

from foundry.evaluation import run, compare, cases
from foundry.project import initialize, upgrade
from foundry.provenance import resource_summary
from foundry.review import complete_run, record, latest, accepted
from scripts.prove_iteration import demonstrate


class IterationContracts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def context(self, label):
        p = self.root / (label + ".json")
        p.write_text(json.dumps({"data": label, "identity_scope": "fixture-scope",
                                 "model_config": "fixture", "dependencies": "local",
                                 "budget": "fixed"}))
        return p

    def test_documented_fault_injection(self):
        demonstrate(self.root)

    def test_dynamic_reply_real_graph_and_declared_context(self):
        root = initialize(self.root / "agent", example=True)
        path = root / "evals/cases.json"
        stored = json.loads(path.read_text())
        original = stored[0]["turns"][1]
        stored[0]["turns"][1] = {"respond": "reschedule"}
        path.write_text(json.dumps(stored, ensure_ascii=False))
        (root / "evals/driver.py").write_text(
            "def respond(name, transcript):\n"
            "    assert name == 'reschedule' and len(transcript) == 1\n"
            "    assert '东站' in transcript[0]['answer']\n"
            f"    return {original!r}\n")
        first, ok = run(root, True, context_path=self.context("snapshot-a"))
        self.assertTrue(ok)
        actual = json.loads((first / "attempt-1/interaction.json").read_text())
        self.assertEqual(actual[1]["prompt"], original)
        trace = json.loads((first / "attempt-1/agentgauge-trace.json").read_text())
        self.assertEqual(trace["turns"][1]["prompt"], original)
        self.assertTrue(json.loads((first / "attempt-1/case.json").read_text())["turns"][1]["respond"])
        second, ok = run(root, True, context_path=self.context("snapshot-b"))
        self.assertTrue(ok)
        with self.assertRaisesRegex(ValueError, "declared_context"):
            compare(first, second)
        stored[0]["turns"][0] = {"respond": "bad"}
        path.write_text(json.dumps(stored))
        with self.assertRaises(ValueError):
            cases(root)

    def test_managed_target_cleans_up_even_when_it_suppresses_failure(self):
        root = self.root / "managed"
        (root / "evals").mkdir(parents=True)
        (root / "evals/cases.json").write_text('[{"id":"ask","turns":["one","two"]}]')
        (root / "evals/oracle.py").write_text("def assess(*args): return {'ok': True}")
        (root / "evals/target.py").write_text(
            "from contextlib import contextmanager\n"
            "class Target:\n"
            "    def ask(self, prompt):\n"
            "        if prompt == 'two': raise RuntimeError()\n"
            "        return 'first'\n"
            "@contextmanager\n"
            "def make_session(root, fixture, recorder):\n"
            "    try: yield Target()\n"
            "    except RuntimeError: pass\n"
            "    finally: (root / 'closed').touch()\n")
        folder, ok = run(root, True, external_target=True)
        self.assertFalse(ok)
        self.assertTrue((root / "closed").is_file())
        self.assertEqual(json.loads((folder / "run.json").read_text())["attempts"][0]["status"], "error")

    def test_external_target_same_size_rewrite(self):
        import os
        import py_compile
        from hashlib import sha256
        from foundry.gauge_history import replay

        root = self.root / "external"
        suite = root / "evals"
        suite.mkdir(parents=True)
        (suite / "cases.json").write_text(json.dumps([{"id": "route", "turns": ["Request"]}]))
        (suite / "oracle.py").write_text(
            "def assess(case, answers, events): return {'current': answers == ['new']}\n")
        target = suite / "target.py"
        source = ("class Target:\n    def ask(self, prompt): return 'old'\n"
                  "def make_session(root, fixture, recorder): return Target()\n")
        target.write_text(source)
        timestamp = target.stat().st_mtime
        py_compile.compile(str(target), invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
        target.write_text(source.replace("old", "new"))
        os.utime(target, (timestamp, timestamp))
        folder, ok = run(root, True, external_target=True)
        self.assertTrue(ok, complete_run(folder)["attempts"])
        result = replay(folder.parent, folder.name, self.root / "history")
        self.assertEqual(result["adapter_digest"], sha256(target.read_bytes()).hexdigest())
        self.assertIsNone(result["target_version"])

    def test_standalone_external_target_no_fake_usage(self):
        root = self.root / "external"
        (root / "evals").mkdir(parents=True)
        (root / "evals/cases.json").write_text(json.dumps([{"id": "route", "turns": ["Request"]}]))
        (root / "evals/target.py").write_text(
            "class Target:\n"
            "    def ask(self, prompt):\n"
            "        return 'verified partial response'\n"
            "def make_session(root, fixture, recorder):\n"
            "    assert fixture\n"
            "    return Target()\n")
        (root / "evals/oracle.py").write_text(
            "def assess(case, answers, events):\n"
            "    return {'response': answers == ['verified partial response']}\n")
        before, ok = run(root, True, external_target=True)
        self.assertTrue(ok)
        report = complete_run(before)
        self.assertEqual(report["target"], "external")
        self.assertIsNone(report["model"])
        self.assertIsNone(report["business_digest"])
        self.assertTrue(all(v is None for v in report["attempts"][0]["resources"].values()))
        trace = json.loads((before / "attempt-1/agentgauge-trace.json").read_text())
        self.assertEqual(trace["usage"], {})
        second, _ = run(root, True, external_target=True)
        opinion = {"run": second.name, "case": "route", "revision": 1, "reviewer": "fixture-test",
                   "business": "pass", "delivery": "pass", "process": "unverified", "efficiency": "unverified",
                   "reason": "no internal observation", "evidence": ["interaction.json"]}
        record(second, complete_run(second), opinion)
        self.assertTrue(compare(before, second, require_review=True))
        self.assertFalse(compare(before, second, require_process_review=True))
        record(second, complete_run(second), opinion | {"revision": 2, "process": "fail", "reason": "observed failure"})
        self.assertFalse(accepted(latest(second, 1), require_process=True))
        # External target sees a legitimate tool request but cannot inspect parameters.
        target = root / "evals/target.py"
        target.write_text(target.read_text().replace("return Target()", "recorder.add('tool_request', 'call-a', tool='lookup')\n    return Target()"))
        partial, ok = run(root, True, external_target=True)
        self.assertTrue(ok)
        measured = complete_run(partial)["attempts"][0]["resources"]
        self.assertEqual(measured["tool_calls"], 1)
        self.assertIsNone(measured["llm_calls"])
        projected = json.loads((partial / "attempt-1/agentgauge-trace.json").read_text())
        self.assertEqual(projected["target"], "external")
        self.assertEqual(projected["tool_calls"], [])
        self.assertEqual(projected["usage"], {"tool_calls": 1})

    def test_usage_unknown_vs_measured(self):
        start = {"kind": "model_input"}
        finish = {"kind": "model_output", "usage": {"input_tokens": 10, "output_tokens": 4}}
        self.assertEqual(resource_summary([start, finish], complete_observation=True)["input_tokens"], 10)
        self.assertIsNone(resource_summary([start, start, finish], complete_observation=True)["input_tokens"])
        self.assertIsNone(resource_summary([])["llm_calls"])
        self.assertIsNone(resource_summary([start])["tool_calls"])
        self.assertEqual(resource_summary([start], complete_observation=True)["tool_calls"], 0)
        self.assertIsNone(resource_summary([start, finish])["input_tokens"])
        self.assertEqual(resource_summary([{"kind": "tool_request"}])["tool_calls"], 1)

    def test_legacy_upgrade_keeps_root_checklist(self):
        old = initialize(self.root / "legacy")
        (old / "docs/CHECKLIST.md").rename(old / "CHECKLIST.md")
        (old / ".delivery/project.json").unlink()
        candidate = upgrade(old, self.root / "legacy-candidate")
        self.assertEqual((old / "CHECKLIST.md").read_bytes(), (candidate / "CHECKLIST.md").read_bytes())
        self.assertFalse((candidate / "docs/CHECKLIST.md").exists())
        self.assertFalse((candidate / ".delivery/project.json").exists())

    def test_upgrade_does_not_copy_personal_binding_to_shared_candidate(self):
        old = initialize(self.root / "personal")
        config = old / ".delivery/project.json"
        binding = dict(json.loads(config.read_text()), mode="personal",
                       checklist=".delivery/CHECKLIST.md", workspaceId="ab" * 10)
        config.write_text(json.dumps(binding))
        ledger = old / binding["checklist"]
        ledger.write_text("private progress")
        target = self.root / "candidate"
        with self.assertRaisesRegex(ValueError, "个人"):
            upgrade(old, target)
        self.assertFalse(target.exists())
        self.assertEqual(json.loads(config.read_text()), binding)
        self.assertEqual(ledger.read_text(), "private progress")

    def test_archive_migration_preserves_contents(self):
        old = initialize(self.root / "old")
        archive = old / "archive"
        archive.mkdir()
        (archive / "README.md").write_text("historical evidence")
        checklist = old / "docs/CHECKLIST.md"
        checklist.write_text("Original failed criterion must stay")
        candidate = upgrade(old, self.root / "candidate")
        self.assertEqual((candidate / ".delivery/project.json").read_bytes(),
                         (old / ".delivery/project.json").read_bytes())
        self.assertEqual((candidate / "archive/README.md").read_bytes(), (archive / "README.md").read_bytes())
        self.assertEqual((candidate / "docs/CHECKLIST.md").read_bytes(), checklist.read_bytes())

if __name__ == "__main__":
    unittest.main()
