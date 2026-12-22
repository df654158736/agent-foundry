"""Attempt-local observations and owner finding validation under synthetic execution."""

import asyncio
import json

from agentgauge.contracts.target import RunContext
from agentgauge.core.attempt import run_attempt
from agentgauge.core.collection import verify_evidence_index
from agentgauge.core.context import (
    SNAPSHOT_KEYS,
    ContextProvider,
    EvaluationContext,
    ObservedRef,
    RuntimeSnapshot,
)
from agentgauge.core.evidence import EvidenceIndex
from agentgauge.core.findings import assessment_findings

from .fake_target import FakeTarget
from .test_core_end_to_end import _case
from .test_runner_evidence import plan_for


def execute(tmp_path, capture, *, target=None):
    case = _case()
    plan = plan_for(case).cases[case.case]
    result = asyncio.run(
        run_attempt(
            target or FakeTarget(),
            case,
            RunContext("session", case.case, 1),
            out_dir=tmp_path,
            run_id="run",
            case_plan=plan,
            try_id="try",
            context_capture=capture,
            evaluation_context=EvaluationContext(
                mode="live",
                evidence_level="fixture",
                provider=ContextProvider(name="fixture", version="1"),
            ),
            observation_verifier=lambda label, ref: True,
        )
    )
    document = json.loads((tmp_path / f"context/{case.case}-1.json").read_text())
    index = EvidenceIndex.model_validate_json((tmp_path / "evidence-index.json").read_bytes())
    assert verify_evidence_index(tmp_path, index, scope="", run_id="run") == ()
    assert all(item.binding.try_id == "try" for item in index.items)
    return result, document


def snapshot(capture, *, config="stable"):
    ref = capture.put_json({"actual_config": config})
    return RuntimeSnapshot(
        **{
            group: {
                key: ObservedRef(value=config if key == "config" else key, evidence_ref=ref)
                for key in keys
            }
            for group, keys in SNAPSHOT_KEYS.items()
        }
    )


def test_attempt_captures_before_execution_and_after_actual_trace(tmp_path):
    calls = []

    def capture(capture, trace, chain):
        calls.append((capture.phase, trace is not None))
        return snapshot(capture)

    result, document = execute(tmp_path, capture)
    assert calls == [("before", False), ("after", True)]
    assert document["evaluation_context"]["verification"] == "verified"
    assert document["verification_reasons"] == []
    assert result.committed


def test_after_uses_new_observation_and_reports_drift(tmp_path):
    result, document = execute(tmp_path, lambda c, t, chain: snapshot(c, config=c.phase))
    assert document["evaluation_context"]["verification"] == "drifted"
    assert "subject.config:CHANGED_DURING_RUN" in document["verification_reasons"]
    assert result.committed


def test_capture_failure_keeps_unknown_and_does_not_leak_source_errors(tmp_path):
    def capture(capture, trace, chain):
        if capture.phase == "after":
            raise RuntimeError("private-source-marker")
        return snapshot(capture)

    result, document = execute(tmp_path, capture)
    assert document["evaluation_context"]["verification"] == "unknown"
    assert document["evaluation_context"]["after"] is None
    assert document["capture_errors"] == {"after": "CONTEXT_CAPTURE_ERROR"}
    assert result.committed
    assert not any("private-source-marker" in path.read_text() for path in tmp_path.rglob("*.*"))


def test_a_different_phase_cannot_supply_the_snapshot(tmp_path):
    snapshots = []

    def capture(capture, trace, chain):
        if not snapshots:
            snapshots.append(snapshot(capture))
        return snapshots[0]

    _, document = execute(tmp_path, capture)
    assert document["capture_errors"] == {"after": "CONTEXT_CAPTURE_ERROR"}


def test_context_graph_rejects_a_reference_to_another_attempt(tmp_path):
    execute(tmp_path, lambda c, t, chain: snapshot(c))
    index = EvidenceIndex.model_validate_json((tmp_path / "evidence-index.json").read_bytes())
    item = next(item for item in index.items if item.ref.path.startswith("context/try/before/"))
    item.binding.try_id = "another-try"
    assert any(
        "EVIDENCE_INVALID" in reason
        for reason in verify_evidence_index(tmp_path, index, scope="", run_id="run")
    )


def test_invalid_owner_finding_hook_does_not_silently_pass(tmp_path):
    class Invalid(FakeTarget):
        def findings(self, *args, **kwargs):
            raise RuntimeError("private-finding-marker")

    result, document = execute(tmp_path, None, target=Invalid())
    assert result.evaluation_errors == ("FINDING_PROVIDER_ERROR",)
    assert not result.passed
    assert not any("private-finding-marker" in path.read_text() for path in tmp_path.rglob("*.*"))


def test_owner_finding_cannot_rebind_another_case(tmp_path):
    class Invalid(FakeTarget):
        def findings(self, trace, chain, assessment, plan, context_ref, **kwargs):
            observation = assessment.model_copy(update={"execution_status": "error"})
            findings = assessment_findings(
                observation,
                plan,
                target=self.name,
                context_ref=context_ref,
                **kwargs,
            )
            return (findings[-1].model_copy(update={"case": "other-case"}),)

    result, _ = execute(tmp_path, None, target=Invalid())
    assert result.evaluation_errors == ("FINDING_PROVIDER_ERROR",)
    assert not result.passed
