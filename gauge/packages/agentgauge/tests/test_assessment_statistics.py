"""Counts are independent of answer equality, session labels and legacy score placeholders."""

import pytest
from agentgauge.core.assessment import AttemptAssessment
from agentgauge.core.evidence import ExecutionOrigin
from agentgauge.core.statistics import assessment_statistics


def record(attempt=1, *, status="passed", execution="complete", origin=None):
    return AttemptAssessment(
        case="sample", attempt=attempt, session_id=f"session-{attempt}",
        execution_origin=origin or ExecutionOrigin(), business_acceptance=status,
        harness_correctness="passed", execution_status=execution,
    )


def origin(value):
    return ExecutionOrigin(system="fixture", execution_id=value,
                           receipt_ref={"path": f"origins/{value}.json", "sha256": "a" * 64})


def test_planned_and_valid_denominators_and_missing_slots():
    result = assessment_statistics({"sample": 4}, [record(), record(2, status="blocked"),
                                                  record(3, status="failed")])
    counts = result["cases"]["sample"]
    assert counts["planned_pass_rate"] == .25 and counts["valid_pass_rate"] == .5
    assert counts["partial"] == counts["business_unassessed"] == 1
    assert sum(counts[k] for k in ("complete", "blocked", "error", "partial")) == 4
    assert counts["stability"] == "unmeasured"


def test_unknown_or_replayed_origin_never_counts_as_a_new_execution():
    for mode in (None, "synthetic", "replay", "live"):
        counts = assessment_statistics({"sample": 2}, [record(), record(2)], mode=mode,
                                       origin_verifier=lambda _: True)["cases"]["sample"]
        assert counts["independent_executions"] == 0
        assert counts["independence_status"] == "unknown"


def test_relabelled_session_does_not_duplicate_origin_but_equal_answers_can_be_independent():
    values = [record(origin=origin("one")), record(2, origin=origin("one"))]
    counts = assessment_statistics({"sample": 2}, values, mode="live",
                                   origin_verifier=lambda _: True)["cases"]["sample"]
    assert counts["independent_executions"] == 1 and counts["stability"] == "unmeasured"
    values[1] = record(2, origin=origin("two"))
    counts = assessment_statistics({"sample": 2}, values, mode="live",
                                   origin_verifier=lambda _: True)["cases"]["sample"]
    assert counts["independent_executions"] == 2 and counts["stability"] == "stable_pass"
    assert assessment_statistics({"sample": 1}, values[:1], mode="live",
                                 origin_verifier=lambda _: True)["cases"]["sample"]["stability"] \
        == "unmeasured"


def test_duplicate_or_out_of_plan_slots_are_rejected():
    with pytest.raises(ValueError):
        assessment_statistics({"sample": 2}, [record(), record()])
    with pytest.raises(ValueError):
        assessment_statistics({"sample": 1}, [record(2)])
