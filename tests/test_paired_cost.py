from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from foundry.paired_cost import report, summarize


class PairedCostTests(unittest.TestCase):
    def setUp(self):
        self.plan = {"shared": ["AB", "BA"]}
        self.rows = [dict(group="shared", i=i, arm=arm, code=0, wall=t)
                     for i, order in enumerate(self.plan["shared"])
                     for arm, t in zip(order, (2, 5))]

    def test_order_and_unknown_fields(self):
        self.rows[0]["wait_seconds"] = 0
        self.rows[1]["wait_seconds"] = 1
        summary = summarize(self.plan, self.rows)
        metrics = summary["groups"]["shared"]["metrics"]
        self.assertEqual(metrics["wall"], dict(delta=[3, -3], median=0, worst=3))
        self.assertEqual(metrics["wait_seconds"], dict(delta=[1, None]))
        self.assertIsNone(metrics["tokens"])
        self.assertEqual(summary["net_benefit"], "unverified")

    def test_wait_is_part_of_wall_time(self):
        self.rows[0]["wait_seconds"] = 3
        with self.assertRaisesRegex(ValueError, "wait_seconds"):
            summarize(self.plan, self.rows)

    def test_failed_work_keeps_cost_but_cannot_count_as_delivery(self):
        for row in self.rows:
            row.update(delivery_seconds=row["wall"], human_minutes=2)
        self.rows[1]["code"] = 1
        result = summarize(self.plan, self.rows)
        metrics = result["groups"]["shared"]["metrics"]
        self.assertEqual(metrics["delivery_seconds"], {"delta": [None, -3]})
        self.assertEqual(metrics["wall"]["delta"], [3, -3])
        self.assertEqual(metrics["human_minutes"]["delta"], [0, 0])

    def test_missed_regression_and_unknown_verdict_are_not_deliveries(self):
        spec = {"shared": dict(orders=["AB", "BA"], checks={"loss": "block"})}
        for row in self.rows:
            row.update(delivery_seconds=row["wall"],
                       checks={"loss": dict(decision="block", evidence="log")})
        self.rows[0]["checks"]["loss"]["decision"] = "allow"
        self.rows[2]["checks"] = {}
        result = summarize(spec, self.rows)
        self.assertIsNone(result["groups"]["shared"]["metrics"]["delivery_seconds"])
        self.assertEqual(result["groups"]["shared"]["metrics"]["wall"]["delta"], [3, -3])

    def test_failure_is_retained(self):
        self.rows[-1]["code"] = 1
        self.rows[1]["missing"] = ["node"]
        result = summarize(self.plan, self.rows)
        self.assertEqual(result["state"], "failed")
        self.assertEqual(len(result["failures"]), 2)
        self.assertEqual(result["groups"]["shared"]["pairs"], 2)

    def test_reject_bad_population_or_timing(self):
        for rows in [self.rows[:-2], self.rows[::-1], self.rows[:2] * 2]:
            with self.assertRaises(ValueError):
                summarize(self.plan, rows)
        for bad in (-1, True, float("nan"), float("inf")):
            self.rows[0]["wall"] = bad
            with self.assertRaises(ValueError):
                summarize(self.plan, self.rows)

    def strict_plan(self):
        for row in self.rows:
            row.update(expected=5, count=5, missing=[], extra=[], repeats=0)
            if row["arm"] == "B":
                row.update(state="passed", receipt=dict(state="passed", aligned=True,
                           expected=2, discovered=2, recorded=2, evidence=str(row["i"])))
        return {"shared": dict(orders=self.plan["shared"], nodes=5, receipt_nodes={"B": 2},
                               wall_limits=dict(median=0, worst=3))}

    def test_frozen_denominator_and_receipts(self):
        plan = self.strict_plan()
        self.assertEqual(summarize(plan, self.rows)["failures"], [])
        for update in (dict(count=4, expected=4), dict(repeats=1), dict(missing=None),
                       dict(receipt=None), dict(state=None)):
            rows = self.rows.copy()
            rows[1] = dict(rows[1], **update)
            self.assertEqual(summarize(plan, rows)["state"], "failed")
        for update in (dict(evidence="1"), dict(recorded=1), dict(aligned=False)):
            rows = self.rows.copy()
            rows[1] = dict(rows[1], receipt=dict(rows[1]["receipt"], **update))
            self.assertEqual(summarize(plan, rows)["state"], "failed")

    def test_frozen_limits_preserve_deltas(self):
        plan = self.strict_plan()
        self.rows[1]["wall"] += 1
        result = summarize(plan, self.rows)
        self.assertEqual([f["stat"] for f in result["failures"]], ["median", "worst"])
        self.assertEqual(result["groups"]["shared"]["metrics"]["wall"]["delta"], [4, -3])
        for update in (dict(nodes=True), dict(receipt_nodes={"C": 1}),
                       dict(wall_limits={"median": 0}), dict(limit=1)):
            with self.assertRaises(ValueError):
                summarize({"shared": dict(plan["shared"], **update)}, self.rows)

    def test_clock_and_counts(self):
        row = self.rows[0]
        row.update(start_ns=10, end_ns=2000000010)
        self.assertEqual(summarize(self.plan, self.rows)["failures"], [])
        for change in (dict(wall=1), dict(start_ns=None), dict(end_ns=9),
                       dict(tokens=0.5), dict(repeats=1.5)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                summarize(self.plan, [row | change, *self.rows[1:]])

    def test_quality_denominators_come_from_plan(self):
        plan = {"shared": dict(orders=["AB", "BA"], checks={"change": "allow", "loss": "block"})}
        for row in self.rows:
            row["checks"] = {key: dict(decision=decision, evidence=f"{row['i']}-{row['arm']}-{key}")
                             for key, decision in plan["shared"]["checks"].items()}
        self.assertEqual(summarize(plan, self.rows)["failures"], [])
        self.rows[0]["checks"]["loss"]["decision"] = "allow"
        self.rows[1]["checks"]["change"]["decision"] = "block"
        del self.rows[2]["checks"]["loss"]
        self.rows[3]["checks"]["change"]["evidence"] = ""
        result = summarize(plan, self.rows)
        self.assertEqual(len(result["failures"]), 4)
        quality = result["groups"]["shared"]["quality"]
        self.assertEqual(quality["A"]["misses"], dict(errors=1, total=2, unknown=0, rate=0.5))
        self.assertEqual(quality["B"]["false_blocks"], dict(errors=1, total=2, unknown=0, rate=0.5))
        for arm, metric in (("A", "false_blocks"), ("B", "misses")):
            self.assertEqual(quality[arm][metric], dict(errors=0, total=2, unknown=1, rate=None))
        self.assertEqual(result["net_benefit"], "unverified")

    def test_unplanned_checks_are_not_silently_ignored(self):
        self.rows[0]["checks"] = {"change": {"decision": "allow", "evidence": "x"}}
        with self.assertRaises(ValueError):
            summarize(self.plan, self.rows)
        with self.assertRaises(ValueError):
            summarize({"shared": dict(orders=["AB","BA"], checks={"change": "pass"})}, self.rows)

    def test_expected_block_exit_requires_observed_block(self):
        plan = {"shared": dict(orders=["AB", "BA"], checks={"loss": "block"}, block_exit=1)}
        for row in self.rows:
            row.update(code=1, checks={"loss": dict(decision="block", evidence="log")})
        self.assertEqual(summarize(plan, self.rows)["failures"], [])
        for update in (dict(code=0), dict(code=2), dict(checks={}), dict(code=-1)):
            result = summarize(plan, [self.rows[0] | update, *self.rows[1:]])
            self.assertEqual(result["state"], "failed")
            misses = result["groups"]["shared"]["quality"]["A"]["misses"]
            self.assertEqual(misses["unknown"], 1)
            self.assertIsNone(misses["rate"])
        with self.assertRaises(ValueError):
            summarize({"shared": plan["shared"] | {"block_exit": True}}, self.rows)

    def test_block_run_can_exceed_frozen_wait_limit(self):
        spec = dict(orders=["AB", "BA"], checks={"loss": "block"}, block_exit=1,
                    wall_limits=dict(median=-2, worst=-1))
        for row in self.rows:
            row.update(code=1, checks={"loss": dict(decision="block", evidence="log")})
        result = summarize({"shared": spec}, self.rows)
        self.assertEqual([f["stat"] for f in result["failures"]], ["median", "worst"])
        for limits in (None, {"median": 0}, {"median": 1, "worst": 0}):
            with self.assertRaises(ValueError):
                summarize({"shared": spec | {"wall_limits": limits}}, self.rows)

    def test_report_requires_original_verify_receipt(self):
        with TemporaryDirectory() as tmp:
            plan, ledger = Path(tmp) / "plan", Path(tmp) / "ledger"
            plan.write_text(json.dumps({"shared": dict(orders=["AB"], checks={"loss": "block"},
                                                       block_exit=1, block_error="changed")}))
            pin = sha256(plan.read_bytes()).hexdigest()
            rows = self.rows[:2]
            for i, row in enumerate(rows):
                row.update(code=1, run_id=f"run-{i}", start_ns=i*10**10, end_ns=i*10**10+row["wall"]*10**9)
                path = Path(tmp) / row["arm"]
                path.write_text(json.dumps(row | dict(stdout=json.dumps(
                    dict(action="verify", ok=False, error="changed")))))
                row["checks"] = {"loss": dict(evidence=path.name, decision="block",
                                              sha256=sha256(path.read_bytes()).hexdigest())}
            ledger.write_text("\n".join(map(json.dumps, rows)))
            self.assertEqual(report(plan, pin, ledger)["failures"], [])
            path.write_text(path.read_text().replace("changed", "invalid"))
            for mode in ("digest", "reason", "missing"):
                if mode == "reason":
                    row["checks"]["loss"]["sha256"] = sha256(path.read_bytes()).hexdigest()
                    ledger.write_text("\n".join(map(json.dumps, rows)))
                if mode == "missing":
                    path.unlink()
                misses = report(plan, pin, ledger)["groups"]["shared"]["quality"]["B"]["misses"]
                self.assertEqual(misses["unknown"], 1)
                self.assertIsNone(misses["rate"])

    def test_report_rejects_reused_misassigned_and_overlapping_runs(self):
        with TemporaryDirectory() as tmp:
            plan, ledger = Path(tmp) / "plan", Path(tmp) / "ledger"
            plan.write_text(json.dumps({"shared": dict(orders=["AB"], checks={"ok": "allow"})}))
            pin = sha256(plan.read_bytes()).hexdigest()
            a, b = self.rows[:2]
            a.update(run_id="first", start_ns=0, end_ns=2_000_000_000)
            b.update(run_id="second", start_ns=3_000_000_000, end_ns=8_000_000_000)

            def check(row, change=None):
                for item in (a, row):
                    path = Path(tmp) / item["arm"]
                    receipt = item | dict(decisions={"ok": "allow"})
                    if item is row:
                        receipt.update(change or {})
                    path.write_text(json.dumps(receipt))
                    item["checks"] = {"ok": dict(evidence=path.name, decision="allow",
                                                  sha256=sha256(path.read_bytes()).hexdigest())}
                ledger.write_text("\n".join(map(json.dumps, (a, row))))
                return report(plan, pin, ledger)

            self.assertFalse(check(b)["failures"])
            b["delivery_seconds"] = 1
            result = check(b, {"delivery_seconds": 4})
            self.assertEqual(result["state"], "failed")
            del b["delivery_seconds"]
            for change in (dict(arm="A"), dict(i=1), dict(group="other"), dict(run_id="wrong")):
                with self.subTest(change=change):
                    self.assertTrue(check(b, change)["failures"])
            for change in (dict(run_id="first"), dict(start_ns=1, end_ns=5_000_000_001)):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    check(b | change)
            ledger.write_text("\n".join(map(json.dumps, (a, a | dict(arm="B")))))
            with self.assertRaises(ValueError):
                report(plan, pin, ledger)

    def test_duplicate_ledger_exit_cannot_replace_failure(self):
        with TemporaryDirectory() as tmp:
            plan, ledger = Path(tmp) / "plan", Path(tmp) / "ledger"
            plan.write_text('{"shared":["AB"]}')
            ledger.write_text('{"group":"shared","i":0,"arm":"A","wall":1,"code":1,"code":0}\n')
            with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
                report(plan, sha256(plan.read_bytes()).hexdigest(), ledger)
