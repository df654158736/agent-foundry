"""Late source observations remain declarations until an independent owner verifies them."""

import asyncio
import json

import pytest
from agentgauge.contracts.target import RunContext
from agentgauge.core.attempt import run_attempt
from agentgauge.core.collection import verify_evidence_index
from agentgauge.core.evidence import EvidenceBinding, EvidenceIndex, ExecutionOrigin
from agentgauge.core.statistics import assessment_statistics

from .fake_target import FakeTarget
from .test_core_end_to_end import _case
from .test_runner_evidence import plan_for


def execute(root, capture, **overrides):
    case = _case()
    return asyncio.run(
        run_attempt(
            FakeTarget(),
            case,
            RunContext("session", case.case, 1),
            out_dir=root,
            run_id="run",
            try_id="try",
            case_plan=plan_for(case).cases[case.case],
            origin_capture=capture,
            **overrides,
        )
    )


def source(capture, trace, chain):
    assert capture.phase == "after" and trace.session_id == "session"
    ref = capture.put_json({"native_execution": "server-issued"})
    return ExecutionOrigin(system="fixture", execution_id="native", receipt_ref=ref)


def test_late_origin_is_bound_but_never_overwrites_the_running_observation(tmp_path):
    from agentgauge.core.assessment import AttemptAssessment

    result = execute(tmp_path, source)
    running = json.loads((tmp_path / "running-try.json").read_bytes())
    receipt = json.loads((tmp_path / result.receipt_ref).read_bytes())
    assessment = AttemptAssessment.model_validate_json(
        (tmp_path / result.assessment_ref).read_bytes()
    )
    assert running["execution_origin"] == ExecutionOrigin().model_dump(mode="json")
    assert receipt["execution_origin"] == assessment.execution_origin.model_dump(mode="json")
    assert assessment.execution_origin.execution_id == "native"
    index = EvidenceIndex.model_validate_json((tmp_path / "evidence-index.json").read_bytes())
    assert verify_evidence_index(tmp_path, index, scope="", run_id="run") == ()
    assert (
        assessment_statistics({assessment.case: 1}, [assessment], mode="live")["total"][
            "independent_executions"
        ]
        == 0
    )
    assert (
        assessment_statistics(
            {assessment.case: 1}, [assessment], mode="live", origin_verifier=lambda _: True
        )["total"]["independent_executions"]
        == 1
    )


@pytest.mark.parametrize(
    "variation", ["exception", "missing_ref", "unindexed", "before", "other_try"]
)
def test_invalid_provider_never_leaks_or_creates_a_known_origin(tmp_path, variation):
    def invalid(capture, trace, chain):
        if variation == "exception":
            raise RuntimeError("private-provider-credential")
        if variation == "missing_ref":
            return ExecutionOrigin(system="fixture", execution_id="native")
        if variation == "unindexed":
            return ExecutionOrigin(
                system="fixture",
                execution_id="native",
                receipt_ref={
                    "path": "context/try/after/missing.json",
                    "sha256": "a" * 64,
                },
            )
        collector = capture._collector
        other = EvidenceBinding(
            case=trace.case,
            attempt=trace.attempt,
            session_id=trace.session_id,
            try_id="other" if variation == "other_try" else "try",
        )
        ref = collector.put_json(
            f"context/{other.try_id}/{'before' if variation == 'before' else 'after'}/source.json",
            {"native": True},
            kind="context",
            binding=other,
        )
        return ExecutionOrigin(system="fixture", execution_id="native", receipt_ref=ref)

    result = execute(tmp_path, invalid)
    receipt = json.loads((tmp_path / result.receipt_ref).read_bytes())
    assert receipt["execution_origin"] == ExecutionOrigin().model_dump(mode="json")
    assert "ORIGIN_CAPTURE_ERROR" in result.evidence_gaps
    assert all(
        b"private-provider-credential" not in p.read_bytes() for p in tmp_path.rglob("*.json")
    )


def test_no_observed_origin_is_not_a_provider_error(tmp_path):
    result = execute(tmp_path, lambda *_: ExecutionOrigin())
    assert "ORIGIN_CAPTURE_ERROR" not in result.evidence_gaps


def test_late_capture_cannot_relabel_an_existing_origin(tmp_path):
    with pytest.raises(ValueError, match="no prior origin"):
        execute(
            tmp_path,
            source,
            execution_origin=ExecutionOrigin(system="existing", execution_id="native"),
        )
    assert not list(tmp_path.iterdir())


def test_origin_receipts_are_part_of_the_verified_graph(tmp_path):
    result = execute(tmp_path, source)
    index = EvidenceIndex.model_validate_json((tmp_path / "evidence-index.json").read_bytes())
    receipt = json.loads((tmp_path / result.receipt_ref).read_bytes())
    ref = receipt["execution_origin"]["receipt_ref"]
    index.items = tuple(item for item in index.items if item.ref.path != ref["path"])
    failures = verify_evidence_index(tmp_path, index, scope="", run_id="run")
    assert f"{result.assessment_ref}:EVIDENCE_INVALID" in failures
    assert f"{result.receipt_ref}:EVIDENCE_INVALID" in failures
