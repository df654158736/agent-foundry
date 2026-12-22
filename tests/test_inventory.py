import unittest
from pathlib import Path
from hashlib import sha256

from foundry.test_inventory import reconcile


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.a = "tests/test_a.py::test_first"
        self.b = "tests/test_b.py::test_second"
        self.nodes = [self.a, self.b]
        self.full = dict(files=["tests/test_a.py", "tests/test_b.py"],
                         nodes=dict.fromkeys(self.nodes, "passed"), status=0)
        self.partial = dict(files=["tests/test_a.py"], nodes={self.a: "passed"}, status=0)

    def test_order_is_free(self):
        self.assertTrue(reconcile("tests", self.nodes[::-1], self.full, self.full)["aligned"])

    def test_required_function_outside_primary_scope(self):
        baseline = self.partial | {"required_functions": [self.b]}
        def check(outcomes, deselected=()):
            report = self.full | {"nodes": self.partial["nodes"] | outcomes, "deselected": deselected}
            return reconcile("tests/test_a.py", [self.a], baseline, report)["aligned"]
        self.assertFalse(check({}))
        self.assertFalse(check({self.b: "skipped"}))
        self.assertFalse(check({self.b: "failed"}))
        self.assertFalse(check({self.b + "[1]": "passed"}, [self.b + "[2]"]))
        self.assertTrue(check({self.b + "[1]": "passed", self.b + "[2]": "passed"}))

    def test_two_incomplete_plans(self):
        result = reconcile("tests", self.nodes, self.partial, self.partial)
        self.assertFalse(result["aligned"])
        self.assertEqual(result["absent_in_both"], [self.b])
        self.assertEqual(result["gaps"]["unplanned"], [self.b])

    def test_removed_from_source_and_plan(self):
        result = reconcile("tests", [self.a], self.full, self.partial)
        self.assertFalse(result["aligned"])
        self.assertEqual(result["gaps"]["removed"], [self.b])

    def test_unfinished_and_failed(self):
        for status in ["failed", "skipped", "blocked", None]:
            actual = {self.a: "passed"}
            if status:
                actual[self.b] = status
            result = reconcile("tests", self.nodes, self.full, self.full | {"nodes": actual})
            self.assertFalse(result["aligned"])
        self.assertFalse(reconcile("tests", self.nodes, self.full, self.full | {"status": 1})["aligned"])

    def test_retirement_requires_frozen_review_and_actual_replacements(self):
        replacement = self.b + "[0]"
        record = dict(scope="tests", owner="builder", reviewer="checker", decision="approved",
                      reason="expanded matrix", evidence=Path(__file__).name, source="a"*64,
                      evidence_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                      expires="2099-12-31", replacements=[replacement])
        def inspect(change=None, source="a"*64, status="passed"):
            baseline = self.full | {"retirements": {self.b: record | (change or {})}}
            report = self.full | {"nodes": {self.a: "passed", replacement: status}}
            return reconcile("tests", [self.a, replacement], baseline, report, reviewed_source=source,
                             review_root=Path(__file__).resolve().parent)

        accepted = inspect()
        self.assertTrue(accepted["aligned"])
        self.assertEqual(accepted["expected"], 2)
        self.assertEqual(accepted["added"], [replacement])
        self.assertEqual(accepted["retired"][self.b], record)
        for change in (dict(reviewer="builder"), dict(expires="2001-01-01"), dict(evidence=""),
                       dict(scope="other"), dict(decision="pending"), dict(replacements=[replacement, self.b])):
            with self.subTest(change=change):
                self.assertIn(self.b, inspect(change)["gaps"]["removed"])
        for result in (inspect(source=None), inspect(source="b"*64), inspect(status="skipped"),
                       inspect(status="failed")):
            self.assertFalse(result["aligned"])
            self.assertEqual(result["expected"], 3)
        baseline = self.full | {"retirements": {self.b: record}}
        result = reconcile("tests", self.nodes, baseline, self.partial, reviewed_source="a"*64)
        self.assertIn(self.b, result["gaps"]["missing"])
        self.assertFalse(result["retired"])

    def test_bad_discovery(self):
        for nodes in ([], [self.a, self.a], ["elsewhere/test_bad.py::test"]):
            with self.assertRaises(ValueError):
                reconcile("tests", nodes, self.full, self.full)
