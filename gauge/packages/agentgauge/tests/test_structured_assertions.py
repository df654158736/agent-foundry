import pytest
from agentgauge.core.collection import json_ref
from agentgauge.core.tiers.assertions import ASSERTIONS, AssertionOutcome, run_l2_details
from agentgauge.core.tiers.invariants import L1_CHECKS, run_l1_details
from agentgauge.core.trace import Trace


def test_frozen_prerequisite_blocker_is_not_a_zero_score_failure(monkeypatch):
    calls = []

    def scorer(trace, spec):
        calls.append(trace.session_id)
        return AssertionOutcome("blocked", "ORACLE_NOT_READY", evidence_source="spec")

    monkeypatch.setitem(ASSERTIONS, "domain", scorer)
    ref = json_ref("cases/sample-1.json", {"blocked": True})
    trace = Trace(target="fixture", case="sample", session_id="session")
    result = run_l2_details(trace, {"domain": {}}, spec_evidence_ref=ref)
    assert calls == ["session"]
    assert not result.passed and not result.results[0].passed
    assert result.records[0].status == "blocked" and result.records[0].score is None
    assert result.records[0].evidence_refs == (ref,)
    assert run_l2_details(trace, {"domain": {}}).records[0].status == "unobserved"


@pytest.mark.parametrize("status", ["unobserved", "error", "passed", "failed"])
def test_explicit_states_preserve_one_scoring_call(monkeypatch, status):
    monkeypatch.setitem(ASSERTIONS, "domain", lambda *_: AssertionOutcome(status, "DOMAIN_RESULT"))
    result = run_l2_details(Trace(target="fixture", case="sample", session_id="session"),
                            {"domain": {}})
    assert result.records[0].status == status
    assert (result.records[0].score is None) == (status in {"unobserved", "error"})


def test_scoring_details_survive_without_repeating_scorers_or_exposing_exceptions(monkeypatch):
    calls = []

    def scorer(trace, spec):
        calls.append(trace.session_id)
        return False, "expected a bounded query; observed a missing filter"

    monkeypatch.setitem(ASSERTIONS, "domain", scorer)
    trace = Trace(target="fixture", case="sample", session_id="session")
    result = run_l2_details(trace, {"domain": {}})
    assert calls == ["session"]
    assert result.records[0].detail == result.results[0].detail
    assert "missing filter" in result.records[0].detail
    monkeypatch.setitem(L1_CHECKS, "invariant", lambda *_: "scope differs")
    assert run_l1_details(trace, {"invariant": True}).records[0].detail == "scope differs"

    def broken(*_):
        raise RuntimeError("fixture-private-provider-message")

    monkeypatch.setitem(ASSERTIONS, "domain", broken)
    monkeypatch.setitem(L1_CHECKS, "invariant", broken)
    for record in (
        run_l2_details(trace, {"domain": {}}).records[0],
        run_l1_details(trace, {"invariant": True}).records[0],
    ):
        assert record.status == "error" and record.detail == "SCORER_EXCEPTION"
        assert "private" not in record.model_dump_json()


def test_details_are_bounded_and_old_check_records_remain_readable(monkeypatch):
    from agentgauge.core.assessment import CheckRecord

    legacy = CheckRecord.model_validate({"tier": "L2", "name": "domain", "status": "failed"})
    assert legacy.detail == ""
    monkeypatch.setitem(ASSERTIONS, "domain", lambda *_: (False, "x" * 5000))
    result = run_l2_details(
        Trace(target="fixture", case="sample", session_id="session"), {"domain": {}}
    )
    assert len(result.records[0].detail) == 4000
