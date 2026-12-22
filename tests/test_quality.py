import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from foundry.evaluation import run
from foundry.project import extension, initialize, upgrade
from foundry.provenance import CONTEXT_FIELDS
from foundry.review import record
from foundry.quality import assess_evidence, check_scorer, contract, history, impact
from foundry.verification import toolset, verify


class QualityTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = initialize(Path(directory.name) / "sample", example=True)
        self.spec, self.items = contract(self.root)
        self.caps = self.spec["capabilities"]

    def draft(self, *args):
        return subprocess.run([sys.executable, "-m", "foundry", "--project", str(self.root),
                               "quality", "draft", *args], capture_output=True, text=True)

    def test_draft_builtin_preserves_existing_files_and_case_roles(self):
        path = self.root / "evals/quality.json"
        original = path.read_bytes()
        result = self.draft("--target", "builtin", "--roles", "shift", "missing", "paraphrase")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["state"], "draft")
        self.assertEqual(data["draft"]["tools"], ["lookup_window"])
        self.assertEqual(data["draft"]["capabilities"][0]["negative"], "missing")
        self.assertEqual(data["unassigned"], [])
        self.assertEqual(path.read_bytes(), original)
        self.assertNotIn("09:00", result.stdout)
        self.assertNotEqual(self.draft("--target", "builtin", "--roles", "shift", "shift", "x").returncode, 0)

    def test_draft_black_box_does_not_import_target_or_copy_prior_contract(self):
        (self.root / "evals/target.py").write_text("raise RuntimeError('unexpected import')")
        result = self.draft("--target", "external")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertIsNone(data["draft"]["tools"])
        self.assertCountEqual(data["unassigned"], self.items)
        self.assertIn("tools", data["missing"])
        self.assertIsNone(data["draft"]["capabilities"][0]["normal"])

    def test_draft_external_requires_consistent_policy(self):
        trace = self.root / "snapshot.jsonl"
        policy = dict(kind="tool_policy", installed=["a", "b"], registered=["a"], selected=["a"], bound=["a"])
        trace.write_text(json.dumps(policy))
        args = ("--target", "external", "--trace", trace.name)
        result = self.draft(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["draft"]["selected"], ["a"])
        for change in (dict(bound=["b"]), dict(installed=["a"]), dict(registered=[])):
            trace.write_text(json.dumps(policy) + "\n" + json.dumps(policy | change))
            self.assertNotEqual(self.draft(*args).returncode, 0)

    def test_contract_does_not_load_model_runtime(self):
        subprocess.run([sys.executable, "-c", """
import sys
from pathlib import Path
from foundry.quality import contract
contract(Path(sys.argv[1]))
assert 'foundry.runtime' not in sys.modules
""", str(self.root)], check=True)

    def test_dispatch_checks_receipts_independently_of_answer_and_order(self):
        assess = extension(self.root / "evals/oracle.py").assess
        probe = json.loads((self.root / "evals/probes.json").read_text())[0]
        case = self.items[probe["case"]]
        receipt, = probe["events"]
        row = json.loads(receipt["result"])

        def source(*rows):
            events = [receipt | {"result": json.dumps(r)} for r in rows]
            checks = assess(case, probe["answers"], events)
            self.assertTrue(checks["turn1.reported_window"])
            return checks["turn1.source_and_scope"]

        bad = row | {"window": "09:00–12:30"}
        self.assertFalse(source(bad))
        self.assertFalse(source(row, bad))
        self.assertFalse(source(bad, row))
        self.assertFalse(source(row | {"window": None}))
        self.assertTrue(source(bad | {"station": "other"}, row | {"window": "9:00 至 11:00"}))

    def test_dispatch_explicit_scope_and_elliptical_answer(self):
        assess = extension(self.root / "evals/oracle.py").assess
        probe = json.loads((self.root / "evals/probes.json").read_text())[0]
        case = self.items[probe["case"]]
        for scope in ("", "东站", "东站 5月11日", "2026-05-11", "2026/5/11"):
            self.assertTrue(all(assess(case, [scope + " 09:00-11:00"], probe["events"]).values()))
        for scope in ("南站", "西站", "东站 2026-05-12", "5月10日", "2025/5/11"):
            checks = assess(case, [scope + " 09:00-11:00"], probe["events"])
            self.assertFalse(checks["turn1.reported_scope"], scope)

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

    def test_independent_history(self):
        path = self.root / "evals/probes.json"
        probes = json.loads(path.read_text())
        old = [self.spec, list(self.items.values()), probes]

        def compare(snapshot):
            with patch("foundry.quality.subprocess.check_output", side_effect=list(map(json.dumps, snapshot))):
                return history(self.root, "a" * 40, *contract(self.root))

        path.write_text(json.dumps(probes[::-1]))
        self.assertFalse(any(compare(old).values()))
        prior = self.caps[0] | dict(id="prior", normal="first", negative="reject", variant="alternate")
        extra = [next(iter(self.items.values())) | dict(id=k) for k in ("first", "reject", "alternate")]
        withdrawn = [p | dict(capability="prior", case="first") for p in probes]
        diff = compare([self.spec | dict(capabilities=self.caps + [prior]),
                        list(self.items.values()) + extra, probes + withdrawn])
        self.assertEqual(diff["removed_capabilities"], ["prior"])
        self.assertEqual(diff["removed_cases"], ["alternate", "first", "reject"])
        self.assertTrue(diff["changed_probes"])
        path.write_text(json.dumps([probes[0] | dict(fail=["other"]), *probes[1:]]))
        self.assertTrue(compare(old)["changed_probes"])

    def test_oracle_cannot_change_receipt_type(self):
        def change_type(case, answers, events):
            events[0]["result"]["confirmed"] = 1
            return {"valid": True}

        events = [{"result": {"confirmed": True}}]
        with self.assertRaisesRegex(ValueError, "Oracle"):
            assess_evidence(change_type, {}, [], events)
        self.assertIs(events[0]["result"]["confirmed"], True)

    def test_oracle_cannot_rewrite_probe_case(self):
        path = self.root / "evals/oracle.py"
        path.write_text(path.read_text() + """
original = assess
def assess(case, answers, events):
    case["turns"][0] = "replaced"
    return original(case, answers, events)
""")
        before = json.dumps(self.items)
        with self.assertRaisesRegex(ValueError, "Oracle"):
            check_scorer(self.root, self.caps, self.items)
        self.assertEqual(json.dumps(self.items), before)

    def test_oracle_error_preserves_original_delivery(self):
        (self.root / "evals/oracle.py").write_text("""
def assess(case, answers, events):
    answers.clear()
    events.clear()
    raise RuntimeError("failed after mutation")
""")
        folder, ok = run(self.root, True)
        self.assertFalse(ok)
        report = json.loads((folder / "run.json").read_text())
        for attempt in report["attempts"]:
            self.assertEqual(attempt["error_type"], "RuntimeError")
            evidence = folder / attempt["attempt"]
            answers = json.loads((evidence / "delivery.json").read_text())
            self.assertEqual(attempt["answers"], answers)
            exported = json.loads((evidence / "agentgauge-trace.json").read_text())
            self.assertEqual(exported["answer"], answers[-1])

    def test_oracle_cannot_hide_tool_requests_during_verification(self):
        folder, ok = run(self.root, True)
        self.assertTrue(ok)
        original = extension(self.root / "evals/oracle.py").assess

        def omit_requests(case, answers, events):
            result = original(case, answers, events)
            events[:] = [e for e in events if e["kind"] != "tool_request"]
            return result

        with patch("foundry.verification.extension") as module:
            module.return_value.assess = omit_requests
            with self.assertRaisesRegex(ValueError, "Oracle"):
                verify(self.root, folder, "fixture", self.spec, self.items)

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

    def test_external_verification_requires_current_local_inputs(self):
        (self.root / "evals/target.py").write_text(
            "from foundry.runtime import Session\n"
            "from foundry.project import extension\n"
            "def make_session(root, fixture, recorder):\n"
            "    model = extension(root / 'evals/simulation.py').make_model()\n"
            "    return Session(root, model, [recorder])\n")
        folder, ok = run(self.root, True, external_target=True)
        self.assertTrue(ok)
        spec = self.spec | {"target": "external"}
        path = self.root / "business/windows.json"
        original = path.read_bytes()
        report = json.loads((folder / "run.json").read_text())
        self.assertIsNone(report["business_digest"])
        # This adapter supplies no tool policy. Check that input drift is
        # reported before reaching the independent tool policy check.
        def rejected(reason):
            with self.assertRaisesRegex(ValueError, reason):
                verify(self.root, folder, "fixture", spec, self.items)

        rejected("工具快照")
        path.write_text("[]")
        rejected("本地业务摘要")
        path.write_bytes(original)
        rejected("工具快照")
        with patch("foundry.verification.complete_run", return_value=report):
            report.pop("local_business_digest")
            rejected("本地业务摘要")
            report["adapter_digest"] = "0" * 64
            rejected("适配器摘要")

    def test_rewritten_prompt_in_all_receipts(self):
        from foundry.review import evidence_hash

        folder, ok = run(self.root, True)
        self.assertTrue(ok)
        report = json.loads((folder / "run.json").read_text())
        attempt = report["attempts"][0]
        for name in ("interaction.json", "trace.jsonl", "agentgauge-trace.json"):
            path = folder / "attempt-1" / name
            old = self.items[attempt["case"]]["turns"][0]
            content = path.read_text()
            self.assertIn(old, content)
            path.write_text(content.replace(old, "Different request"))
            attempt["evidence"][name] = evidence_hash(path)
        (folder / "run.json").write_text(json.dumps(report))
        with self.assertRaisesRegex(ValueError, "原题"):
            verify(self.root, folder, "fixture", self.spec, self.items)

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
