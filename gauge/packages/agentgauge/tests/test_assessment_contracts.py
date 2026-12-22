from datetime import UTC, datetime, timedelta

import pytest
from agentgauge.core.assessment import (
    AcceptanceAxes,
    AssessmentPlan,
    AttemptAssessment,
    CaseAssessmentPlan,
    CheckRecord,
    RequiredChecks,
    StageExpectation,
    StageRecord,
    assess_axis,
    validate_assessment,
)
from agentgauge.core.case import Case
from agentgauge.core.context import (
    SNAPSHOT_KEYS,
    ContextProvider,
    EvaluationContext,
    ObservedRef,
    RuntimeSnapshot,
    compare_contexts,
    verify_context,
)
from agentgauge.core.evidence import ArtifactRef, AttemptReceipt, ExecutionOrigin, SourceRef
from agentgauge.core.experiment import fingerprint
from pydantic import ValidationError

REF = ArtifactRef(path="traces/a-1.json", sha256="a" * 64)
SOURCE = SourceRef(kind="contract", id="capability", revision="v1", evidence_ref=REF)


def plan() -> CaseAssessmentPlan:
    return CaseAssessmentPlan(
        case_sha256="b" * 64,
        required_checks=RequiredChecks(L1=("constraints",), L2=("answer",)),
        acceptance_axes=AcceptanceAxes(business=("L2:answer",), harness=("L1:constraints",)),
    )


@pytest.mark.parametrize("path", ["/a", "../a", "a/../b", "a//b", "a/./b", "a\\b",
                                  "https://x/a", "a/%2e%2e/b", "a/ b", "a/", "a\x00b"])
def test_evidence_reference_rejects_traversal_and_urls(path):
    with pytest.raises(ValidationError):
        ArtifactRef(path=path, sha256="a" * 64)


@pytest.mark.parametrize("version", [0, 2, "1", True, 1.0])
def test_unknown_or_coerced_schema_is_rejected(version):
    with pytest.raises(ValidationError):
        EvaluationContext(schema_version=version)


def test_axes_are_independent_and_missing_checks_cannot_pass():
    checks = (CheckRecord(tier="L1", name="constraints", status="passed"),)
    assert assess_axis(plan(), "harness", checks, ()).status == "passed"
    assert assess_axis(plan(), "business", checks, ()).status == "unassessed"
    blocked = CheckRecord(tier="L2", name="answer", status="blocked",
                          reason_code="DEPENDENCY_TIMEOUT", evidence_refs=(REF,))
    assert assess_axis(plan(), "business", (*checks, blocked), ()).status == "blocked"
    failed = checks[0].model_copy(update={"status": "failed"})
    assert assess_axis(plan(), "harness", (failed, blocked), ()).status == "failed"


def test_empty_axis_and_required_not_applicable():
    empty = plan().model_copy(update={"acceptance_axes": AcceptanceAxes()})
    assert assess_axis(empty, "business", (), ()).status == "unassessed"
    with pytest.raises(ValueError, match="not_applicable"):
        assess_axis(plan(), "business", (
            CheckRecord(tier="L2", name="answer", status="not_applicable"),
        ), ())


def test_aggregation_keeps_violations_above_unknown_above_blocked():
    p = plan()
    p.acceptance_axes = AcceptanceAxes(business=("L1:constraints", "L2:answer"))
    blocked = CheckRecord(tier="L2", name="answer", status="blocked",
                          reason_code="DEPENDENCY_TIMEOUT", evidence_refs=(REF,))
    result = assess_axis(p, "business", (blocked,), ())
    assert result.status == "unassessed"
    assert len(result.reasons) == 2
    failed = CheckRecord(tier="L1", name="constraints", status="failed")
    assert assess_axis(p, "business", (blocked, failed), ()).status == "failed"


def test_duplicate_unknown_and_malformed_check_records_rejected():
    check = CheckRecord(tier="L1", name="constraints", status="passed")
    with pytest.raises(ValueError, match="duplicate"):
        assess_axis(plan(), "harness", (check, check), ())
    with pytest.raises(ValueError, match="frozen plan"):
        assess_axis(plan(), "harness", (check.model_copy(update={"name": "other"}),), ())
    for args in ({"weight": float("nan")}, {"score": float("inf")},
                 {"status": "error"}, {"status": "blocked", "reason_code": "UNKNOWN"},
                 {"status": "unobserved", "score": 0}):
        with pytest.raises(ValidationError):
            CheckRecord.model_validate({"tier": "L2", "name": "answer", "status": "passed",
                                        **args})


def test_observed_stage_and_versioned_judge_requirements():
    with pytest.raises(ValidationError, match="evidence"):
        StageRecord(stage_id="query", decision_owner="agent", status="matched")
    with pytest.raises(ValidationError, match="constraints"):
        StageRecord(stage_id="query", decision_owner="agent", status="matched",
                    evidence_refs=(REF,), constraint_results={"scope": "failed"})
    with pytest.raises(ValidationError, match="judge"):
        CaseAssessmentPlan(case_sha256="b" * 64, required_checks=RequiredChecks(L3=("rubric",)),
                           acceptance_axes=AcceptanceAxes(),
                           judges=(SourceRef(kind="judge", id="judge"),))
    p = plan()
    p.stages = (StageExpectation(stage_id="query", contract_ref=SOURCE, decision_owner="agent",
                                allowed_paths=(("resolve", "query"), ("clarify", "query"))),)
    p.acceptance_axes = AcceptanceAxes(business=("stage:query",))
    assert assess_axis(p, "business", (), ()).status == "unassessed"


def test_frozen_plan_matches_exact_selection_hash_and_checks():
    case = Case.model_validate({"case": "sample", "target": "test", "name": "Sample",
                                "script": {"start": "query"},
                                "expect": {"L1": {"enabled": True, "disabled": False},
                                           "L2": {"expect_terminal": "ok"}}})
    p = CaseAssessmentPlan(case_sha256=fingerprint(case.model_dump(mode="json")),
                           required_checks=RequiredChecks(L1=("enabled",),
                                                          L2=("expect_terminal",)),
                           acceptance_axes=AcceptanceAxes())
    frozen = AssessmentPlan(scope="project/world", cases={"sample": p})
    assert frozen.freeze([case], scope="project/world") == frozen
    with pytest.raises(ValueError, match="scope"):
        frozen.freeze([case], scope="another/world")
    with pytest.raises(ValueError, match="exactly"):
        frozen.freeze([], scope="project/world")
    changed = case.model_copy(update={"name": "Different"})
    with pytest.raises(ValueError, match="fingerprint"):
        frozen.freeze([changed], scope="project/world")
    p.required_checks = RequiredChecks()
    with pytest.raises(ValueError, match="L1 differs"):
        frozen.freeze([case], scope="project/world")


def test_forged_axis_label_cannot_override_observations():
    assessment = AttemptAssessment(case="sample", attempt=1, session_id="session",
                                   execution_origin=ExecutionOrigin(),
                                   business_acceptance="passed", harness_correctness="passed",
                                   execution_status="complete")
    with pytest.raises(ValueError, match="conclusions"):
        validate_assessment(plan(), assessment)


def context() -> EvaluationContext:
    snapshot = RuntimeSnapshot(**{
        group: {key: ObservedRef(value=f"{group}-{key}-v1", evidence_ref=REF) for key in keys}
        for group, keys in SNAPSHOT_KEYS.items()
    })
    return EvaluationContext(mode="live", evidence_level="real_entry",
                             before=snapshot, after=snapshot.model_copy(deep=True),
                             provider=ContextProvider(name="owner", version="1"))


def test_self_reported_verification_is_not_trusted():
    assert verify_context(EvaluationContext(verification="verified")).status == "unknown"
    assert verify_context(context()).status == "unknown"
    assert verify_context(context(), lambda *_: True).status == "verified"
    assert verify_context(context(), lambda *_: False).status == "invalid"
    c = context()
    c.before.conditions["data_snapshot"] = ObservedRef()
    assert verify_context(c, lambda *_: True).status != "verified"
    c = context()
    c.mode = "replay"
    assert verify_context(c, lambda *_: True).status == "invalid"


@pytest.mark.parametrize("unavailable", ["return_none", "provider_exception"])
def test_partial_source_verification_preserves_unknown_and_still_blocks_comparison(unavailable):
    def verify(label, observation):
        if label.endswith(".conditions.data_snapshot"):
            if unavailable == "provider_exception":
                raise ConnectionError("private provider details")
            return None
        return True

    result = verify_context(context(), verify)
    assert result.status == "unknown"
    assert result.reasons == (
        "before.conditions.data_snapshot:SOURCE_VERIFIER_UNAVAILABLE",
        "after.conditions.data_snapshot:SOURCE_VERIFIER_UNAVAILABLE",
    )
    assert compare_contexts(context(), context(), verifier=verify).status == "unknown"


def test_proven_source_contradiction_takes_precedence_over_unavailable_sources():
    def verify(label, observation):
        return False if label == "before.conditions.principal" else None

    result = verify_context(context(), verify)
    assert result.status == "invalid"
    assert result.reasons[0] == "before.conditions.principal:SOURCE_VERIFICATION_FAILED"
    assert any("SOURCE_VERIFIER_UNAVAILABLE" in reason for reason in result.reasons)


def test_non_boolean_source_verdict_cannot_certify_an_observation():
    assert verify_context(context(), lambda *_: 1).status == "invalid"


def test_drift_and_intended_changes_compare_values_not_evidence_locations():
    a, b = context(), context()
    b.before.subject["code"].value = b.after.subject["code"].value = "code-v2"
    assert compare_contexts(a, b, verifier=lambda *_: True).status == "drifted"
    assert compare_contexts(a, b, intended_changes=frozenset({"code"}),
                            verifier=lambda *_: True).status == "verified"
    b.after.conditions["scope"].value = "other"
    assert verify_context(b, lambda *_: True).status == "drifted"
    b = context()
    b.before.conditions["scope"].evidence_ref = REF.model_copy(update={"sha256": "c" * 64})
    assert compare_contexts(a, b, verifier=lambda *_: True).status == "verified"
    with pytest.raises(ValueError, match="subject"):
        compare_contexts(a, b, intended_changes=frozenset({"scope"}))


def test_committed_receipt_has_evidence_and_utc_ordered_time():
    now = datetime.now(UTC)
    values = dict(run_id="run", scope="project/world", case="sample", attempt=1, try_id="try",
                  fence=1, session_id="session", execution_origin=ExecutionOrigin(),
                  state="COMMITTED", started_at=now, ended_at=now)
    with pytest.raises(ValidationError, match="evidence"):
        AttemptReceipt(**values)
    receipt = AttemptReceipt(**values, trace_ref=REF, assessment_ref=REF)
    assert receipt.model_validate_json(receipt.model_dump_json()) == receipt
    with pytest.raises(ValidationError, match="ordered"):
        AttemptReceipt(**{**values, "ended_at": now - timedelta(seconds=1)},
                       trace_ref=REF, assessment_ref=REF)


def test_provenance_difference_and_control_characters_cannot_be_ignored():
    baseline, candidate = context(), context()
    candidate.evidence_level = "fixture"
    assert compare_contexts(baseline, candidate, verifier=lambda *_: True).status == "drifted"
    for path in ("a\nb", "a\tb", "a\x7fb"):
        with pytest.raises(ValidationError):
            ArtifactRef(path=path, sha256="a" * 64)
