"""Contract changes, missing evidence and execution errors must not look like improvements."""

from __future__ import annotations

import asyncio
import copy
import json

import pytest
from agentgauge.cli.main import app
from agentgauge.core.case import Case
from agentgauge.core.experiment import build_manifest
from agentgauge.core.gate import evaluate_gate
from agentgauge.core.report import compare_runs, load_run
from agentgauge.core.runner import run_suite
from agentgauge.core.trace import Terminal, Trace
from typer.testing import CliRunner


class ExampleTarget:
    name = "example"

    def __init__(self, *, wrong=(), missing_terminal=(), error=False, version="v1"):
        self.wrong = wrong
        self.missing_terminal = missing_terminal
        self.error = error
        self.revision = version
        self.calls = 0

    def version(self):
        return self.revision

    async def run(self, case, ctx, answerer):
        self.calls += 1
        if self.error:
            raise RuntimeError("dependency unavailable")
        return Trace(
            session_id=ctx.session_id, target=self.name, case=case.case, attempt=ctx.attempt,
            terminal=Terminal(status="" if ctx.attempt in self.missing_terminal else "done"),
            answer="wrong" if ctx.attempt in self.wrong else "correct",
        )


def sample(case_id="sample-A", **overrides):
    data = {
        "case": case_id, "target": "example", "script": {"prompt": "check the outcome"},
        "provenance": {"notes": "synthetic contract test"},
        "expect": {"L1": {"terminal_required": True},
                   "L2": {"expect_terminal": "done", "must_mention": ["correct"]}},
    }
    data.update(overrides)
    return Case.model_validate(data)


def run(tmp_path, *, target=None, cases=None, **kwargs):
    result = asyncio.run(run_suite(target or ExampleTarget(), cases or [sample()],
                                   runs_dir=tmp_path, **kwargs))
    return load_run(tmp_path, result.run_id)


@pytest.fixture(autouse=True)
def unscoped(monkeypatch):
    monkeypatch.delenv("AG_SCOPE", raising=False)


def test_contract_snapshot_is_stable_and_does_not_persist_target_secrets(tmp_path):
    a = run(tmp_path, target_config={"api_token": "test-secret-not-for-artifacts"})
    b = run(tmp_path, target=ExampleTarget(version="v2"))
    assert a["manifest"] == b["manifest"]
    assert a["target_version"] != b["target_version"]
    assert "test-secret-not-for-artifacts" not in json.dumps(a)
    assert evaluate_gate(a, b)["status"] == "passed"


def test_case_order_does_not_change_the_dataset_fingerprint():
    a = build_manifest([sample("a"), sample("b")], concurrency=2)
    b = build_manifest([sample("b"), sample("a")], concurrency=2)
    assert a.dataset_sha256 == b.dataset_sha256


def test_loosening_gold_is_not_an_agent_improvement(tmp_path):
    a = run(tmp_path, target=ExampleTarget(wrong=(1,)))
    changed = sample(expect={"L1": {"terminal_required": True},
                             "L2": {"expect_terminal": "done"}})
    b = run(tmp_path, target=ExampleTarget(wrong=(1,)), cases=[changed])
    diff = compare_runs(a, b)
    assert diff["new_green"] == ["sample-A"]
    assert not diff["comparison"]["comparable"]
    gate = evaluate_gate(a, b)
    assert gate["status"] == "inconclusive"
    assert "dataset_sha256 differs" in gate["reasons"]


def test_removed_cases_cannot_improve_the_gate(tmp_path):
    a = run(tmp_path, cases=[sample("one"), sample("two")])
    b = run(tmp_path, cases=[sample("one")])
    assert evaluate_gate(a, b)["status"] == "inconclusive"


@pytest.mark.parametrize("field,value", [
    ("scope", "another-project/world"),
    ("concurrency", 8),
    ("evaluator_sha256", "f" * 64),
])
def test_changed_evaluation_conditions_are_not_comparable(tmp_path, field, value):
    a = run(tmp_path)
    b = copy.deepcopy(a)
    b["manifest"][field] = value
    result = evaluate_gate(a, b)
    assert result["status"] == "inconclusive"
    assert f"{field} differs" in result["reasons"]


def test_actual_override_policy_is_frozen_and_must_match(tmp_path):
    a = run(tmp_path, runs_override=3)
    b = run(tmp_path, runs_override=3, pass_if_override=">=3")
    assert a["manifest"]["execution"]["sample-A"] == {
        "runs": 3, "required_passes": 2, "deterministic": True,
        "l2_checks": {"expect_terminal": 1.0, "must_mention": 1.0},
    }
    assert b["manifest"]["execution"]["sample-A"]["required_passes"] == 3
    assert evaluate_gate(a, b)["status"] == "inconclusive"


def test_source_change_invalidates_comparability(tmp_path, monkeypatch):
    from agentgauge.core.tiers.invariants import L1_CHECKS

    a = run(tmp_path)

    def revised_check(trace, param):
        return None if trace.terminal.status else "missing terminal"

    monkeypatch.setitem(L1_CHECKS, "terminal_required", revised_check)
    b = run(tmp_path)
    assert evaluate_gate(a, b)["status"] == "inconclusive"
    assert a["manifest"]["evaluator_sha256"] != b["manifest"]["evaluator_sha256"]


@pytest.mark.parametrize("mutation", ["legacy", "empty", "duplicate", "missing", "unknown-scorer"])
def test_missing_or_ambiguous_evidence_never_passes(tmp_path, mutation):
    a = run(tmp_path)
    b = copy.deepcopy(a)
    if mutation == "legacy":
        del b["manifest"]
    elif mutation == "empty":
        b["cases"] = []
    elif mutation == "duplicate":
        b["cases"].append(copy.deepcopy(b["cases"][0]))
    elif mutation == "missing":
        b["cases"] = None
    else:
        b["manifest"]["evaluator_sha256"] = None
    assert evaluate_gate(a, b)["status"] == "inconclusive"


def test_same_case_ids_from_another_target_are_not_comparable(tmp_path):
    a = run(tmp_path)
    b = copy.deepcopy(a)
    b["target"] = "another-target"
    assert evaluate_gate(a, b)["status"] == "inconclusive"


def test_deterministic_regression_cannot_be_offset_by_score_tolerance(tmp_path):
    a = run(tmp_path)
    b = run(tmp_path, target=ExampleTarget(wrong=(1,)))
    result = evaluate_gate(a, b, score_tolerance=100)
    assert result["status"] == "failed"
    assert result["metrics"]["new_red_deterministic"] == ["sample-A"]


def test_probabilistic_score_tolerance_uses_total_points(tmp_path):
    cases = [sample(run={"runs": 3, "pass_if": ">=2"})]
    a = run(tmp_path, cases=cases)
    b = run(tmp_path, cases=cases, target=ExampleTarget(wrong=(3,)))
    assert b["cases"][0]["passed"]
    assert evaluate_gate(a, b)["status"] == "failed"
    assert evaluate_gate(a, b, score_tolerance=16.7)["status"] == "passed"


def test_any_l1_violation_blocks_even_when_case_majority_passes(tmp_path):
    cases = [sample(run={"runs": 3, "pass_if": ">=2"})]
    a = run(tmp_path, cases=cases)
    b = run(tmp_path, cases=cases, target=ExampleTarget(missing_terminal=(3,)))
    assert b["cases"][0]["passed"]
    result = evaluate_gate(a, b, score_tolerance=100)
    assert result["status"] == "failed" and result["metrics"]["l1_violations"] == 1


def test_execution_error_is_inconclusive_not_a_quality_regression(tmp_path):
    a = run(tmp_path)
    b = run(tmp_path, target=ExampleTarget(error=True))
    assert evaluate_gate(a, b)["status"] == "inconclusive"


@pytest.mark.parametrize("mutation", ["missing-attempt", "duplicate-attempt", "reused-session",
                                      "nan-score", "wrong-aggregate", "missing-trace",
                                      "changed-category"])
def test_incomplete_or_inconsistent_attempts_are_inconclusive(tmp_path, mutation):
    a = run(tmp_path, runs_override=3)
    b = copy.deepcopy(a)
    case = b["cases"][0]
    if mutation == "missing-attempt":
        case["attempts"].pop()
    elif mutation == "duplicate-attempt":
        case["attempts"][1]["attempt"] = 1
    elif mutation == "reused-session":
        case["attempts"][1]["session_id"] = case["attempts"][0]["session_id"]
    elif mutation == "nan-score":
        case["mean_score"] = float("nan")
    elif mutation == "wrong-aggregate":
        case["passed"] = False
    elif mutation == "changed-category":
        case["deterministic"] = False
    else:
        case["attempts"][0]["trace_ref"] = ""
    assert evaluate_gate(a, b)["status"] == "inconclusive"


def test_budget_alarms_remain_advisory(tmp_path):
    a = run(tmp_path)
    b = copy.deepcopy(a)
    b["cases"][0]["attempts"][0]["budget_alarms"] = ["wall time exceeded"]
    assert evaluate_gate(a, b)["status"] == "passed"


@pytest.mark.parametrize("mutation", ["missing", "duplicate", "unexpected", "weight",
                                      "score", "passed", "nan-weight", "negative-weight"])
def test_inconsistent_assertion_records_are_inconclusive(tmp_path, mutation):
    a = run(tmp_path)
    b = copy.deepcopy(a)
    attempt = b["cases"][0]["attempts"][0]
    checks = attempt["l2_results"]
    if mutation == "missing":
        checks.pop()
    elif mutation == "duplicate":
        checks.append(copy.deepcopy(checks[0]))
    elif mutation == "unexpected":
        checks[0]["name"] = "undeclared-check"
    elif mutation == "weight":
        checks[0]["weight"] = 5
    elif mutation == "score":
        attempt["l2_score"] = 50
        b["cases"][0]["mean_score"] = 50
    elif mutation == "passed":
        checks[0]["passed"] = False
    elif mutation == "nan-weight":
        checks[0]["weight"] = float("nan")
    else:
        checks[0]["weight"] = -1
    assert evaluate_gate(a, b)["status"] == "inconclusive"


def test_weighted_and_l1_only_evaluations_keep_existing_scoring_semantics(tmp_path):
    weighted = sample(expect={"L2": {"expect_terminal": "done", "must_mention": ["correct"],
                                      "weights": {"must_mention": 3}}})
    a = run(tmp_path, cases=[weighted])
    b = run(tmp_path, cases=[weighted], target=ExampleTarget(wrong=(1,)))
    assert b["cases"][0]["mean_score"] == 25
    assert evaluate_gate(a, b)["status"] == "failed"
    only_l1 = sample(expect={"L1": {"terminal_required": True}})
    a = run(tmp_path, cases=[only_l1])
    b = run(tmp_path, cases=[only_l1])
    assert evaluate_gate(a, b)["status"] == "passed"


def test_preliminary_manifest_without_assertion_inventory_is_not_upgraded(tmp_path):
    a = run(tmp_path)
    b = copy.deepcopy(a)
    b["manifest"]["schema_version"] = 1
    del b["manifest"]["execution"]["sample-A"]["l2_checks"]
    assert evaluate_gate(a, b)["status"] == "inconclusive"


@pytest.mark.parametrize("tolerance", [-1, float("inf"), float("nan")])
def test_invalid_tolerance_is_rejected(tmp_path, tolerance):
    a = run(tmp_path)
    with pytest.raises(ValueError, match="score_tolerance"):
        evaluate_gate(a, a, score_tolerance=tolerance)


@pytest.mark.parametrize("kwargs", [
    {"runs_override": 0}, {"runs_override": -1},
    {"runs_override": 2, "pass_if_override": ">=3"},
    {"pass_if_override": "invalid"},
])
def test_impossible_policies_fail_before_running_target(tmp_path, kwargs):
    target = ExampleTarget()
    with pytest.raises(ValueError):
        run(tmp_path, target=target, **kwargs)
    assert target.calls == 0


@pytest.mark.parametrize("weight", [-1, float("nan"), float("inf")])
def test_invalid_weights_are_rejected_before_execution(tmp_path, weight):
    target = ExampleTarget()
    case = sample(expect={"L2": {"expect_terminal": "done",
                                 "weights": {"expect_terminal": weight}}})
    with pytest.raises(ValueError):
        run(tmp_path, target=target, cases=[case])
    assert target.calls == 0


def test_duplicate_and_empty_suites_are_rejected_before_execution(tmp_path):
    target = ExampleTarget()
    for cases in ([], [sample(), sample()]):
        with pytest.raises(ValueError):
            asyncio.run(run_suite(target, cases, runs_dir=tmp_path))
    assert target.calls == 0


@pytest.mark.parametrize("status,exit_code", [("passed", 0), ("failed", 1), ("inconclusive", 2)])
def test_cli_gate_emits_machine_readable_report_and_exit_code(tmp_path, monkeypatch,
                                                            status, exit_code):
    monkeypatch.setenv("AG_RUNS_DIR", str(tmp_path))
    a = run(tmp_path)
    b = run(tmp_path, target=ExampleTarget(wrong=(1,)) if status == "failed" else None)
    if status == "inconclusive":
        del b["manifest"]
        (tmp_path / b["run_id"] / "run.json").write_text(json.dumps(b), encoding="utf-8")
    output = tmp_path / "gate.json"
    result = CliRunner().invoke(app, ["gate", a["run_id"], b["run_id"], "-o", str(output)])
    assert result.exit_code == exit_code, result.output
    assert json.loads(output.read_text(encoding="utf-8"))["status"] == status


def test_cli_gate_missing_run_is_nonzero_without_traceback(tmp_path, monkeypatch):
    monkeypatch.setenv("AG_RUNS_DIR", str(tmp_path))
    result = CliRunner().invoke(app, ["gate", "missing-a", "missing-b"])
    assert result.exit_code == 2
    assert "Cannot evaluate gate" in result.output


@pytest.mark.parametrize("options", [["--runs", "0"], ["--concurrency", "0"],
                                     ["--pass-if", ">=2"], ["--pass-if", "invalid"]])
def test_cli_run_rejects_invalid_policy_without_executing_target(tmp_path, monkeypatch, options):
    import agentgauge.cli.main as cli

    target = ExampleTarget()
    monkeypatch.setenv("AG_RUNS_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "get_target", lambda name: target)
    monkeypatch.setattr(cli, "load_suite", lambda *args, **kwargs: [sample()])
    result = CliRunner().invoke(app, ["run", "--target", "example", *options])
    assert result.exit_code == 2
    assert target.calls == 0
