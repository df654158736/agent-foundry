"""Delivery contract tests using isolated project files and process-level contention."""

import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]


class Delivery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """Exercise the installed Agent runtime, isolated from the developer's CLI."""
        global TOOL, flow
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        home = Path(tmp.name)
        data = home / "data"
        result = subprocess.run(
            [sys.executable, "-IB", str(HERE / "scripts/delivery/flow.py"), "install"],
            env=dict(HOME=str(home), XDG_DATA_HOME=str(data), XDG_BIN_HOME=str(home / "bin"),
                     PATH=os.environ["PATH"]),
            check=True, capture_output=True, text=True,
        )
        TOOL = data / "codex-delivery/agent" / json.loads(result.stdout)["version"]
        cls.enterClassContext(patch.object(sys, "path", [str(TOOL), *sys.path]))
        cls.enterClassContext(patch.dict(sys.modules))
        for name in ("flow", "maintenance"):
            sys.modules.pop(name, None)
        import flow

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)
        self.root = self.tmp / "app"
        self.root.mkdir()
        self.page = self.root / flow.BOARD
        self.c = {
            "project": "Test",
            "goal": "Goal",
            "scope": "local",
            "framework": "Agent Foundry",
            "limits": ["limit"],
            "specs": ["SPEC.md"],
            "checklist": "LIST.md",
            "rules": ["AGENTS.md"],
            "dependencies": {"*": ["input"]},
        }
        for name in ("SPEC.md", "AGENTS.md", "LIST.md", "input", "proof.md"):
            (self.root / name).write_text("initial")
        home = patch.object(flow, "HOME", self.tmp / "data/codex-delivery")
        home.start()
        self.addCleanup(home.stop)
        flow.bind(self.root, self.c)

    def status(self):
        return flow.scan(self.root)

    def record(self, op, **kw):
        return flow.change(self.root, {"op": op, "stamp": self.status()["stamp"], **kw})

    def new(self, name="x"):
        return self.record(
            "new",
            title=name,
            criterion="zero",
            next="test",
            decision="confirmed",
            owner="A",
        )["id"]

    def accept(self, i):
        self.record(
            "accept",
            id=i,
            evidence="proof.md",
            version="v1",
            oracle="contract",
            integrated="yes",
            next="done",
        )

    def test_cancel_replay_and_explicit_return(self):
        ident = self.new()
        self.record("cancel", id=ident, decision="withdrawn")
        self.assertRaisesRegex(ValueError, "已撤", self.new)
        self.assertEqual(self.status()["items"], [])
        self.record(
            "new",
            title="x",
            criterion="revised",
            owner="B",
            next="review",
            decision="new confirmation",
            reopen=ident,
        )
        self.assertEqual(self.status()["items"][0]["id"], ident)

    def test_missing_accepted_clause_and_missing_assignment(self):
        ident = self.new()
        self.accept(ident)
        (self.root / "SPEC.md").write_text("initial")
        self.assertNotIn("已验收", str(self.status()["items"]))
        (self.root / "LIST.md").write_text("initial")
        self.assertIn(ident, str(self.status()["alerts"]))

    def test_receipt_environment_and_unmapped_failure(self):
        ident = self.new()
        self.accept(ident)
        self.c.update(receipts=["result.json"], environment="dev")
        flow.save(self.root / flow.CONFIG, self.c)
        event = {
            "project": "Test",
            "scope": "local",
            "version": "v1",
            "id": ident,
            "environment": "test",
            "result": "failed",
            "run": "attempt",
        }
        flow.save(self.root / "result.json", event)
        self.assertEqual(self.status()["items"][0]["status"], "已验收")
        flow.save(
            self.root / "result.json", dict(event, environment="dev", id="unknown")
        )
        self.assertIn("unknown", str(self.status()["alerts"]))
        flow.save(self.root / "result.json", dict(event, environment="dev"))
        self.assertEqual(self.status()["items"][0]["status"], "失败")

    def test_interrupted_baseline_keeps_previous_decision(self):
        ident = self.new()
        old = self.status()["stamp"]
        with patch.object(flow, "save", side_effect=OSError("disk")):
            self.assertRaises(
                OSError, self.record, "cancel", id=ident, decision="retired"
            )
        self.assertEqual(self.status()["stamp"], old)

    def test_interrupted_publication_preserves_verified_page(self):
        flow.publish([self.root], self.page)
        before = self.page.read_bytes()
        self.new()
        with patch.object(flow, "save", side_effect=OSError("disk")):
            self.assertRaises(OSError, flow.publish, [self.root], self.page)
        self.assertEqual(self.page.read_bytes(), before)

    def test_project_owned_and_legacy_entries_survive_rebind(self):
        path = self.root / "AGENTS.md"
        for template in (flow.ENTRY, flow.LEGACY_ENTRY):
            for entry in (template, template.replace("按输出的现行入口", flow.CONFIG)):
                path.write_text(entry)
                flow.bind(self.root, self.c)
                self.assertEqual(path.read_text(), entry)
        self.assertFalse(flow.project_entry(flow.CONFIG + " flow.py statusExtra"))

    def test_adoption(self):
        flow.bind(self.root, self.c)
        self.assertEqual((self.root / "AGENTS.md").read_text().count(flow.ENTRY), 1)
        old = self.status()
        (self.root / "SPEC.md").unlink()
        self.assertTrue(self.status()["alerts"])
        self.assertNotEqual(old["stamp"], self.status()["stamp"])
        self.assertRaises(ValueError, flow.publish, [self.root], self.page)

    def test_same_id_and_both_missing(self):
        i = self.new()
        path = self.root / "SPEC.md"
        path.write_text(path.read_text().replace("zero", "two"))
        self.assertIn(i, str(self.status()["alerts"]))
        (self.root / "LIST.md").write_text("missing")
        path.write_text("initial")
        self.assertIn(i, str(self.status()["alerts"]))

    def test_change_pause_restore(self):
        i = self.new()
        self.assertEqual(self.new(), i)
        self.record("pause", id=i, restore="handover", decision="stop")
        self.record("change", id=i, criterion="1", decision="user")
        self.assertEqual(self.status()["items"][0]["status"], "暂停")
        self.assertRaises(ValueError, self.accept, i)
        self.record("resume", id=i, decision="restart")
        self.assertEqual(self.status()["items"][0]["status"], "待复验")
        self.assertFalse(self.status()["alerts"])

    def test_cancel_and_no_revival(self):
        i = self.new()
        original = {f: (self.root / f).read_text() for f in ["SPEC.md", "LIST.md"]}
        self.assertRaises(ValueError, self.record, "cancel", id=i)
        self.record("cancel", id=i, decision="confirmed")
        for f, v in original.items():
            (self.root / f).write_text(v)
        self.assertEqual(self.status()["items"], [])
        self.assertIn("已撤项回流", str(self.status()["alerts"]))

    def test_accepted_changed_evidence(self):
        i = self.new()
        self.record("fail", id=i, evidence="proof.md", version="v0", reason="defect")
        self.accept(i)
        self.assertEqual(self.status()["items"][0]["status"], "已验收")
        self.assertIn("defect", str(self.status()["items"][0]["failures"]))
        (self.root / "input").write_text("new")
        self.assertEqual(self.status()["items"][0]["status"], "待复验")
        self.accept(i)
        (self.root / "proof.md").unlink()
        self.assertEqual(self.status()["items"][0]["status"], "待复验")

    def test_lost_receipt(self):
        i = self.new()
        self.accept(i)
        self.c["receipts"] = ["result.json"]
        flow.save(self.root / flow.CONFIG, self.c)
        receipt = {
            "project": "Test",
            "scope": "different",
            "run": "test-1",
            "version": "v1",
            "id": i,
            "result": "failed",
            "detail": "missing",
        }
        flow.save(self.root / "result.json", receipt)
        self.assertFalse(self.status()["focus"])
        receipt["scope"] = "local"
        flow.save(self.root / "result.json", receipt)
        self.assertEqual(self.status()["focus"][0]["pendingRuns"][0]["run"], "test-1")
        self.assertNotEqual(self.status()["items"][0]["status"], "已验收")
        flow.save(self.root / "result.json", [receipt, {**receipt, "run": "test-2"}])
        self.assertEqual(
            [x["run"] for x in self.status()["focus"][0]["pendingRuns"]],
            ["test-1", "test-2"],
        )
        (self.root / "result.json").unlink()
        self.assertRaises(ValueError, flow.publish, [self.root], self.page)

    def test_only_affected_criterion_reopens(self):
        a, b = self.new("alpha"), self.new("beta")
        self.accept(a)
        self.accept(b)
        spec = self.root / "SPEC.md"
        spec.write_text(spec.read_text().replace("alpha · zero", "alpha · two"))
        states = {t["id"]: t["status"] for t in self.status()["items"]}
        self.assertEqual(states, {a: "待复验", b: "已验收"})
        self.assertEqual(
            {t["id"]: t["ready"] for t in self.status()["items"]}, {a: False, b: True}
        )

    def test_independent_route_survives_single_criterion_change(self):
        a, b = self.new("alpha"), self.new("beta")
        self.accept(a)
        self.accept(b)
        src = self.root / "LIST.md"
        src.write_text(
            "授权范围\n- [ ] **C 取证** 继续取证\n到期停止\n" + src.read_text()
        )
        self.align(
            continueFrom={"action": "继续取证", "basis": "授权范围", "stop": "到期停止"}
        )
        spec = self.root / "SPEC.md"
        spec.write_text(spec.read_text().replace("alpha · zero", "alpha · two"))
        s = self.status()
        self.assertEqual(s["main"], "C")
        self.assertTrue(next(t for t in s["items"] if t["id"] == b)["ready"])
        spec.write_text(spec.read_text() + "\n新增要求")
        self.assertIsNone(self.status()["main"])

    def test_no_secret_in_handoff(self):
        (self.root / "proof.md").write_text("password=sample")
        d = {
            "out": str(self.tmp / "test"),
            "stamp": self.status()["stamp"],
            "files": ["proof.md"],
            "note": "ready",
        }
        self.assertRaises(ValueError, flow.handoff, self.root, d)
        self.assertFalse((self.tmp / "test").exists())

    def test_effective_count(self):
        ids = [self.new(str(n)) for n in range(10)]
        for i in ids[:6]:
            self.accept(i)
        flow.publish([self.root], self.page)
        for i in ids[-2:]:
            self.record("cancel", id=i, decision="user")
        flow.publish([self.root], self.page)
        self.assertEqual(len(self.status()["items"]), 8)
        self.assertEqual(
            sum(x["status"] == "已验收" for x in self.status()["items"]), 6
        )
        self.assertIn("移出 2 项 · 新增通过 0 项", self.page.read_text())

    def test_claim_race_and_transfer(self):
        i = self.new()

        def run(name):
            d = {"id": i, "area": ["shared"], "owner": name}
            return subprocess.run(
                [sys.executable, str(TOOL / "flow.py"), "claim", json.dumps(d)],
                cwd=self.root,
                check=False,
                env={**os.environ, "XDG_DATA_HOME": str(self.tmp / "data")},
                capture_output=True,
                text=True,
            )

        with concurrent.futures.ThreadPoolExecutor(2) as workers:
            results = list(workers.map(run, ["A", "B"]))
        self.assertEqual(sum(not p.returncode for p in results), 1)
        win = json.loads(next(p.stdout for p in results if not p.returncode))
        self.assertRaises(
            ValueError,
            flow.claim,
            self.root,
            "claim",
            {"id": "other", "area": ["shared"], "owner": "C"},
        )
        other = flow.claim(
            self.root, "claim", {"id": "other", "area": ["isolated"], "owner": "C"}
        )
        flow.claim(self.root, "release", other)
        new = flow.claim(
            self.root,
            "takeover",
            {
                "id": i,
                "area": ["shared"],
                "owner": "D",
                "previous": win["token"],
                "decision": "authorized",
                "checkpoint": "checked",
            },
        )
        self.assertRaises(ValueError, self.record, "progress", id=i, token=win["token"])
        self.record("progress", id=i, token=new["token"])
        flow.claim(self.root, "release", new)
        self.assertRaises(ValueError, self.record, "progress", id=i, token=new["token"])

    def test_constitution_projection(self):
        section = {"file": "AGENTS.md", "heading": "规则", "kind": "main"}
        self.c["constitution"] = [section]
        config = self.root / flow.CONFIG
        config.write_text(json.dumps(self.c))
        src = self.root / "AGENTS.md"
        long_rule = "1. " + "约束" * 250
        src.write_text(
            f"## 规则\n{long_rule}\n   - 例外\n- password=hidden\n## 其他\n正文"
        )
        view = flow.constitution(self.root, self.status())[0]
        self.assertEqual(
            view["rows"],
            [
                {"line": 2, "text": long_rule + "\n- 例外"},
                {"line": 4, "text": "敏感内容已省略"},
            ],
        )
        for invalid in ("## 缺失", "## 规则\n## 规则", "## 规则\n## 无关"):
            src.write_text(invalid)
            self.assertRaises(ValueError, flow.constitution, self.root, self.status())
        section["file"] = "proof.md"
        config.write_text(json.dumps(self.c))
        self.assertRaisesRegex(
            ValueError, "未登记", flow.constitution, self.root, self.status()
        )

    def test_snapshot_integrity(self):
        flow.publish([self.root], self.page)
        self.assertEqual(flow.verify([self.root], self.page), "matched")
        self.page.write_text(self.page.read_text().replace("Goal", "FAKE"))
        self.assertRaises(ValueError, flow.verify, [self.root], self.page)
        old = self.page.read_bytes()
        (self.root / "SPEC.md").unlink()
        self.assertRaises(ValueError, flow.publish, [self.root], self.page)
        self.assertEqual(old, self.page.read_bytes())

    def test_interruption_and_old_stamp(self):
        i = self.new()
        old = self.status()["stamp"]
        with patch.object(flow.os, "replace", side_effect=OSError("interrupted")):
            self.assertRaises(OSError, self.record, "progress", id=i, next="new")
        self.assertEqual(self.status()["stamp"], old)
        self.record("progress", id=i, next="updated")
        self.assertRaises(ValueError, self.record, "progress", id=i, stamp=old)

    def test_handoff(self):
        d = {
            "out": str(self.tmp / "package"),
            "stamp": self.status()["stamp"],
            "files": ["proof.md"],
            "note": "ready",
        }
        flow.handoff(self.root, d)
        self.assertFalse(flow.receive(self.root, d)["missing"])
        (self.tmp / "package/proof.md").unlink()
        self.assertEqual(flow.receive(self.root, d)["missing"], ["proof.md"])

    def test_invalid_paths(self):
        for name in ("../x", "archive/old", "/tmp/secret", ".git/config"):
            self.assertRaises(ValueError, flow.local, self.root, name)
        self.assertNotIn("example", flow.public("token=example"))

    def test_same_name_objective_and_subscope(self):
        a = self.new("target")
        b = self.record(
            "new",
            title="target",
            criterion="different",
            objective="other",
            owner="A",
            next="work",
            decision="confirmed",
        )["id"]
        self.assertNotEqual(a, b)
        self.assertEqual(a, self.new("target"))
        for owner in ("rules", "execution"):
            flow.claim(
                self.root,
                "claim",
                {"id": a, "part": owner, "area": ["src/" + owner], "owner": owner},
            )
        for key, area in [(a, "docs"), (b, "src"), (b, "src/rules/tests")]:
            with self.assertRaises(ValueError):
                flow.claim(
                    self.root, "claim", {"id": key, "area": [area], "owner": "C"}
                )
        with self.assertRaises(ValueError):
            self.accept(a)
        self.accept(b)
        self.assertEqual(self.status()["main"], a)

    def test_failure_cannot_borrow_old_oracle(self):
        i = self.new()
        self.accept(i)
        self.record("fail", id=i, version="v2", evidence="proof.md", oracle="old")
        self.record("progress", id=i, status="待验")
        task = self.status()["items"][0]
        self.assertFalse(task["ready"])
        self.assertEqual(task["failures"][0]["version"], "v2")

    def align(self, **extra):
        payload = dict(
            stamp=self.status()["stamp"],
            files=[self.c["checklist"]],
            decision="核对现行原文",
            **extra,
        )
        with patch.object(
            sys,
            "argv",
            ["flow.py", "align", json.dumps(payload), "--root", str(self.root)],
        ):
            flow.main()

    def test_plain_numbered_scopes_and_unlabelled_rows(self):
        text = "- [x] 17 本机复核\n- [ ] 17 发布后再核\n- [ ] 未编号"
        self.c["focus"] = [dict(id="17", anchor="发布后再核")]
        rows = list(flow.native_entries(text + "\n- [ ] 12 月", self.c))
        self.assertEqual([r["id"] for r in rows], ["17", "17", "", ""])
        self.assertEqual(len({r["source"] for r in rows}), 4)
        self.assertNotEqual(rows[0]["kind"], rows[1]["kind"])

    def test_project_discussion_does_not_assign_a_task(self):
        info = dict(repo=self.root.name, verified=True, related=True, title="Discussion")
        self.c["related"] = [info, dict(info, repo="other"), dict(info, task="x")]
        flow.save(self.root / flow.CONFIG, self.c)
        self.assertEqual(self.status()["related"], [info])
        self.assertFalse(self.status()["claims"])

    def test_missing_reference_is_not_missing_behavior(self):
        (self.root / "cases.csv").write_text("id,x,title,ref\nA,x,goal,-\n")
        self.c["catalogs"] = {"cases.csv": "behavior"}
        self.assertEqual(next(flow.rows(self.root, self.c))["next"], "缺少断言引用")

    def test_archived_receipt_does_not_allow_active_source_or_symlink(self):
        import maintenance

        name = "docs/archive/old.md"
        with self.assertRaises(ValueError):
            flow.local(self.root, name)
        self.assertEqual(maintenance.receipt_path(flow, self.root, name), self.root / name)
        (self.root / "docs").mkdir()
        (self.root / "docs/archive").symlink_to(self.tmp)
        with self.assertRaises(ValueError):
            maintenance.receipt_path(flow, self.root, name)

    def test_incomplete_call_breakdown_never_shows_partial_total(self):
        row = dict(label="read", count=2, source="input", detail="sample",
                   sha256=flow.digest((self.root / "input").read_bytes()))
        self.c["calls"] = [row]
        alerts = []
        self.assertEqual(flow.call_breakdown(self.root, self.c, alerts)[0]["count"], 2)
        self.c["calls"].append(dict(row, source="absent"))
        self.assertEqual(flow.call_breakdown(self.root, self.c, alerts), [])
        self.assertTrue(alerts)

    def test_workspace_checks_fail_independently(self):
        work = self.tmp / "work"
        work.mkdir()
        files = [work / "first", work / "second"]
        for path in files:
            path.write_text("original")
        self.c["checks"] = [
            dict(evidence="work/" + p.name, sha256=flow.digest(p.read_bytes()), result="ok")
            for p in files
        ]
        def results():
            return [x["result"] for x in flow.check_summaries(self.root, self.c)]

        self.assertEqual(results(), ["ok", "ok"])
        files[0].write_text("different")
        self.assertNotEqual(results()[0], "ok")
        self.assertEqual(results()[1], "ok")
        files[0].unlink()
        self.assertNotEqual(results()[0], "ok")
        files[0].symlink_to(files[1])
        self.assertNotEqual(results()[0], "ok")

    def test_private_context_is_scoped_and_not_written_to_project(self):
        path = flow.state(self.root) / "local.json"
        private = dict(target=flow.data_key(self.root), project="Test", scope="local",
                       goal="wrong", focus=[], related=[dict(repo="app", verified=True,
                       related=True, title="private discussion")])
        flow.save(path, private)
        self.assertEqual(self.status()["goal"], "Goal")
        self.assertEqual(len(self.status()["related"]), 1)
        self.new()
        self.assertNotIn("private discussion", (self.root / flow.CONFIG).read_text())
        for mismatch in [dict(scope="foreign"), dict(target="other"),
                         dict(project="other"), dict(receipts=["@../file"])]:
            flow.save(path, dict(private, **mismatch))
            self.assertFalse(self.status()["related"])
            self.assertTrue(any("本机记录" in a for a in self.status()["alerts"]))

    def test_local_failed_receipt_cannot_supply_acceptance(self):
        ident = self.new()
        directory = flow.state(self.root)
        flow.save(directory / "local.json", dict(
            target=flow.data_key(self.root), project="Test", scope="local",
            receipts=["@event.json"], receiptVersion="v1"))
        flow.save(directory / "event.json", dict(
            project="Test", scope="local", version="v1", id=ident, result="failed", run="one"))
        self.assertTrue(any("未核失败" in a for a in self.status()["alerts"]))
        (directory / "local.json").unlink()
        self.assertNotIn("one", str(self.status()["alerts"]))
        self.assertNotIn("receipts", flow.read(self.root / flow.CONFIG))

    def test_clean_bind_validates_shared_quotes(self):
        (flow.state(self.root) / "sources.json").unlink()
        (self.root / "LIST.md").write_text("scope\n- [ ] **T1 collect** next\nstop")
        self.c["continueFrom"] = dict(action="next", basis="scope", stop="stop")
        flow.save(self.root / flow.CONFIG, self.c)
        flow.bind(self.root, self.c)
        self.assertEqual(self.status()["main"], "T1")
        (self.root / "LIST.md").write_text("scope\n- [x] **T1 collect** next\nstop")
        self.assertIsNone(self.status()["main"])

    def test_project_local_storage_is_ignored_and_excluded_from_context(self):
        import maintenance
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        base = self.root / ".delivery"
        self.assertEqual(maintenance.archive_root(flow, self.root), base / "archives")
        self.assertEqual(flow.state(self.root), base / "state")
        before = self.status()["stamp"]
        for folder in ("archives", "tmp", "handoffs", "dashboard", "evidence", "state"):
            flow.atomic(base / folder / "old.md", "PRIVATE_STALE_INSTRUCTION")
        self.assertEqual(before, self.status()["stamp"])
        self.assertFalse(any(base in f.parents for f in maintenance.active_files(self.root)))
        page = Path(flow.dashboard(self.root, launch=False))
        self.assertEqual(page, base / "dashboard/index.html")
        self.assertNotIn("PRIVATE_STALE_INSTRUCTION", page.read_text())
        self.assertEqual(self.status()["stamp"], before)
        self.assertEqual(flow.git(self.root, "ls-files", "--others", "--exclude-standard",
                                  "--", ".delivery"), flow.CONFIG)
        self.assertRaises(ValueError, flow.publish, [self.root, self.root], page)
        self.assertRaises(ValueError, flow.local, self.root, ".delivery/state/old.md")
        (self.root / "input").write_text("different")
        self.assertRaises(ValueError, flow.dashboard, self.root, False, False)
        flow.dashboard(self.root, refresh=True, launch=False)
        subprocess.run(["git", "add", "-f", ".delivery/state/old.md"], cwd=self.root, check=True)
        self.assertRaises(ValueError, self.status)

    def test_private_bind_and_cross_project_snapshot_rejected(self):
        for fields in (dict(related=[]), dict(calls=[]), dict(receipts=["@run.json"])):
            self.assertRaises(ValueError, flow.bind, self.root, dict(self.c, **fields))
        other = self.tmp / "other" / flow.BOARD
        self.assertRaises(ValueError, flow.publish, [self.root], other)
        self.assertFalse(other.exists())
        self.assertRaises(ValueError, flow.publish, [self.root], self.tmp / "other.html")
        subprocess.run([sys.executable, str(TOOL / "flow.py"), "publish", ".", "--out", flow.BOARD],
                       cwd=self.root, check=True, capture_output=True)
        path = ".delivery/evidence/test.log"
        flow.atomic(self.root / path, "result")
        self.assertTrue(flow.receipt_matches(self.root, path, flow.digest(b"result")))
        self.assertFalse(flow.receipt_matches(self.root, ".delivery/evidence/../../input",
                                              flow.digest(b"initial")))

    def test_task_thread_is_only_available_with_private_state(self):
        ident = self.new()
        thread = dict(verified=True, repo=self.root.name, task=ident, host="local",
                      id="private-session", title="discussion", scope="sample", checked="today")
        for extra in (dict(thread=thread), dict(localEvidence="private")):
            self.assertRaises(ValueError, flow.bind, self.root, dict(self.c, focus=[extra]))
        private = flow.state(self.root) / "local.json"
        flow.save(private, dict(target=flow.data_key(self.root), project="Test",
                                scope="local", threads={ident: thread}))
        self.assertEqual(self.status()["items"][0]["thread"], thread)
        flow.publish([self.root], self.page)
        self.assertIn("private-session", self.page.read_text())
        self.record("progress", id=ident, status="进行中", next="verify")
        for name in (flow.CONFIG, "LIST.md"):
            self.assertNotIn("private-session", (self.root / name).read_text())
        private.unlink()
        self.assertNotIn("thread", self.status()["items"][0])
        flow.publish([self.root], self.page)
        self.assertNotIn("private-session", self.page.read_text())

    def test_private_attachment_requires_explicit_selection(self):
        selected = ".delivery/evidence/test.md"
        flow.atomic(self.root / selected, "proof")
        flow.atomic(self.root / ".delivery/evidence/other.md", "private")
        request = {"stamp": self.status()["stamp"], "note": "check", "files": [selected]}
        base = Path(flow.handoff(self.root, request)["entry"]).parent
        self.assertEqual((base / selected).read_text(), "proof")
        self.assertFalse((base / ".delivery/evidence/other.md").exists())
        self.assertTrue(flow.receive(self.root, {"out": str(base)})["same"])
        (base / selected).write_text("changed")
        self.assertEqual(flow.receive(self.root, {"out": str(base)})["missing"], [selected])
        for forbidden in [".delivery/evidence/index.json", ".delivery/state/local.json"]:
            self.assertRaises(ValueError, flow.handoff, self.root, dict(request, files=[forbidden]))

    def test_local_handoff_and_directory_guard(self):
        s = self.status()
        result = flow.handoff(self.root, {"stamp": s["stamp"], "note": "待核"})
        folder = Path(result["entry"]).parent
        self.assertEqual(folder.parent, self.root / ".delivery/handoffs")
        self.assertTrue(flow.receive(self.root, {"out": str(folder)})["same"])
        (self.root / ".delivery/dashboard").symlink_to(self.tmp)
        self.assertRaises(ValueError, flow.dashboard, self.root, True, False)

    def test_native_quote_recheck(self):
        src = self.root / "LIST.md"
        src.write_text("限定范围\n- [ ] **T1 采集** 收集原始回执\n缺权限停止")
        q = {"action": "收集原始回执", "basis": "限定范围", "stop": "缺权限停止"}
        self.align(continueFrom=q)
        self.assertEqual(self.status()["main"], "T1")
        src.write_text(src.read_text().replace("限定范围", "全局暂停"))
        self.assertIsNone(self.status()["main"])
        with self.assertRaises(ValueError):
            self.align(continueFrom=q)
        src.write_text("限定范围\n- [x] **T1 采集** 收集原始回执\n缺权限停止")
        with self.assertRaises(ValueError):
            self.align(continueFrom=q)

    def test_unmapped_prose_rule(self):
        (self.root / "LIST.md").write_text("执行范围\n下一步，打开同版本回执")
        q = {
            "action": "下一步，打开同版本回执",
            "basis": "执行范围",
            "stop": {"file": "AGENTS.md", "quote": "initial"},
        }
        self.align(continueFrom=q)
        self.assertEqual(self.status()["focus"][-1]["locations"]["stop"], "AGENTS.md:1")
        (self.root / "AGENTS.md").write_text("新决定")
        self.assertIsNone(self.status()["main"])
        with self.assertRaises(ValueError):
            self.align(
                continueFrom=dict(q, stop={"file": "proof.md", "quote": "initial"})
            )

    def test_native_alias_and_stop(self):
        (self.root / "LIST.md").write_text("previous\nremaining\ncompleted")
        self.c["focus"] = [
            {
                "id": n,
                "anchor": n,
                "title": n,
                "next": n,
                "status": s,
                "layerClosed": n == "previous",
                "ready": True,
            }
            for n, s in [
                ("previous", "失败"),
                ("remaining", "开发中"),
                ("completed", "已完成"),
            ]
        ]
        flow.save(self.root / flow.CONFIG, self.c)
        self.align()

        self.assertEqual(self.status()["main"], "remaining")
        self.assertEqual(self.status()["items"][-1]["status"], "待复验")
        self.assertFalse(self.status()["items"][-1]["ready"])
        (self.root / "LIST.md").write_text("暂停\nprevious\nremaining\ncompleted")
        self.assertIsNone(self.status()["main"])

    def test_unnumbered_and_missing_receipt(self):
        i = self.new()
        self.accept(i)
        (self.root / "SPEC.md").write_text(
            "new requirement\n" + (self.root / "SPEC.md").read_text()
        )
        self.assertIn("查漏", str(self.status()["alerts"]))
        self.c["receipts"] = ["missing.json"]
        flow.save(self.root / flow.CONFIG, self.c)
        self.assertEqual(self.status()["items"][0]["status"], "待复验")

    def test_structured_handoff(self):
        data = {
            "stamp": self.status()["stamp"],
            "out": str(self.tmp / "send"),
            "note": "ready",
        }
        for file, body in [
            ("a.json", json.dumps({"nested": [{"access_token": "dummy"}]})),
            ("a.csv", "name,password\nexample,dummy"),
        ]:
            (self.root / file).write_text(body)
            with self.assertRaises(ValueError):
                flow.handoff(self.root, dict(data, files=[file]))
        for missing in [["api_key=dummy"], [{"token": "dummy"}]]:
            with self.assertRaises(ValueError):
                flow.handoff(self.root, dict(data, missing=missing))
        self.assertFalse((self.tmp / "send").exists())

    def test_same_head_different_changes(self):
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        self.c.pop("dependencies")
        flow.save(self.root / flow.CONFIG, self.c)
        i = self.new()
        self.accept(i)
        old = self.status()
        self.assertEqual(old["items"][0]["status"], "已验收")
        (self.root / "input").write_text("revised")
        self.assertNotEqual(old["stamp"], self.status()["stamp"])
        self.assertEqual(self.status()["items"][0]["status"], "待复验")

    def test_copy_guards_and_rollback(self):
        import maintenance as m

        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        (self.root / "docs").mkdir()
        (self.root / "AGENTS.md").write_text("[list](LIST.md)")
        c = self.c
        for n in ["a", "b"]:
            (self.root / f"docs/{n}.md").write_text("obsolete")

        def duplicate(a, b):
            return {
                "file": f"docs/{a}.md",
                "action": "duplicate",
                "keep": f"docs/{b}.md",
                "sha": flow.digest(b"obsolete"),
                "reason": "old",
                "closed": True,
            }

        def run(cmd, **kw):
            s = self.status()
            d = {k: s[k] for k in ("repo", "target", "project", "checklist", "stamp")}
            d.update(apply=True, decision="isolated", action=cmd)
            with patch.object(Path, "cwd", return_value=self.root):
                return m.run(flow, self.root, cmd, dict(d, **kw))

        with self.assertRaises(ValueError):
            run("health", operations=[duplicate("a", "b"), duplicate("b", "a")])
        with self.assertRaises(ValueError):
            run("health", target="other")
        (self.root / "AGENTS.md").write_text("[list](wrong/LIST.md)")
        with self.assertRaises(ValueError):
            run("health")
        (self.root / "AGENTS.md").write_text("[list](LIST.md)")
        for name in [
            "README.md",
            ".agents/skills/example/SKILL.md",
            "tests/read_docs.py",
        ]:
            ref = self.root / name
            ref.parent.mkdir(exist_ok=True, parents=True)
            ref.write_text("see docs/a.md")
            with self.assertRaisesRegex(ValueError, "活动引用"):
                run("health", operations=[duplicate("a", "b")])
            ref.unlink()
        self.assertTrue(run("health")["findings"]["duplicateCandidates"])
        entry = self.root / "AGENTS.md"
        entry.write_text("[list](LIST.md)\n旧指导\n保留失败")
        correction = {
            "file": "AGENTS.md",
            "action": "correct",
            "reason": "误导",
            "old": "旧指导",
            "new": "新指导",
            "sha": flow.digest(entry.read_bytes()),
        }
        with self.assertRaises(ValueError):
            run("health", operations=[correction])
        ev = self.root / "docs/receipt.md"
        ev.write_text("本机验证失败")
        evidence = {
            "file": "docs/receipt.md",
            "quote": "本机验证失败",
            "sha": flow.digest(ev.read_bytes()),
        }
        for bad in [
            "initial",
            dict(evidence, sha="old"),
            dict(evidence, quote="未发生"),
        ]:
            with self.assertRaises(ValueError):
                run("health", operations=[dict(correction, basis=bad)])
        self.assertTrue(
            run("health", operations=[dict(correction, basis=evidence)])["applied"]
        )
        self.assertEqual(entry.read_text(), "[list](LIST.md)\n新指导\n保留失败")
        entry.write_text("[list](LIST.md)")
        write = flow.atomic

        def stop(path, text):
            if path == self.root / flow.CONFIG:
                raise OSError("cancel")
            write(path, text)

        with patch.object(flow, "atomic", side_effect=stop), self.assertRaises(OSError):
            run("migrate")
        self.assertEqual(flow.read(self.root / flow.CONFIG), c)
        self.assertFalse((self.root / m.TARGET).exists())
        self.assertEqual((self.root / "AGENTS.md").read_text(), "[list](LIST.md)")
        self.assertFalse((flow.HOME / "archives").exists())

    def test_mixed_document_and_script_references(self):
        import maintenance as m

        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        (self.root / "AGENTS.md").write_text("[list](LIST.md)")
        external = tempfile.TemporaryDirectory()
        self.addCleanup(external.cleanup)
        other = patch.object(flow, "HOME", Path(external.name) / "codex-delivery")
        other.start()
        self.addCleanup(other.stop)
        (self.root / "README.md").write_text("[现行](docs/mixed.md#保留验证失败)")
        old = self.root / "docs/mixed.md"
        old.parent.mkdir()
        old.write_text("## 保留验证失败\n## 旧指引\n停止使用的历史版本")
        part = "## 旧指引\n停止使用的历史版本"
        op = {
            "file": "docs/mixed.md",
            "action": "archive",
            "fragment": part,
            "reason": "仅过期部分",
            "closed": True,
            "sha": flow.digest(old.read_bytes()),
        }
        script = self.root / "verify.py"

        def run():
            s = self.status()
            with patch.object(Path, "cwd", return_value=self.root):
                return m.run(
                    flow,
                    self.root,
                    "health",
                    dict(
                        s,
                        apply=True,
                        decision="隔离副本",
                        action="health",
                        operations=[op],
                    ),
                )

        script.write_text('source="docs/mixed.md#旧指引"')
        with self.assertRaisesRegex(ValueError, "活动引用"):
            run()
        script.unlink()
        result = run()
        self.assertEqual(old.read_text(), "## 保留验证失败\n")
        self.assertEqual(Path(result["receipts"][0]["location"]).read_text(), part)
        self.assertEqual(m.review_archives(flow, self.root)[0]["status"], "已归档")
        base = self.root / ".delivery/archives"
        receipt, = flow.read(base / "index.json")["receipts"]
        self.assertTrue((base / receipt).is_file())
        script.write_text(part)
        self.assertEqual(m.review_archives(flow, self.root)[0]["status"], "待核")

    def test_linked_tree_does_not_take_authority(self):
        common = str(self.root / ".git")
        other = self.tmp / "alternate"
        other.mkdir()
        with patch.object(flow, "git", return_value=common):
            self.assertEqual(flow.authority(other), self.root)
            (self.root / flow.CONFIG).unlink()
            with self.assertRaises(ValueError):
                flow.scan(other)

    def test_normal_failed_run_is_not_lost(self):
        i = self.new()
        self.accept(i)
        event = {
            "project": "Test",
            "scope": "local",
            "id": i,
            "run": "independent",
            "version": "v1",
        }
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import unittest; unittest.TestCase().assertEqual(1,2)",
            ],
            check=False,
            cwd=self.root,
            capture_output=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.c["receipts"] = ["result.json"]
        flow.save(self.root / flow.CONFIG, self.c)
        flow.save(
            self.root / "result.json",
            dict(event, result="failed" if result.returncode else "passed"),
        )
        self.assertEqual(self.status()["items"][0]["status"], "失败")
        with self.assertRaises(ValueError):
            self.accept(i)

    def test_interruption_requires_current_verified_dependency(self):
        task = self.new("original")
        manual = self.new("manual")
        extra = self.new("extra")
        self.record(
            "pause",
            id=manual,
            decision="explicit",
            restore="wait for another instruction",
        )
        self.record(
            "pause",
            id=task,
            decision="interrupt",
            restore="once accepted",
            reason="shared resource",
            resumeAfter=extra,
        )

        def invitations():
            return [t["id"] for t in self.status()["items"] if t.get("resumeReady")]

        self.assertFalse(invitations())
        self.accept(extra)
        self.assertEqual(invitations(), [task])
        (self.root / "proof.md").write_text("changed")
        self.assertFalse(invitations())
        self.assertEqual(
            next(x for x in self.status()["items"] if x["id"] == task)["status"], "暂停"
        )

    def test_unversioned_failure_never_inherits_acceptance(self):
        task = self.new()
        self.accept(task)
        self.c.update(receipts=["run.json"], environment="local")
        flow.save(self.root / flow.CONFIG, self.c)
        event = {
            "id": task,
            "scope": "local",
            "project": "Test",
            "run": "n",
            "result": "failed",
        }
        for record in [dict(event, version="v1"), dict(event, environment="local")]:
            flow.save(self.root / "run.json", record)
            t = self.status()["items"][0]
            self.assertEqual(t["status"], "待复验")
            self.assertFalse(t["ready"])
            with self.assertRaises(ValueError):
                self.accept(task)

    def test_claimed_branch_edits_change_stamp_and_block_early_release(self):
        ident = self.new()
        branch = self.tmp / "branch"
        branch.mkdir()
        owner = self.root

        def paths(root, *args):
            if args[0] == "worktree":
                return {"worktree " + str(branch)}
            if "--diff-filter=U" in args:
                return set()
            return {"input"} if root == branch else set()

        with (
            patch.object(flow, "authority", return_value=owner),
            patch.object(flow, "shared", return_value=self.tmp / "claims"),
            patch.object(flow, "git_paths", side_effect=paths),
            patch.object(flow, "git", return_value="rev"),
        ):
            d = flow.claim(
                branch, "claim", {"id": ident, "owner": "B", "area": ["input"]}
            )
            (branch / "input").write_text("partial")
            before = self.status()
            self.assertEqual(before["items"][0]["status"], "待集成")
            (branch / "input").write_text("complete")
            self.assertNotEqual(before["stamp"], self.status()["stamp"])
            with self.assertRaises(ValueError):
                flow.claim(branch, "release", d)
            (owner / "input").write_text("complete")
            flow.claim(branch, "release", d)
            self.assertFalse(self.status()["claims"])

    def test_tested_inputs_do_not_replace_project_dependencies(self):
        i = self.new()
        code = self.root / "unit.py"
        code.write_text("a")
        args = {
            "id": i,
            "oracle": "input and code",
            "evidence": "proof.md",
            "version": "v1",
            "integrated": "yes",
        }
        for invalid in [[], ["missing"], ["proof.md"], ["../other"]]:
            with self.assertRaises(ValueError):
                self.record("accept", inputs=invalid, **args)
        self.record("accept", inputs=["unit.py"], **args)
        (self.root / "other.txt").write_text("irrelevant")
        self.assertTrue(self.status()["items"][0]["ready"])
        for path in [code, self.root / "input"]:
            before = path.read_text()
            path.write_text("changed")
            self.assertEqual(self.status()["items"][0]["status"], "待复验")
            path.write_text(before)

    def test_unmerged_paths_are_scoped(self):
        task = {"id": "task", "inputs": ["src/current.py"], "evidence": "proof.txt"}
        conflicts = [
            "src/other.py",
            "src/current.py",
            "input",
            "proof.txt",
            "AGENTS.md",
        ]
        self.assertEqual(
            flow.affected_conflicts(self.c, task, conflicts), conflicts[1:]
        )
        self.assertEqual(
            flow.affected_conflicts({}, {"id": "unknown"}, conflicts), conflicts
        )
        self.assertEqual(
            flow.affected_conflicts(
                self.c, dict(task, assignment=[{"area": ["src"]}]), conflicts
            ),
            conflicts,
        )

    def test_proof_scope_is_independent_of_owner_and_next(self):
        original = {
            "id": "a",
            "next": "one",
            "owner": "a",
            "oracle": "local",
            "version": "v1",
        }
        self.assertEqual(
            flow.proof_scope(original),
            flow.proof_scope(dict(original, next="two", owner="b")),
        )
        self.assertNotEqual(
            flow.proof_scope(original), flow.proof_scope(dict(original, version="v2"))
        )


if __name__ == "__main__":
    unittest.main()
