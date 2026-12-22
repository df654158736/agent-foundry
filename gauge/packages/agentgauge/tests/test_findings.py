"""Synthetic finding contracts and artifact graph adversarial checks."""

import asyncio
import json

import pytest
from agentgauge.core.collection import json_ref, verify_evidence_index
from agentgauge.core.evidence import EvidenceIndex
from agentgauge.core.findings import Finding, group_findings, render_findings
from agentgauge.core.runner import run_suite

from .fake_target import FakeTarget
from .test_core_end_to_end import _case
from .test_runner_evidence import plan_for, stage


def finding(**changes):
    evidence = json_ref("observations/fault.json", {"error": "observed"})
    return Finding.model_validate(
        {
            "finding_id": "issue",
            "scope": "project/world",
            "run_id": "run",
            "case": "case",
            "attempt": 1,
            "component": {"service": "semantic-search", "layer": "L2"},
            "category": "foundation_service",
            "confidence": "suspected",
            "contract_ref": {"kind": "fixture", "id": "search", "revision": "1"},
            "expected": "Return a structured lookup result.",
            "actual": "Lookup returned an error.",
            "difference_pattern": "lookup:failed",
            "first_divergence_pending": "Read upstream input.",
            "reproduction": {
                "session_id": "session",
                "steps": ["Repeat the captured lookup."],
                "evidence_level": "fixture",
            },
            "evidence_refs": [evidence],
            "impact": {"business_acceptance": "blocked"},
            "owner_role": "triage",
            "next_action": "Assign the search service owner.",
            "recovery_criteria": ["Re-run the contract with current evidence."],
            "context_ref": json_ref("context/env.json", {"verification": "unknown"}),
            **changes,
        }
    )


def test_error_observation_does_not_confirm_its_cause_or_mix_semantic_layer_and_tier():
    item = finding()
    assert item.component.layer == "L2" and item.evaluation_tier is None
    with pytest.raises(ValueError, match="direct cause evidence"):
        finding(confidence="confirmed")
    confirmed = finding(confidence="confirmed", root_cause_evidence_refs=item.evidence_refs)
    assert confirmed.confidence == "confirmed"
    with pytest.raises(ValueError, match="direct cause evidence"):
        finding(
            confidence="confirmed",
            category="unclassified",
            root_cause_evidence_refs=item.evidence_refs,
        )


def test_resolution_does_not_equal_verified_and_preflight_cannot_invent_a_session():
    item = finding(status="resolved")
    with pytest.raises(ValueError, match="new recovery evidence"):
        finding(status="verified")
    with pytest.raises(ValueError, match="new recovery evidence"):
        finding(status="verified", recovery_evidence_refs=item.evidence_refs)
    assert (
        finding(
            status="verified",
            recovery_evidence_refs=[
                json_ref("observations/recovery.json", {"result": "passed"}),
            ],
        ).status
        == "verified"
    )
    with pytest.raises(ValueError, match="preflight"):
        finding(run_id=None, case=None, attempt=None)
    assert (
        finding(
            run_id=None, case=None, attempt=None, reproduction={"steps": ["Run the preflight."]}
        ).run_id
        is None
    )


def test_dedup_preserves_all_impacts_and_contract_revision_boundaries():
    first = finding()
    second = finding(finding_id="second", case="other", attempt=2, run_id="candidate")
    revised = finding(
        finding_id="revised",
        contract_ref={
            "kind": "fixture",
            "id": "search",
            "revision": "2",
        },
    )
    assert len(group_findings((first, second))) == 1
    assert len(group_findings((first, revised))) == 2
    text = render_findings((first, second))
    assert "case: case" in text and "case: other" in text and "run: candidate" in text
    assert "Evaluation tier: not assigned" in text and "semantic-search / L2" in text
    with pytest.raises(ValueError, match="duplicate finding"):
        group_findings((first, first))


def test_spec_disputes_preserve_the_original_revision_and_owner_decision():
    with pytest.raises(ValueError, match="spec disputes"):
        finding(category="gold_or_spec", status="disputed")
    item = finding(
        category="gold_or_spec", status="disputed",
        dispute_options=["Keep the promised behavior and repair the implementation.",
                         "Have the business owner revise the capability contract."],
        dispute_decision_owner="business-owner",
    )
    assert item.contract_ref.revision == "1"
    assert "Dispute decision owner: business-owner" in render_findings((item,))


def test_attempt_reports_are_indexed_and_do_not_promote_unobserved_context(tmp_path):
    case = _case()
    result = asyncio.run(
        run_suite(
            FakeTarget(),
            [case],
            runs_dir=tmp_path,
            assessment_plan=plan_for(case, stages=[stage()]),
            runs_override=1,
            execution_mode="synthetic",
            evidence_level="fixture",
        )
    )
    root = tmp_path / result.run_id
    attempt = result.cases[0].attempts[0]
    assert attempt.finding_refs and attempt.report_ref.endswith(".md")
    report = (root / attempt.report_ref).read_text()
    assert "stage:route:unobserved" in report and "evidence level: fixture" in report
    assessment = json.loads((root / attempt.assessment_ref).read_bytes())
    findings = [
        Finding.model_validate_json((root / path).read_bytes()) for path in attempt.finding_refs
    ]
    assert set(assessment["finding_ids"]) == {item.finding_id for item in findings}
    assert all(item.confidence == "unknown" for item in findings)
    assert all(
        json.loads((root / item.context_ref.path).read_bytes())["evaluation_context"][
            "verification"
        ]
        == "unknown"
        for item in findings
    )
    index = EvidenceIndex.model_validate_json((root / "evidence-index.json").read_bytes())
    assert not verify_evidence_index(root, index, scope="", run_id=result.run_id)
    (root / attempt.report_ref).write_text("tampered")
    assert verify_evidence_index(root, index, scope="", run_id=result.run_id)


def test_failed_scoring_detail_reaches_assessment_and_finding_report(tmp_path):
    case = _case(expect={"L2": {"must_mention": ["required-source-field"]}})
    result = asyncio.run(run_suite(
        FakeTarget(), [case], runs_dir=tmp_path,
        assessment_plan=plan_for(case), runs_override=1,
        execution_mode="synthetic", evidence_level="fixture",
    ))
    root = tmp_path / result.run_id
    attempt = result.cases[0].attempts[0]
    assessment = json.loads((root / attempt.assessment_ref).read_bytes())
    assert "required-source-field" in assessment["checks"][0]["detail"]
    assert "required-source-field" in (root / attempt.report_ref).read_text()
