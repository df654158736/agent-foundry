import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from foundry.gauge_history import replay


class GaugeHistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.scope = Path(tmp.name) / "scope"
        self.store = Path(tmp.name) / "index"
        self.folder = self.scope / "original"
        self.folder.mkdir(parents=True)
        self.trace = dict(case="sample", attempt=1, target="fixture", session_id="session",
                          turns=[{"private": "omit-this"}])
        self.attempt = dict(attempt=1, session_id="session", passed=False, trace_ref="trace.json")
        self.report = dict(run_id="original", target="fixture", agentgauge_version="0.3.0",
                           cases=[dict(case="sample", passed=False, attempts=[self.attempt])])

    def index(self):
        (self.folder / "trace.json").write_text(json.dumps(self.trace))
        (self.folder / "run.json").write_text(json.dumps(self.report))
        return replay(self.scope, "original", self.store)

    def manifest(self, runs=1, required=1):
        cases = {"sample": "a" * 64}
        digest = sha256(json.dumps(cases, separators=(",", ":")).encode()).hexdigest()
        return dict(schema_version=2, scope="", cases=cases, dataset_sha256=digest,
                    concurrency=1, evaluator_sha256=None, execution={"sample": dict(
                        runs=runs, required_passes=required, deterministic=True, l2_checks={})})

    def test_manifest_integrity_before_indexing(self):
        def reject():
            self.store = self.scope.parent / ("index-" + sha256(json.dumps(self.report).encode()).hexdigest())
            with self.assertRaises(ValueError):
                self.index()
            self.assertFalse(self.store.exists())

        for changes in (dict(dataset_sha256="0"*64), dict(schema_version=3),
                        dict(concurrency=True), dict(evaluator_sha256="bad"),
                        dict(cases=["sample"])):
            self.report["manifest"] = self.manifest() | changes
            with self.subTest(changes=changes):
                reject()
        for changes in (dict(deterministic=1), dict(l2_checks={"x": -1})):
            self.report["manifest"] = self.manifest()
            self.report["manifest"]["execution"]["sample"].update(changes)
            with self.subTest(changes=changes):
                reject()

    def test_ambiguous_history_is_not_indexed(self):
        raw = json.dumps(self.report)
        trace = json.dumps(self.trace)
        for report, body in ((raw.replace('"passed": false', '"passed": true, "passed": false'), trace),
                             (raw, trace.replace('"attempt": 1', '"attempt": 2, "attempt": 1')),
                             (raw, trace.replace('"omit-this"', "NaN"))):
            (self.folder / "run.json").write_text(report)
            (self.folder / "trace.json").write_text(body)
            store = self.store / sha256((report + body).encode()).hexdigest()
            with self.subTest(body=body):
                with self.assertRaises(ValueError):
                    replay(self.scope, "original", store)
                self.assertFalse(store.exists())

    def test_execution_manifest_rejects_incomplete_or_contradictory_history(self):
        self.report["manifest"] = self.manifest()
        policy = self.report["manifest"]["execution"]["sample"]
        self.report["cases"][0]["passed"] = True
        with self.assertRaisesRegex(ValueError, "verdict"):
            self.index()
        self.report["cases"][0]["passed"] = False
        policy["runs"] = 2
        with self.assertRaisesRegex(ValueError, "attempt"):
            self.index()
        policy["runs"] = 1
        self.report["manifest"]["cases"]["lost"] = "other"
        with self.assertRaisesRegex(ValueError, "denominator"):
            self.index()
        self.assertFalse(self.store.exists())
        del self.report["manifest"]["cases"]["lost"]
        self.assertEqual(self.index()["failed"], 1)

    def test_threshold_is_not_unanimity(self):
        self.report["manifest"] = self.manifest(3, 2)
        case = self.report["cases"][0]
        case.update(passed=True, pass_rate="3/3")
        for i in (2, 3):
            trace = dict(self.trace, session_id=f"session-{i}", attempt=i)
            name = f"trace-{i}.json"
            (self.folder / name).write_text(json.dumps(trace))
            case["attempts"].append(dict(self.attempt, attempt=i, passed=True,
                                         session_id=trace["session_id"], trace_ref=name))
        with self.assertRaisesRegex(ValueError, "pass rate"):
            self.index()
        case["pass_rate"] = "2/3"
        self.assertEqual(self.index()["execution_check"], "matched")
        self.assertEqual(self.index()["state"], "unchanged")

    def test_explicit_version_gate_preserves_unversioned_history(self):
        from argparse import Namespace
        from contextlib import redirect_stdout
        from io import StringIO
        from foundry.quality import execute

        def verify(expected):
            args = Namespace(action="replay", run_id="original", store=self.store, target_version=expected)
            with redirect_stdout(StringIO()) as out:
                code = execute(self.scope, args)
            return code, json.loads(out.getvalue())["version_check"]

        self.index()
        self.assertEqual(verify(None), (0, "missing"))
        self.assertEqual(verify("adapter-v1"), (1, "missing"))
        self.store = self.scope.parent / "versioned"
        self.report["target_version"] = "adapter-v1"
        self.index()
        self.assertEqual(verify(None), (0, "unverified"))
        self.assertEqual(verify("adapter-v1"), (0, "matched"))
        self.assertEqual(verify("adapter-v2"), (1, "mismatch"))

    def test_read_only_replay(self):
        with patch("socket.socket.connect", side_effect=AssertionError), patch(
                "subprocess.Popen", side_effect=AssertionError):
            result = self.index()
            self.assertEqual(result["state"], "indexed")
            self.assertEqual(result["failed"], 1)
            self.assertIsNone(result["target_version"])
            self.assertEqual(self.index()["state"], "unchanged")
        original = Path(result["index"]).read_bytes()
        self.assertNotIn(b"omit-this", original)
        self.trace["turns"].append({})
        with self.assertRaisesRegex(ValueError, "different evidence"):
            self.index()
        self.assertEqual(Path(result["index"]).read_bytes(), original)

    def test_wrong_identity_and_scope(self):
        self.trace["session_id"] = "wrong"
        with self.assertRaisesRegex(ValueError, "identity"):
            self.index()
        self.attempt["trace_ref"] = "../other.json"
        (self.scope / "other.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "reference"):
            self.index()
        self.assertFalse(self.store.exists())

    def test_reject_reused_session_across_cases(self):
        other = dict(self.trace, case="other")
        (self.folder / "other.json").write_text(json.dumps(other))
        self.report["cases"].append(dict(case="other", passed=False,
                                         attempts=[dict(self.attempt, trace_ref="other.json")]))
        with self.assertRaisesRegex(ValueError, "session"):
            self.index()
        self.assertFalse(self.store.exists())

    def test_summary_must_preserve_original_failures(self):
        self.report["summary"] = dict(pass_total="1/1")
        with self.assertRaisesRegex(ValueError, "pass total"):
            self.index()
        self.assertFalse(self.store.exists())
        self.report["summary"]["pass_total"] = "0/1"
        self.assertEqual(self.index()["failed"], 1)

    def test_missing_trace_identifies_failed_attempt_without_indexing(self):
        for ref, problem in (("", "reference"), ("absent.json", "file")):
            self.attempt["trace_ref"] = ref
            with self.assertRaisesRegex(ValueError, f"missing trace {problem}: case=sample, attempt=1"):
                self.index()
            self.assertFalse(self.store.exists())

    def test_legacy_directory_links_do_not_grant_scope(self):
        other = self.scope.parent / "other"
        other.mkdir()
        (other / "original").symlink_to(self.folder, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "invalid scope"):
            replay(other, "original", self.store)
        self.assertFalse(self.store.exists())

    def test_dispatch_history_uses_same_reader(self):
        from foundry.evaluation import run
        from foundry.project import initialize

        project = initialize(self.scope.parent / "dispatch", example=True)
        folder, ok = run(project, True)
        self.assertTrue(ok)
        with patch("socket.socket.connect", side_effect=AssertionError), patch(
                "subprocess.Popen", side_effect=AssertionError):
            result = replay(folder.parent, folder.name, self.store)
            self.assertEqual(result["cases"], 3)
            self.assertEqual(result["run"], folder.name)
            self.assertEqual(replay(folder.parent, folder.name, self.store)["state"], "unchanged")
        (folder / "attempt-1/delivery.json").write_text("[]")
        with self.assertRaisesRegex(ValueError, "evidence changed"):
            replay(folder.parent, folder.name, self.store)
