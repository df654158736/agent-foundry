import importlib.util
import json
import os
import subprocess
from pathlib import Path
import sys
import time
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from foundry.quality_run import check, digest, reference_gaps, source_digest


class ReceiptTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires project pytest")
    def test_delivery_rechecks_registered_suite(self):
        from shutil import copytree
        from foundry.evaluation import run

        source = Path(__file__).resolve().parents[1]
        copytree(source / "examples/dispatch", self.root, dirs_exist_ok=True)
        folder, ok = run(self.root, True)
        self.assertTrue(ok)
        path = self.root.parent / "profile.json"
        path.write_text(json.dumps(dict(project=str(self.root), suite="tests",
                                        store=".runs/pytest", baseline=str(self.args.baseline),
                                        sha256=self.args.baseline_sha256)))
        env = dict(os.environ, PYTHONPATH=str(source), FOUNDRY_PYTEST_PROFILE=str(path))

        def invoke(code, *args):
            proc = subprocess.run([sys.executable, "-m", *args], cwd=self.root, env=env,
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
            return proc.stdout

        def delivery(state):
            data = json.loads(invoke(int(state != "passed"), "foundry", "quality", "verify",
                                     str(folder), "--mode", "fixture"))
            self.assertEqual(data["pytest"]["state"], state)
            self.assertEqual(data["called"], ["lookup_window"])
            return Path(data["pytest"].get("evidence", "."))

        tests = ("pytest", "-p", "foundry.pytest_plugin", "tests")
        delivery("missing")
        invoke(0, *tests)
        receipt = delivery("passed")
        (receipt / "result.json").unlink()
        delivery("unfinished")
        self.test.write_text("def test_ok(): assert False\n")
        invoke(1, *tests)
        delivery("failed")
        self.test.write_text("def test_ok(): assert True\n")
        delivery("stale")
        invoke(0, *tests)
        delivery("passed")

        primary = json.loads(path.read_text())
        extra = dict(suite="tests/test_sample.py", store=".runs/file",
                     baseline=primary["baseline"], sha256=primary["sha256"])
        combined = json.dumps(primary | {"also_check": [extra]})
        path.write_text(combined)
        for command in (("resume",), ("verify", str(folder), "--mode", "fixture")):
            data = json.loads(invoke(1, "foundry", "quality", *command))
            report = data.get("pytest", data)
            self.assertEqual([s["state"] for s in report["scopes"]], ["passed", "missing"])
        path.write_text(json.dumps(primary | extra))
        invoke(0, *tests)
        path.write_text(combined)
        data = json.loads(invoke(0, "foundry", "quality", "verify", str(folder), "--mode", "fixture"))
        self.assertEqual([s["state"] for s in data["pytest"]["scopes"]], ["passed", "passed"])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name)
        self.root = base / "app"
        suite = self.root / "tests"
        suite.mkdir(parents=True)
        self.test = suite / "test_sample.py"
        self.test.write_text("def test_ok(): pass\n")
        self.args = SimpleNamespace(suite="tests", python=Path(sys.executable), baseline=base / "old.json",
                                    receipt=base / "receipt", reason="local", action="status")
        self.args.baseline.write_text(json.dumps(dict(nodes={"tests/test_sample.py::test_ok": "passed"},
                                                     status=0, files=["tests/test_sample.py"])))
        self.args.baseline_sha256 = digest(self.args.baseline)

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires project pytest")
    def test_skip_reasons_survive_resume(self):
        self.test.write_text("""
import pytest
def test_ok():
    pytest.skip("缺少离线快照 Bearer synthetic-secret")
@pytest.mark.xfail(reason="等待上游修复")
def test_pending():
    assert False
""")
        path = self.root.parent / "profile.json"
        path.write_text(json.dumps(dict(project=str(self.root), suite="tests",
                                        store=".runs/pytest", baseline=str(self.args.baseline),
                                        sha256=self.args.baseline_sha256)))
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]),
                   FOUNDRY_PYTEST_PROFILE=str(path))

        def invoke(*args):
            proc = subprocess.run([sys.executable, "-m", *args], cwd=self.root, env=env,
                                  capture_output=True, text=True)
            self.assertNotEqual(proc.returncode, 0)
            return proc.stdout

        invoke("pytest", "-p", "foundry.pytest_plugin", "tests")
        result = json.loads(invoke("foundry", "quality", "resume"))
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["counts"]["skipped"], 2)
        self.assertIn("缺少离线快照", result["summary"])
        reasons = result["skip_reasons"]
        self.assertEqual(reasons["tests/test_sample.py::test_pending"], "xfail: 等待上游修复")
        self.assertNotIn("synthetic-secret", (Path(result["evidence"]) / "report.json").read_text())
        self.test.write_text("def test_ok(): pass\n")
        stale = json.loads(invoke("foundry", "quality", "resume"))
        self.assertEqual(stale["previous"]["skip_reasons"], reasons)

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires project pytest")
    def test_retirement_evidence_rechecked_after_run(self):
        old = "tests/test_sample.py::test_before"
        current = "tests/test_sample.py::test_ok"
        review = self.root.parent / "review.txt"
        review.write_text("Independent assessment of the renamed case.")
        record = dict(owner="builder", reviewer="verifier", scope="tests", decision="approved",
                      reason="rename", source=source_digest(self.root), replacements=[current],
                      evidence=review.name, evidence_sha256=digest(review), expires="2099-12-31")
        self.args.baseline.write_text(json.dumps(dict(
            nodes={old: "passed"}, files=["tests/test_sample.py"], status=0, retirements={old: record})))
        self.args.baseline_sha256 = digest(self.args.baseline)
        self.args.action = "run"
        result = check(self.root, self.args)
        self.assertEqual(result["state"], "passed", result)
        self.assertEqual(result["retired"][old], record)
        self.args.action = "status"
        review.unlink()
        status = check(self.root, self.args)
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["pending_retirements"][old], "review_evidence_changed")
        self.assertEqual(status["expected"], 2)

    def test_pinned_contract_reference(self):
        source = self.root / "guide.md"
        target = self.root / "contract.md"
        refs = {"guide.md": ["contract.md"]}
        source.write_text("[contract](contract.md)")
        self.assertTrue(reference_gaps(self.root, refs))
        target.touch()
        self.assertEqual(reference_gaps(self.root, refs), [])
        source.write_text("[contract](wrong.md)")
        self.assertTrue(reference_gaps(self.root, refs))
        with self.assertRaises(ValueError):
            reference_gaps(self.root, {"guide.md": ["../old.json"]})

    def test_local_references_require_visible_links_and_headings(self):
        guide = self.root / "guide.md"
        target = self.root / "contract.md"
        target.write_text("## Task scope\n")
        refs = {"guide.md": ["contract.md#task-scope", "tests/"]}
        guide.write_text("[contract](contract.md#task-scope) [suite](tests/) [web](https://example.com)")
        self.assertEqual(reference_gaps(self.root, refs, include_new=True), [])
        target.write_text("## New scope\n")
        self.assertEqual(reference_gaps(self.root, refs), ["guide.md -> contract.md#task-scope"])
        target.write_text("## Task scope\n")
        guide.write_text("[suite](tests/) [new](absent.md)\n```\n[contract](contract.md#task-scope)\n```")
        self.assertEqual(reference_gaps(self.root, refs, include_new=True),
                         ["guide.md -> absent.md", "guide.md -> contract.md#task-scope"])
        with self.assertRaises(ValueError):
            reference_gaps(self.root, {})

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires project pytest")
    def test_profile_inside_larger_batch_and_omitted_suite(self):
        other = self.test.parent / "test_other.py"
        other.write_text("def test_other(): pass\n")
        path = self.root.parent / "profile.json"
        path.write_text(json.dumps(dict(project=str(self.root), suite="tests/test_sample.py",
                                        store=".runs/pytest", baseline=str(self.args.baseline),
                                        sha256=self.args.baseline_sha256)))
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]),
                   FOUNDRY_PYTEST_PROFILE=str(path))

        def invoke(*args):
            return subprocess.run([sys.executable, "-m", *args], cwd=self.root, env=env,
                                  capture_output=True, text=True)

        args = ("pytest", "-p", "foundry.pytest_plugin", "tests/test_other.py")
        mixed = invoke(*args, "tests/test_sample.py")
        self.assertEqual(mixed.returncode, 0, mixed.stdout + mixed.stderr)
        self.assertIn("2 passed", mixed.stdout)
        status = json.loads(invoke("foundry", "quality", "resume").stdout)
        self.assertEqual((status["expected"], status["recorded"]), (1, 1))
        other.write_text("def test_other(): assert False\n")
        self.assertNotEqual(invoke(*args, "tests/test_sample.py").returncode, 0)
        status = json.loads(invoke("foundry", "quality", "resume").stdout)
        self.assertEqual((status["state"], status["expected"], status["recorded"]), ("failed", 1, 1))
        self.assertEqual(status["counts"]["failed"], 0)
        self.assertEqual(status["counts"]["failed_outside_scope"], 1)
        node = "tests/test_other.py::test_other"
        self.assertEqual(status["first"]["failed_outside_scope"], node)
        self.assertIn(node, status["summary"])
        other.write_text("def test_other(): pass\n")
        self.test.write_text(self.test.read_text() + "\n")
        stale = json.loads(invoke("foundry", "quality", "resume").stdout)
        self.assertEqual(stale["state"], "stale")
        self.assertEqual(stale["previous"]["first"]["failed_outside_scope"], node)
        self.assertNotEqual(invoke(*args).returncode, 0)
        status = json.loads(invoke("foundry", "quality", "resume").stdout)
        self.assertEqual((status["state"], status["stage"]), ("blocked", "scope_omitted"))
        folder = Path(status["evidence"])
        path = folder / "plan.json"
        original = path.read_bytes()
        path.write_text(json.dumps(json.loads(original) | {"started": 1}))
        changed = invoke("foundry", "quality", "resume")
        self.assertEqual(json.loads(changed.stdout)["state"], "invalid")
        self.assertNotEqual(changed.returncode, 0)
        path.write_bytes(original)
        self.assertEqual(json.loads(invoke("foundry", "quality", "resume").stdout)["state"], "blocked")
        result = folder / "result.json"
        legacy = json.loads(result.read_bytes())
        del legacy["plan"]
        result.write_text(json.dumps(legacy))
        self.assertEqual(json.loads(invoke("foundry", "quality", "resume").stdout)["state"], "invalid")

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires project pytest")
    def test_profile_on_plain_pytest_and_resume(self):
        path = self.root.parent / "profile.json"
        config = dict(project=str(self.root), suite="tests", store=".runs/pytest",
                      baseline=str(self.args.baseline), sha256=self.args.baseline_sha256)
        path.write_text(json.dumps(config))
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]),
                   PYTEST_PLUGINS="foundry.pytest_plugin", FOUNDRY_PYTEST_PROFILE=str(path))

        def invoke(*args):
            return subprocess.run([sys.executable, "-m", *args], cwd=self.root, env=env,
                                  capture_output=True, text=True)

        def resume():
            return invoke("foundry", "quality", "resume")

        self.assertEqual(json.loads(resume().stdout)["state"], "missing")
        self.assertNotEqual(invoke("pytest", "tests", "--foundry-suite=tests").returncode, 0)
        run = invoke("pytest", "tests")
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
        self.assertEqual(json.loads(resume().stdout)["state"], "passed")
        independent = invoke("foundry", "quality", "run", "--suite", "tests", "--python", sys.executable,
                             "--baseline", self.args.baseline, "--baseline-sha256", self.args.baseline_sha256,
                             "--reason", "audit", "--receipt", self.args.receipt)
        self.assertEqual(independent.returncode, 0, independent.stdout + independent.stderr)
        self.assertEqual(len(list((self.root / ".runs/pytest").iterdir())), 1)
        path.write_text(json.dumps(config | {"project": str(self.root.parent)}))
        self.assertNotEqual(resume().returncode, 0)
        self.assertNotEqual(invoke("pytest", "tests").returncode, 0)
        del env["FOUNDRY_PYTEST_PROFILE"]
        self.assertEqual(json.loads(resume().stdout)["state"], "disabled")

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires project pytest")
    def test_handoff_without_shell_exports(self):
        home = self.root.parent / "local-home"
        home.mkdir()
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home),
                   PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        for key in ("FOUNDRY_PYTEST_PROFILE", "PYTEST_PLUGINS", "XDG_CONFIG_HOME"):
            env.pop(key, None)

        def invoke(*args):
            return subprocess.run([sys.executable, "-m", *args], cwd=self.root, env=env,
                                  capture_output=True, text=True)

        def resume():
            return json.loads(invoke("foundry", "quality", "resume").stdout)

        path = Path(resume()["profile"])
        self.assertTrue(path.is_relative_to(home))
        config = dict(project=str(self.root), suite="tests", store=".runs/pytest",
                      baseline=str(self.args.baseline), sha256=self.args.baseline_sha256)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(config))
        (self.root / "pytest.ini").write_text("[pytest]\naddopts = -p foundry.pytest_plugin\n")
        self.assertEqual(resume()["state"], "missing")
        run = invoke("pytest", "tests")
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
        self.assertEqual(resume()["state"], "passed")
        self.test.write_text("def test_ok(): assert False\n")
        stale = resume()
        self.assertEqual(stale["state"], "stale")
        self.assertEqual(stale["previous"]["recorded"], 1)
        self.assertNotIn("recorded", stale)
        self.assertIn("上次执行记录 1/1", stale["summary"])
        path.write_text(json.dumps(config | {"project": str(home)}))
        self.assertNotEqual(invoke("foundry", "quality", "resume").returncode, 0)
        self.assertNotEqual(invoke("pytest", "tests").returncode, 0)

    def test_missing_and_interrupted(self):
        self.assertEqual(check(self.root, self.args)["state"], "missing")
        self.args.receipt.mkdir()
        (self.args.receipt / "plan.json").write_text('{"reason":"local","inputs":{"source":"old"}}')
        self.assertEqual(check(self.root, self.args)["state"], "unfinished")
        self.assertEqual(check(self.root, self.args)["activity"], "unknown")

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires project pytest")
    def test_one_executor_across_stores_and_entry_points(self):
        marker = self.root.parent / "started"
        self.test.write_text(
            "from pathlib import Path\nimport time\n"
            "def test_ok():\n"
            f"    with Path({str(marker)!r}).open('a') as f: f.write('started\\n')\n"
            f"    if len(Path({str(marker)!r}).read_text().splitlines()) == 1: time.sleep(30)\n")
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "foundry.pytest_plugin",
               "--foundry-suite=tests", f"--foundry-baseline={self.args.baseline}",
               f"--foundry-sha256={self.args.baseline_sha256}", "tests"]
        store = self.root.parent / "runs"
        with subprocess.Popen([*cmd, f"--foundry-store={store}"], cwd=self.root, env=env,
                              stdout=subprocess.DEVNULL) as owner:
            try:
                deadline = time.monotonic() + 15
                while not marker.exists() and owner.poll() is None and time.monotonic() < deadline:
                    time.sleep(.05)
                self.assertTrue(marker.exists())
                receipt, = store.iterdir()
                status = SimpleNamespace(**(vars(self.args) | {"receipt": receipt}))
                self.assertEqual(check(self.root, status)["activity"],
                                 "running" if os.name == "posix" else "unknown")
                other = subprocess.run(cmd, cwd=self.root, env=env, capture_output=True, timeout=10)
                self.assertIn(b"suite already running", other.stderr)
                self.assertNotEqual(other.returncode, 0)
                self.args.action = "run"
                self.assertEqual(check(self.root, self.args)["state"], "blocked")
                self.assertFalse(self.args.receipt.exists())
                self.assertEqual(marker.read_text().splitlines(), ["started"])
            finally:
                owner.kill()
        self.assertEqual(check(self.root, status)["activity"],
                         "interrupted" if os.name == "posix" else "unknown")
        self.assertEqual(check(self.root, self.args)["state"], "passed")
        self.assertEqual(marker.read_text().splitlines(), ["started", "started"])
        self.args.receipt, = store.iterdir()
        self.args.action = "status"
        self.assertEqual(check(self.root, self.args)["state"], "unfinished")

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires project pytest")
    def test_abrupt_exit_and_recovery_across_processes(self):
        store = self.root.parent / "runs"
        self.test.write_text("def test_ok():\n    import os\n    os._exit(73)\n")
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "foundry.pytest_plugin",
               "--foundry-suite=tests", f"--foundry-baseline={self.args.baseline}",
               f"--foundry-sha256={self.args.baseline_sha256}", f"--foundry-store={store}"]

        def status(receipt=None):
            result = subprocess.run([sys.executable, "-m", "foundry", "quality", "status",
                                     "--suite", "tests", "--python", sys.executable,
                                     "--baseline", self.args.baseline, "--baseline-sha256",
                                     self.args.baseline_sha256,
                                     *(("--receipt", receipt) if receipt else ("--store", store))],
                                    env=env, cwd=self.root, capture_output=True, text=True)
            return result.returncode, json.loads(result.stdout)["state"]

        self.assertEqual(status(), (1, "missing"))
        aborted = subprocess.run(cmd, cwd=self.root, env=env, capture_output=True)
        self.assertEqual(aborted.returncode, 73, aborted.stderr)
        first, = store.iterdir()
        self.assertTrue((first / "discovery.json").exists())
        self.assertEqual(status(first), (1, "unfinished"))
        self.assertEqual(status(), (1, "unfinished"))
        self.test.write_text("def test_ok(): pass\n")
        subprocess.run(cmd, cwd=self.root, env=env, capture_output=True, check=True)
        second, = set(store.iterdir()) - {first}
        self.assertEqual(status(second), (0, "passed"))
        self.assertEqual(status(first), (1, "unfinished"))
        self.assertEqual(status(), (0, "passed"))
        self.test.write_text("def test_ok(): assert False\n")
        self.assertEqual(status(), (1, "stale"))
        failed = subprocess.run(cmd, cwd=self.root, env=env, capture_output=True)
        self.assertEqual(failed.returncode, 1)
        self.assertEqual(status(), (1, "failed"))
        self.test.write_text("def test_ok(): pass\n")
        self.assertEqual(status(), (1, "stale"))
        self.assertEqual(status(second), (0, "passed"))
        third, = set(store.iterdir()) - {first, second}
        (third / "plan.json").write_text("{}")
        self.assertEqual(status(), (1, "invalid"))

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires project pytest")
    def test_affected_files_and_unmapped_fallback(self):
        source = Path(__file__).resolve().parents[1]
        if not (source / ".git").exists():
            self.skipTest("requires release history")
        clone = self.root.parent / "clone"
        subprocess.run(["git", "clone", "-q", "--no-hardlinks", source, clone], check=True)
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=clone, text=True).strip()
        suite = clone / "dist/tests"
        suite.mkdir(parents=True)
        files = {"dist/tests/test_a.py": ["README.md"], "dist/tests/test_b.py": ["shared/*"]}
        for name in files:
            (clone / name).write_text("def test_ok(): pass\n")
        self.args.baseline.write_text(json.dumps(dict(
            files=list(files), nodes={name+"::test_ok": "passed" for name in files}, status=0,
            impact=dict(commit=commit, files=files, full=["shared/*"]))))
        store = self.root.parent / "runs"
        (clone / "README.md").write_text("change")
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "foundry.pytest_plugin",
               "--foundry-suite=dist/tests", f"--foundry-baseline={self.args.baseline}",
               f"--foundry-sha256={digest(self.args.baseline)}", f"--foundry-store={store}",
               "--rootdir=.", "dist/tests"]

        def execute():
            before = set(store.glob("*"))
            result = subprocess.run(cmd, cwd=clone, text=True, capture_output=True,
                                    env=dict(os.environ, PYTHONPATH=str(source)))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            folder, = set(store.iterdir()) - before
            return json.loads((folder / "summary.json").read_text())

        cmd[1:1] = ["-P"]
        local = execute()
        self.assertEqual((local["expected"], local["recorded"], local["optional"]), (1, 1, 1))
        extra = self.root.parent / "other.py"
        extra.write_text("flag = True")
        cmd.append(f"--foundry-input={extra}")
        external = execute()
        self.assertEqual(external["selection"]["reason"], "external_inputs_changed")
        self.assertEqual(external["recorded"], 2)
        cmd.pop()
        (clone / "unknown.txt").write_text("new")
        full = execute()
        self.assertEqual((full["expected"], full["recorded"]), (2, 2))
        self.assertEqual(full["selection"]["impact"]["unmapped"], ["unknown.txt"])
        original = subprocess.check_output(["git", "show", "HEAD:README.md"], cwd=clone)
        (clone / "README.md").write_bytes(original)
        (clone / "shared").mkdir()
        (clone / "unknown.txt").rename(clone / "shared/policy.py")
        high = execute()
        self.assertEqual(high["selection"]["reason"], "full")
        self.assertEqual(high["selection"]["impact"]["retest"], sorted(files))
        self.assertEqual(high["recorded"], 2)

    def test_unavailable_history_exempts_nothing(self):
        from foundry.test_inventory import affected

        baseline = json.loads(self.args.baseline.read_text())
        baseline["impact"] = dict(commit="0" * 40, files={"tests/test_sample.py": ["src/*"]})
        with patch("foundry.quality.impact", side_effect=subprocess.CalledProcessError(1, "git")):
            plan = affected(self.root, "tests", baseline)
        self.assertEqual(plan["exempt"], [])
        self.assertEqual(plan["reason"], "history_unavailable")

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires project pytest")
    def test_pytest_entry_records_and_blocks_missing_nodes(self):
        self.test.write_text("def test_ok(): pass\ndef test_more(): pass\n")
        store = self.root.parent / "evidence"
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "foundry.pytest_plugin",
               "--foundry-suite=tests", f"--foundry-baseline={self.args.baseline}",
               "--foundry-sha256", self.args.baseline_sha256, f"--foundry-store={store}"]
        with patch.dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1])):
            restricted = subprocess.run([*cmd, "tests/test_sample.py::test_ok"], cwd=self.root,
                                        text=True, capture_output=True)
            self.assertEqual(restricted.returncode, 4)
            self.assertIn("complete declared suite", restricted.stderr)
            run = subprocess.run(cmd, cwd=self.root, text=True, capture_output=True)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.args.receipt, = store.iterdir()
            status = check(self.root, self.args)
            self.assertEqual(status["state"], "passed", status)
            partial = subprocess.run([*cmd, "-k", "test_ok"], cwd=self.root, text=True, capture_output=True)
            self.assertEqual(partial.returncode, 1, partial.stdout + partial.stderr)
            other, = set(store.iterdir()) - {self.args.receipt}
            summary = json.loads((other / "summary.json").read_text())
            self.assertEqual(summary["counts"]["missing"], 1)
            self.test.write_text("def test_ok(): pass\n")
            self.assertEqual(check(self.root, self.args)["state"], "stale")

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires project pytest")
    def test_silent_filter_cannot_hide_new_node(self):
        self.test.write_text("def test_ok(): pass\ndef test_new(): assert False\n")
        (self.test.parent / "conftest.py").write_text(
            "def pytest_collection_modifyitems(items):\n"
            "    items[:] = [item for item in items if item.name != 'test_new']\n")
        self.args.action = "run"
        result = check(self.root, self.args)
        self.assertEqual(result["state"], "failed", result)
        self.assertEqual(result["first"]["missing"], "tests/test_sample.py::test_new")
        store = self.root.parent / "plugin"
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        proc = subprocess.run([sys.executable, "-m", "pytest", "-p", "foundry.pytest_plugin",
                               "--foundry-suite=tests", f"--foundry-baseline={self.args.baseline}",
                               f"--foundry-sha256={self.args.baseline_sha256}", f"--foundry-store={store}",
                               "tests"], cwd=self.root, env=env, capture_output=True)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        summary, = store.glob("*/summary.json")
        self.assertEqual(json.loads(summary.read_bytes())["first"], result["first"])

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires project pytest")
    def test_ignored_file(self):
        (self.test.parent / "test_hidden.py").write_text("def test_hidden(): assert False\n")
        (self.test.parent / "conftest.py").write_text("collect_ignore = ['test_hidden.py']\n")
        self.args.action = "run"
        result = check(self.root, self.args)
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["first"]["uncollected_files"], "tests/test_hidden.py")

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires project pytest")
    def test_nested_pytest_config_keeps_project_node_ids(self):
        (self.test.parent / "pytest.ini").write_text("[pytest]\n")
        self.args.action = "run"
        result = check(self.root, self.args)
        self.assertEqual(result["state"], "passed", result)
        self.assertEqual(result["recorded"], 1)

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires project pytest")
    def test_same_version_reinstall_invalidates_receipt(self):
        package = self.root.parent / "packages"
        info = package / "sample-1.0.dist-info"
        info.mkdir(parents=True)
        (info / "METADATA").write_text("Name: sample\nVersion: 1.0\n")
        record = info / "RECORD"
        record.write_text("sample.py,sha256=original,100\n")
        with patch.dict(os.environ, PYTHONPATH=str(package)):
            self.args.action = "run"
            self.assertEqual(check(self.root, self.args)["state"], "passed")
            self.args.action = "status"
            record.write_text("sample.py,sha256=changed,100\n")
            result = check(self.root, self.args)
            self.assertEqual(result["state"], "stale")
            self.assertEqual(result["changed"], ["dependencies"])
            record.write_text("sample.py,sha256=original,100\n")
            self.assertEqual(check(self.root, self.args)["state"], "passed")
            (info / "METADATA").write_text("Name: sample\nVersion: 1.0\nRequires-Dist: extra\n")
            self.assertEqual(check(self.root, self.args)["changed"], ["dependencies"])

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires project pytest")
    def test_registered_package_change_without_record_update(self):
        site = self.root.parent / "site"
        package = site / "sample"
        package.mkdir(parents=True)
        module = package / "__init__.py"
        module.write_text("answer = 42\n")
        info = site / "sample-1.0.dist-info"
        info.mkdir()
        (info / "METADATA").write_text("Name: sample\nVersion: 1.0\n")
        (info / "RECORD").write_text("sample/__init__.py,,\n")
        self.test.write_text("import sample\ndef test_ok(): assert sample.answer == 42\n")
        self.args.input = [package]
        with patch.dict(os.environ, PYTHONPATH=str(site)):
            self.args.action = "run"
            self.assertEqual(check(self.root, self.args)["state"], "passed")
            self.args.action = "status"
            module.write_text("answer = 0\n")
            result = check(self.root, self.args)
            self.assertEqual(result["state"], "stale")
            self.assertEqual(result["changed"], ["additional"])
            module.write_text("answer = 42\n")
            self.assertEqual(check(self.root, self.args)["state"], "passed")

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires project pytest")
    def test_external_pin_and_business_env(self):
        self.args.env_key = ["FEATURE_MODE"]
        self.test.write_text("import os\ndef test_ok(): assert os.environ['FEATURE_MODE'] == 'on'\n")
        self.args.action = "run"
        with patch.dict(os.environ, FEATURE_MODE="on"):
            self.assertEqual(check(self.root, self.args)["state"], "passed")
            self.args.action = "status"
            os.environ["FEATURE_MODE"] = "off"
            self.assertEqual(check(self.root, self.args)["state"], "stale")
            self.args.baseline.write_text("{}")
            self.assertEqual(check(self.root, self.args)["state"], "invalid")

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires project pytest")
    def test_collection_override_cannot_hide_new_function(self):
        self.test.write_text("def test_ok(): pass\ndef test_new(): assert False\n")
        self.args.action = "run"
        with patch.dict(os.environ, PYTEST_ADDOPTS="-o python_functions=test_ok"):
            result = check(self.root, self.args)
            self.assertEqual(result["state"], "failed")
            self.assertEqual(result["first"]["collection_overrides"], "python_functions")
            self.args.action = "status"
            self.assertEqual(check(self.root, self.args)["state"], "failed")

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires project pytest")
    def test_inconsistent_terminal_state_cannot_pass(self):
        self.args.action = "run"
        self.assertEqual(check(self.root, self.args)["state"], "passed")
        self.args.action = "status"
        end = self.args.receipt / "result.json"
        original = json.loads(end.read_bytes())
        for change in ({"state": "interrupted"}, {"stable": "false"}, {"exit": False},
                       {"seconds": -1}, {"seconds": float("nan")}):
            with self.subTest(change=change):
                end.write_text(json.dumps(original | change))
                self.assertEqual(check(self.root, self.args)["state"], "invalid")
        end.write_text(json.dumps(original))
        self.assertEqual(check(self.root, self.args)["state"], "passed")

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires project pytest")
    def test_ignored_custom_test_file(self):
        (self.root / "pytest.ini").write_text("[pytest]\npython_files = test_*.py check_*.py\n")
        (self.test.parent / "check_missing.py").write_text("def test_lost(): assert False\n")
        self.args.action = "run"
        with patch.dict(os.environ, PYTEST_ADDOPTS="--ignore=tests/check_missing.py"):
            result = check(self.root, self.args)
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["first"]["uncollected_files"], "tests/check_missing.py")
        store = self.root.parent / "plugin"
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]),
                   PYTEST_ADDOPTS="--ignore=tests/check_missing.py")
        cmd = [sys.executable, "-m", "pytest", "-p", "foundry.pytest_plugin",
               "--foundry-suite=tests", f"--foundry-baseline={self.args.baseline}",
               f"--foundry-sha256={self.args.baseline_sha256}", f"--foundry-store={store}", "tests"]
        proc = subprocess.run(cmd, cwd=self.root, env=env, capture_output=True)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        summary, = store.glob("*/summary.json")
        self.assertEqual(json.loads(summary.read_bytes())["first"], result["first"])
        out = self.root.parent / "audit.json"
        audit = subprocess.run([sys.executable, "-m", "foundry", "quality", "coverage",
                                "--suite", "tests", "--python", sys.executable,
                                "--baseline", self.args.baseline, "--report", self.args.baseline,
                                "--out", out], cwd=self.root, env=env, capture_output=True)
        self.assertEqual(audit.returncode, 1, audit.stdout)
        self.assertEqual(json.loads(out.read_bytes())["gaps"]["uncollected_files"], ["tests/check_missing.py"])
        del env["PYTEST_ADDOPTS"]
        (self.test.parent / "check_missing.py").write_text("def test_lost(): pass\n")
        restored = subprocess.run(cmd, cwd=self.root, env=env, capture_output=True)
        self.assertEqual(restored.returncode, 0, restored.stdout + restored.stderr)
        self.assertIn(b'"recorded": 2', restored.stdout)

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires project pytest")
    def test_file_scope_and_filtered_node(self):
        self.test.write_text("def test_ok(): pass\ndef test_hidden(): assert False\n")
        self.args.suite = "tests/test_sample.py"
        self.args.action = "run"
        with patch.dict(os.environ, PYTEST_ADDOPTS="-k test_ok"):
            result = check(self.root, self.args)
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["counts"]["missing"], 1)
        self.assertEqual(result["first"]["missing"], "tests/test_sample.py::test_hidden")

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires project pytest")
    def test_real_session(self):
        extra = self.root.parent / "shared.py"
        extra.write_text("value = 1")
        self.args.input = [extra]
        self.args.action = "run"
        self.assertEqual(check(self.root, self.args)["state"], "passed")
        with self.assertRaises(FileExistsError):
            check(self.root, self.args)
        self.args.action = "status"
        self.assertEqual(check(self.root, self.args)["state"], "passed")
        with patch.dict(os.environ, PYTEST_ADDOPTS="-k test_ok"):
            self.assertEqual(check(self.root, self.args)["state"], "stale")
        with patch("foundry.quality_run.subprocess.check_output", return_value=b"updated package"):
            self.assertEqual(check(self.root, self.args)["state"], "stale")
        extra.write_text("value = 2")
        self.assertEqual(check(self.root, self.args)["state"], "stale")
        extra.write_text("value = 1")
        self.test.write_text("def test_ok(): assert False\n")
        self.assertEqual(check(self.root, self.args)["state"], "stale")
        (self.args.receipt / "report.json").write_text("{}")
        self.assertEqual(check(self.root, self.args)["state"], "invalid")
        self.test.write_text("def test_ok(): pass\ndef teardown_function(): assert False\n")
        self.args.receipt = self.args.receipt.parent / "other"
        self.args.action = "run"
        self.assertEqual(check(self.root, self.args)["counts"]["failed"], 1)
