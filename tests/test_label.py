from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from foundry.label import candidate, compare, select


class LabelTests(unittest.TestCase):
    def test_calendar_period_is_explicit_and_inclusive(self):
        for text, window in (
            ("2024 年 2 月", "2024-02-01~2024-02-29"),
            ("2024年第一季度", "2024-01-01~2024-03-31"),
            ("2024 年全年", "2024-01-01~2024-12-31"),
            ("2024年2月29日至6月30日", "2024-02-29~2024-06-30"),
            ("2024 全年", "2024-01-01~2024-12-31"),
            ("2024-01-01 ～ 2024-04-02", "2024-01-01~2024-04-02"),
        ):
            self.assertEqual(compare(text, window, "calendar"), "match")
            self.assertEqual(compare("2024年1月", window, "calendar"), "conflict")
        for text in ("2024年", "2024年13月", "2024年1月或2月", "非2024年全年",
                     "2023年2月29日至3月1日", "2024年12月31日至1月1日",
                     "2023-02-29~2023-03-01", "2024-03-01~2024-02-29", "2024年1 2月", 2024):
            self.assertEqual(compare(text, text, "calendar"), "invalid")
        self.assertEqual(compare(None, "2024 全年", "calendar"), "missing")

    def put(self, name, payload):
        raw = json.dumps(payload).encode()
        (self.root / name).write_bytes(raw)
        return sha256(raw).hexdigest()

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        inputs = {"document": self.put("doc", dict(id="x", value="1.00", period="a~b")),
                  "trace": self.put("run", dict(id="x", value=1, dates=["a", "b"]))}
        scores = self.put("scores", dict(case="x", inputs=inputs, history=[
            dict(revision="first", failed=["binding"]), dict(revision="second", failed=[])]))
        self.recipe = dict(case="x", document=dict(file="doc", case=["id"]),
                           trace=dict(file="run", case=["id"]), scores="scores",
                           fields=dict(amount=dict(document=["value"], trace=["value"], kind="decimal"),
                                       period=dict(document=["period"], trace=dict(
                                           join="~", parts=[["dates", 0], ["dates", -1]]))))
        self.policy = dict(required=["amount", "period"], scores=scores, active_revision="second",
                           recipe=self.put("recipe", self.recipe),
                           evidence={"script": self.put("script", "scorer-v1")})
        self.pin = self.put("policy", self.policy)

    def extract(self, revision="second"):
        return candidate(self.root, "recipe", revision, "policy", self.pin)

    def test_ambiguous_json_never_supplies_label_evidence(self):
        run = self.root / "run"
        scores = self.root / "scores"
        original_run, original_scores = run.read_bytes(), scores.read_bytes()
        for name, raw in [
            ("run", b'{"id":"x","value":2,"value":1,"dates":["a","b"]}'),
            ("run", br'{"id":"x","value":1,"nested":{"key":0,"\u006bey":1}}'),
            ("scores", original_scores.replace(b'"failed": []', b'"failed":["wrong"],"failed":[]')),
        ]:
            with self.subTest(name=name, raw=raw):
                run.write_bytes(original_run)
                scores.write_bytes(original_scores)
                (self.root / name).write_bytes(raw)
                with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
                    self.extract()
        scores.write_bytes(original_scores)
        for value in ("Infinity", "-Infinity", "NaN"):
            run.write_text('{"id":"x","value":' + value + ',"dates":["a","b"]}')
            with self.assertRaisesRegex(ValueError, "non-finite JSON number"):
                self.extract()
        # Separate objects may have the same field name.
        run.write_text('{"id":"x","value":1,"nested":{"value":2},"dates":["a","b"]}')
        self.assertEqual(self.extract()["state"], "stale")

    def test_policy_and_stale_scoring(self):
        self.put("script", "scorer-v2")
        self.assertEqual(self.extract()["state"], "stale")
        self.put("script", "scorer-v1")
        del self.recipe["fields"]["period"]
        self.put("recipe", self.recipe)
        self.assertFalse(self.extract()["current"])
        self.assertEqual(self.extract()["missing_fields"], ["period"])
        self.put("policy", {})
        with self.assertRaisesRegex(ValueError, "policy digest mismatch"):
            self.extract()

    def test_literal_span_keeps_source_coordinates(self):
        path = {"path": ["text"], "span": [4, 6]}
        self.assertEqual(select({"text": "约1.2万元。"}, path), "万元")
        for data in ({}, {"text": "约1.2万"}, {"text": 123456}):
            self.assertIsNone(select(data, path))
        for span in ([1, 1], [-1, 3], [True, 4], [4, 3], [0], "04"):
            with self.assertRaisesRegex(ValueError, "invalid text span"):
                select({"text": "abcdef"}, dict(path, span=span))
        self.recipe["fields"]["period"]["document"] = {"path": ["period"], "span": [0, 3]}
        self.policy["recipe"] = self.put("recipe", self.recipe)
        self.pin = self.put("policy", self.policy)
        result = self.extract()
        self.assertEqual(result["fields"]["period"]["state"], "match")
        self.assertEqual(result["fields"]["period"]["paths"]["document"]["span"], [0, 3])
        self.put("doc", dict(id="x", value="1.00", period="a~b changed"))
        self.assertEqual(self.extract()["state"], "stale")

    def test_same_evidence_and_history(self):
        first, second, missing = [self.extract(v) for v in ("first", "second", "third")]
        self.assertEqual([first["state"], second["state"], missing["state"]],
                         ["stale", "candidate", "stale"])
        self.assertFalse(first["current"])
        self.assertEqual(first["history"][0]["failed"], ["binding"])
        self.assertEqual(first["history"], missing["history"])
        self.assertEqual(second["truth"], "unverified")
        self.assertFalse(missing["current"])

    def test_switch_and_restore(self):
        for active in ("first", "third", None, "second"):
            if active:
                self.policy["active_revision"] = active
            else:
                del self.policy["active_revision"]
            self.pin = self.put("policy", self.policy)
            result = self.extract()
            self.assertEqual(result["active_revision"], active)
            self.assertEqual(result["current"], active == "second")
            self.assertEqual(result["state"], "candidate" if active == "second" else "stale")
            if active == "first":
                self.assertEqual(self.extract("first")["state"], "rejected")
            if active == "third":
                self.assertFalse(self.extract("third")["current"])
            if not active:
                self.assertIn("active_revision_missing", result["stale_reasons"])

    def test_source_change_and_missing_fact(self):
        for amount, expected in [("2", "conflict"), (None, "incomplete"), ("1.0", "stale")]:
            self.put("run", dict(id="x", value=amount, dates=["a", "b"]))
            result = self.extract()
            self.assertEqual(result["state"], expected)
            self.assertFalse(result["current"])
            self.assertIn("trace", result["changed"])

    def test_exact_does_not_coerce_numeric_json_to_text(self):
        self.recipe["fields"]["amount"]["kind"] = "exact"
        self.put("recipe", self.recipe)
        self.put("doc", dict(id="x", value="1.0", period="a~b"))
        self.put("run", dict(id="x", value=1.0, dates=["a", "b"]))
        result = self.extract()
        self.assertEqual(result["state"], "conflict")
        self.assertEqual(result["fields"]["amount"]["state"], "conflict")
        self.assertEqual(json.loads(json.dumps(result))["fields"]["amount"]["numeric_tokens"], ["trace"])

    def test_decimal_preserves_fractional_digits(self):
        self.put("doc", dict(id="x", value="1.000000000000000001", period="a~b"))
        for digit, state in (("1", "match"), ("2", "conflict")):
            (self.root / "run").write_text(
                '{"id":"x","value":1.00000000000000000' + digit + ',"dates":["a","b"]}')
            self.assertEqual(self.extract()["fields"]["amount"]["state"], state)

    def test_numeric_identifier_does_not_match_text(self):
        self.recipe["case"] = "1.0"
        self.put("recipe", self.recipe)
        self.put("doc", dict(id=1.0, value=1, period="a~b"))
        with self.assertRaisesRegex(ValueError, "^case mismatch"):
            self.extract()
        self.put("doc", dict(id="1.0", value=1, period="a~b"))
        self.put("run", dict(id="1.0", value=1, dates=["a", "b"]))
        self.put("scores", dict(case=1.0, inputs={}, history=[]))
        with self.assertRaisesRegex(ValueError, "score case mismatch"):
            self.extract()
        self.put("scores", dict(case="1.0", inputs={}, history=[dict(revision=1.0, failed=[])]))
        with self.assertRaisesRegex(ValueError, "invalid scoring history"):
            self.extract()

    def test_reference_checks_both_sources_without_promoting_truth(self):
        ref = dict(file="ref", case=["id"], fields={"amount": ["computed"]},
                   sha256=self.put("ref", dict(id="x", computed="1.000")))
        self.pin = self.put("policy", self.policy | {"reference": ref})
        result = self.extract()
        self.assertEqual(result["reference"]["fields"]["amount"]["trace"], "match")
        self.assertEqual(result["state"], "candidate")
        self.assertEqual(result["truth"], "unverified")
        self.put("ref", dict(id="x", computed="2.00"))
        conflict = self.extract()
        self.assertEqual(conflict["state"], "conflict")
        self.assertIn("reference", conflict["changed"])
        self.assertEqual(conflict["history"], result["history"])
        self.put("ref", dict(id="x"))
        self.assertEqual(self.extract()["missing_fields"], ["amount"])
        self.put("ref", dict(id="other", computed="1"))
        with self.assertRaisesRegex(ValueError, "case mismatch"):
            self.extract()

    def test_case_and_scope(self):
        self.put("run", dict(id="other"))
        with self.assertRaisesRegex(ValueError, "case mismatch"):
            self.extract()
        self.recipe["trace"]["file"] = str(Path(__file__).resolve())
        self.put("recipe", self.recipe)
        with self.assertRaisesRegex(ValueError, "outside project"):
            self.extract()

    def test_explicit_empty_scope_requires_present_fields(self):
        doc = dict(path=["org"], predicate="is_null")
        trace = dict(path=["scope", "ids"], predicate="empty_list")
        for data in ({}, {"org": ""}, {"org": []}):
            self.assertIsNone(select(data, doc))
        for data in ({}, {"scope": {}}, {"scope": {"ids": None}}, {"scope": {"ids": ""}}):
            self.assertIsNone(select(data, trace))
        self.assertIs(select({"org": None}, doc), True)
        self.assertIs(select({"org": "one"}, doc), False)
        self.assertIs(select({"scope": {"ids": []}}, trace), True)
        self.assertIs(select({"scope": {"ids": ["one"]}}, trace), False)
        with self.assertRaisesRegex(ValueError, "predicate"):
            select({}, dict(doc, predicate="unknown"))

    def test_frozen_scope_cannot_drift_on_both_sides(self):
        self.recipe["fields"]["scope"] = dict(document=dict(path=["org"], predicate="is_null"),
                                               trace=dict(path=["ids"], predicate="empty_list"))
        self.policy.update(recipe=self.put("recipe", self.recipe), required_true=["scope"])
        self.policy["required"].append("scope")
        self.pin = self.put("policy", self.policy)
        for org, ids, state in [(None, [], "match"), ("A", ["B"], "conflict"),
                                (None, ["B"], "conflict"), (None, None, "missing")]:
            self.put("doc", dict(id="x", value=1, period="a~b", org=org))
            self.put("run", dict(id="x", value=1, dates=["a", "b"], ids=ids))
            self.assertEqual(self.extract()["fields"]["scope"]["state"], state)
