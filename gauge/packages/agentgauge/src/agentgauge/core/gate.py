"""Offline regression gates over complete runs with matching evaluation contracts."""

from __future__ import annotations

import math
from typing import Any

from pydantic import BaseModel, Field, StrictBool, ValidationError

from agentgauge.core.experiment import ExperimentManifest, Weight, compare_contracts


class _L2Result(BaseModel):
    name: str = Field(min_length=1)
    passed: StrictBool
    weight: Weight


class _Attempt(BaseModel):
    attempt: int = Field(ge=1)
    session_id: str = Field(min_length=1)
    passed: StrictBool
    l1_defects: list[str]
    l2_score: float = Field(ge=0, le=100, allow_inf_nan=False)
    l2_results: list[_L2Result]
    trace_ref: str = ""
    error: str = ""


class _CaseResult(BaseModel):
    case: str = Field(min_length=1)
    passed: StrictBool
    deterministic: StrictBool
    mean_score: float = Field(ge=0, le=100, allow_inf_nan=False)
    attempts: list[_Attempt] = Field(min_length=1)


def _complete_results(run: dict[str, Any]) -> dict[str, _CaseResult]:
    manifest = ExperimentManifest.model_validate(run["manifest"])
    results = {}
    sessions = set()
    for raw in run["cases"]:
        case = _CaseResult.model_validate(raw)
        policy = manifest.execution[case.case]
        if case.deterministic != policy.deterministic:
            raise ValueError(f"{case.case}: case category differs from the frozen policy")
        if sorted(a.attempt for a in case.attempts) != list(range(1, policy.runs + 1)):
            raise ValueError(f"{case.case}: incomplete or duplicate attempts")
        for attempt in case.attempts:
            if attempt.error or not attempt.trace_ref:
                raise ValueError(f"{case.case}: execution error or missing trace reference")
            if attempt.session_id in sessions:
                raise ValueError(f"{case.case}: attempts must have independent session IDs")
            sessions.add(attempt.session_id)
            checks = {check.name: check for check in attempt.l2_results}
            if len(checks) != len(attempt.l2_results) or checks.keys() != policy.l2_checks.keys():
                raise ValueError(f"{case.case}: missing, duplicate or unexpected L2 results")
            if any(check.weight != policy.l2_checks[name] for name, check in checks.items()):
                raise ValueError(f"{case.case}: L2 weights differ from the frozen policy")
            total_weight = sum(check.weight for check in attempt.l2_results) or 1.0
            score = round(100 * sum(check.weight for check in attempt.l2_results if check.passed)
                          / total_weight, 1)
            passed = not attempt.l1_defects and all(check.passed for check in attempt.l2_results)
            if attempt.passed != passed or not math.isclose(attempt.l2_score, score, abs_tol=1e-9):
                raise ValueError(f"{case.case}: attempt aggregate differs from its check results")
        passed = sum(a.passed for a in case.attempts) >= policy.required_passes
        score = round(sum(a.l2_score for a in case.attempts) / policy.runs, 1)
        if case.passed != passed or not math.isclose(case.mean_score, score, abs_tol=1e-9):
            raise ValueError(f"{case.case}: aggregate differs from attempt results")
        results[case.case] = case
    return results


def evaluate_gate(
    baseline: dict[str, Any], candidate: dict[str, Any], *, score_tolerance: float = 0,
) -> dict[str, Any]:
    """Tolerance is in total L2 score points, not percentage or monetary cost."""
    if not math.isfinite(score_tolerance) or score_tolerance < 0:
        raise ValueError("score_tolerance must be finite and nonnegative")
    if not isinstance(baseline, dict) or not isinstance(candidate, dict):
        raise ValueError("run data must be JSON objects")
    comparison = compare_contracts(baseline, candidate)
    result = {
        "baseline": baseline.get("run_id"), "candidate": candidate.get("run_id"),
        "status": "inconclusive", "comparison": comparison,
        "score_tolerance": score_tolerance, "reasons": list(comparison["reasons"]),
        "metrics": {},
        "limitations": [
            "Environment, data/Oracle and model/prompt versions are not verified by this gate.",
            "Distinct session IDs alone do not prove independent real agent executions.",
            "Trace/Chain artifact existence and contents are not verified by this gate.",
        ],
    }
    if not comparison["comparable"]:
        return result
    try:
        a, b = _complete_results(baseline), _complete_results(candidate)
    except (KeyError, ValueError, TypeError, ValidationError) as exc:
        # Report only validation messages; Pydantic's full error can contain raw inputs.
        reason = "invalid run result" if isinstance(exc, ValidationError) else str(exc)
        result["reasons"].append(reason)
        return result
    before = round(sum(case.mean_score for case in a.values()), 1)
    after = round(sum(case.mean_score for case in b.values()), 1)
    delta = round(after - before, 1)
    l1 = sum(bool(attempt.l1_defects) for case in b.values() for attempt in case.attempts)
    new_red = sorted(key for key in a
                     if b[key].deterministic and a[key].passed and not b[key].passed)
    result["metrics"] = {
        "baseline_l2_total": before, "candidate_l2_total": after,
        "l2_delta": delta, "l1_violations": l1,
        "new_red_deterministic": new_red,
    }
    if l1:
        result["reasons"].append("candidate has L1 violations")
    if delta < -score_tolerance:
        result["reasons"].append("L2 total score regressed beyond tolerance")
    if new_red:
        result["reasons"].append("previously passing deterministic cases regressed")
    result["status"] = "failed" if result["reasons"] else "passed"
    return result
