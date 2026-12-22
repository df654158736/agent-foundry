"""Synthetic execution and filesystem evidence contracts; no real agent or service."""

from __future__ import annotations

import asyncio
import json
from importlib.metadata import version

import pytest
from agentgauge import __version__
from agentgauge.cli.main import app
from agentgauge.contracts.target import RunContext
from agentgauge.core.assessment import AssessmentPlan, StageRecord
from agentgauge.core.collection import (
    EvidenceCollector,
    json_ref,
    read_artifact,
    verify_evidence_index,
)
from agentgauge.core.context import SNAPSHOT_KEYS, ObservedRef, RuntimeSnapshot
from agentgauge.core.evidence import EvidenceBinding, EvidenceIndex
from agentgauge.core.experiment import fingerprint
from agentgauge.core.runner import run_attempt, run_suite
from agentgauge.core.tiers.assertions import ASSERTIONS
from agentgauge.core.tiers.invariants import L1_CHECKS
from agentgauge.core.trace import Chain
from agentgauge.storage.artifacts import validate_run_evidence
from typer.testing import CliRunner

from .fake_target import FakeTarget
from .test_core_end_to_end import _case


def test_version_matches_installed_distribution():
    assert __version__ == version("agentgauge")


def plan_for(case, *, stages=(), business=None, harness=None):
    checks = {
        tier: list(values)
        for tier, values in {
            "L1": {name for name, value in case.expect.L1.items() if value is not False},
            "L2": set(case.expect.L2) - {"weights"},
            "L3": set(case.expect.L3),
        }.items()
    }
    keys = [f"{tier}:{name}" for tier, names in checks.items() for name in names]
    keys += [f"stage:{stage['stage_id']}" for stage in stages if stage.get("required", True)]
    return AssessmentPlan.model_validate(
        {
            "scope": "",
            "cases": {
                case.case: {
                    "case_sha256": fingerprint(case.model_dump(mode="json")),
                    "stages": stages,
                    "required_checks": checks,
                    "acceptance_axes": {
                        "business": keys if business is None else business,
                        "harness": keys if harness is None else harness,
                    },
                }
            },
        }
    )


def stage(required=True):
    return {
        "stage_id": "route",
        "contract_ref": {"kind": "fixture", "id": "route", "revision": "1"},
        "decision_owner": "agent",
        "required": required,
    }


def run_and_load(tmp_path, target, case, plan, **kwargs):
    result = asyncio.run(
        run_suite(target, [case], runs_dir=tmp_path, assessment_plan=plan, **kwargs)
    )
    root = tmp_path / result.run_id
    run = json.loads((root / "run.json").read_text())
    attempt = run["cases"][0]["attempts"][0]
    assessment = json.loads((root / attempt["assessment_ref"]).read_text())
    return root, run, attempt, assessment


def test_existing_target_missing_optional_stage_is_unassessed_not_incompatible(tmp_path):
    case = _case()
    root, run, attempt, assessment = run_and_load(
        tmp_path,
        FakeTarget(),
        case,
        plan_for(case, stages=[stage()]),
    )
    assert not attempt["passed"] and attempt["error"] == "EVALUATION_INCOMPLETE"
    assert assessment["business_acceptance"] == assessment["harness_correctness"] == "unassessed"
    assert assessment["execution_status"] == "complete"
    assert assessment["stages"][0]["status"] == "unobserved"
    assert run["evaluation_context"]["verification"] == "unknown"
    index = EvidenceIndex.model_validate_json((root / "evidence-index.json").read_bytes())
    assert verify_evidence_index(root, index, scope="", run_id=run["run_id"]) == ()
    assert validate_run_evidence(root, scope="", run_id=run["run_id"]) == ()


def test_legacy_target_does_not_fetch_optional_chain_or_create_sidecars(tmp_path):
    class Legacy(FakeTarget):
        async def fetch_chain(self, _):
            raise AssertionError("legacy suite must not fetch a chain")

    result = asyncio.run(run_suite(Legacy(), [_case()], runs_dir=tmp_path))
    root = tmp_path / result.run_id
    assert result.cases[0].passed
    assert not (root / "evidence-index.json").exists()
    assert "evaluation_context" not in json.loads((root / "run.json").read_text())


def test_scorers_execute_once_and_stage_result_has_real_artifact_refs(tmp_path, monkeypatch):
    calls = []

    def l1(trace, _):
        calls.append(("L1", trace.session_id))

    def l2(trace, _):
        calls.append(("L2", trace.session_id))
        return True, ""

    monkeypatch.setitem(L1_CHECKS, "count_once", l1)
    monkeypatch.setitem(ASSERTIONS, "count_once", l2)

    class Assessed(FakeTarget):
        def stage_assessor(self):
            return self

        def assess(self, trace, chain, plan):
            calls.append(("stage", trace.session_id))
            assert chain.session_id == trace.session_id
            ref = json_ref(
                f"traces/{trace.case}-{trace.attempt}.json", trace.model_dump(mode="json")
            )
            return [
                StageRecord(
                    stage_id="route", decision_owner="agent", status="matched", evidence_refs=(ref,)
                )
            ]

    case = _case(expect={"L1": {"count_once": True}, "L2": {"count_once": True}})
    root, run, attempt, assessment = run_and_load(
        tmp_path,
        Assessed(),
        case,
        plan_for(case, stages=[stage()]),
        runs_override=2,
    )
    assert attempt["passed"] and assessment["harness_correctness"] == "passed"
    assert [key for key, _ in calls].count("L1") == 2
    assert [key for key, _ in calls].count("L2") == 2
    assert [key for key, _ in calls].count("stage") == 2
    assert run["summary"]["committed_attempts"] == 2
    index = EvidenceIndex.model_validate_json((root / "evidence-index.json").read_bytes())
    assert verify_evidence_index(root, index, scope="", run_id=run["run_id"]) == ()
    assert "CHAIN_COVERAGE_UNOBSERVED:server_issued" in attempt["evidence_gaps"]


@pytest.mark.parametrize("where", ["L1", "L2"])
def test_scorer_error_is_unassessed_and_does_not_persist_exception_inputs(
    tmp_path, monkeypatch, where
):
    def broken(*_):
        raise RuntimeError("private-fixture-marker")

    monkeypatch.setitem(L1_CHECKS if where == "L1" else ASSERTIONS, "broken", broken)
    case = _case(expect={where: {"broken": True}})
    root, _, attempt, assessment = run_and_load(tmp_path, FakeTarget(), case, plan_for(case))
    assert attempt["error"] == "EVALUATION_INCOMPLETE"
    assert assessment["business_acceptance"] == "unassessed"
    assert assessment["checks"][0]["status"] == "error"
    assert assessment["checks"][0]["score"] is None
    assert all("private-fixture-marker" not in path.read_text() for path in root.rglob("*.json"))


def test_failed_stage_is_distinct_from_passed_business_checks(tmp_path):
    class Violated(FakeTarget):
        def stage_assessor(self):
            return self

        def assess(self, trace, chain, plan):
            return [
                StageRecord(
                    stage_id="route",
                    decision_owner="agent",
                    status="violated",
                    evidence_refs=(
                        json_ref(
                            f"traces/{trace.case}-{trace.attempt}.json",
                            trace.model_dump(mode="json"),
                        ),
                    ),
                )
            ]

    case = _case()
    plan = plan_for(case, stages=[stage()], business=["L2:expect_value"], harness=["stage:route"])
    _, _, attempt, assessment = run_and_load(tmp_path, Violated(), case, plan)
    assert assessment["business_acceptance"] == "passed"
    assert assessment["harness_correctness"] == "failed" and not attempt["passed"]


def test_optional_missing_stage_does_not_turn_into_a_required_gate(tmp_path):
    case = _case()
    _, _, attempt, assessment = run_and_load(
        tmp_path,
        FakeTarget(),
        case,
        plan_for(case, stages=[stage(False)]),
    )
    assert attempt["passed"] and assessment["stages"][0]["status"] == "unobserved"


def test_failed_committer_retains_results_but_does_not_increment_committed_count(tmp_path):
    class FailingCommitter:
        async def commit(self, receipt):
            assert receipt.state == "COMMITTED" and receipt.assessment_ref and receipt.trace_ref
            raise RuntimeError("private-commit-marker")

    case = _case()
    root, run, attempt, assessment = run_and_load(
        tmp_path,
        FakeTarget(),
        case,
        plan_for(case),
        attempt_committer=FailingCommitter(),
    )
    assert assessment["business_acceptance"] == "passed"
    assert attempt["error"] == "ATTEMPT_COMMIT_UNCONFIRMED" and not attempt["committed"]
    assert run["summary"]["committed_attempts"] == 0
    receipt = json.loads((root / attempt["receipt_ref"]).read_text())
    assert receipt["state"] == "ERROR" and receipt["reason_code"] == attempt["error"]


def test_wrong_trace_identity_is_not_scored_or_relabelled(tmp_path):
    class Wrong(FakeTarget):
        async def run(self, case, ctx, answerer):
            trace = await super().run(case, ctx, answerer)
            return trace.model_copy(update={"session_id": "unrelated-session"})

    case = _case()
    _, _, attempt, assessment = run_and_load(tmp_path, Wrong(), case, plan_for(case))
    assert attempt["error"] == "TRACE_EVIDENCE_INVALID" and not attempt["trace_ref"]
    assert assessment["execution_status"] == "error"
    assert all(check["status"] == "unobserved" for check in assessment["checks"])


def test_wrong_chain_session_is_gap_not_trusted_coverage(tmp_path):
    class Wrong(FakeTarget):
        async def fetch_chain(self, session_id):
            return Chain(session_id="unrelated-session")

    case = _case()
    root, _, attempt, _ = run_and_load(tmp_path, Wrong(), case, plan_for(case))
    assert attempt["evidence_gaps"] == ["CHAIN_SESSION_MISMATCH"]
    assert not list(root.glob("chains/*.json"))


def test_context_capture_before_after_and_authority_are_independent(tmp_path):
    class Contextual(FakeTarget):
        def __init__(self):
            super().__init__()
            self.phases = []

        async def evaluation_context(self, capture):
            self.phases.append(capture.phase)
            ref = capture.put_json({"source": "synthetic-owner", "phase": capture.phase})
            return RuntimeSnapshot(
                **{
                    group: {
                        key: ObservedRef(value="fixture-value", evidence_ref=ref) for key in keys
                    }
                    for group, keys in SNAPSHOT_KEYS.items()
                }
            )

    case, target = _case(), Contextual()
    _, run, _, _ = run_and_load(
        tmp_path,
        target,
        case,
        plan_for(case),
        execution_mode="synthetic",
        evidence_level="contract",
    )
    assert target.phases == ["before", "after"]
    assert run["evaluation_context"]["verification"] == "unknown"
    _, run, _, _ = run_and_load(
        tmp_path,
        Contextual(),
        case,
        plan_for(case),
        execution_mode="synthetic",
        evidence_level="contract",
        observation_verifier=lambda key, value: True,
    )
    assert run["evaluation_context"]["verification"] == "verified"


def test_context_hook_error_has_safe_code_and_does_not_stop_other_assessments(tmp_path):
    class Broken(FakeTarget):
        def evaluation_context(self, capture):
            raise RuntimeError("private-context-marker")

    case = _case()
    root, run, _, assessment = run_and_load(tmp_path, Broken(), case, plan_for(case))
    assert run["context_capture_errors"] == {
        "before": "CONTEXT_CAPTURE_ERROR",
        "after": "CONTEXT_CAPTURE_ERROR",
    }
    assert run["evaluation_context"]["verification"] == "unknown"
    assert assessment["business_acceptance"] == "passed"
    assert all("private-context-marker" not in path.read_text() for path in root.rglob("*.json"))


def test_runner_retains_before_and_after_drift_even_when_business_passes(tmp_path):
    class Drifting(FakeTarget):
        def evaluation_context(self, capture):
            value = capture.phase
            ref = capture.put_json({"config_revision": value})
            return RuntimeSnapshot(subject={"config": ObservedRef(value=value, evidence_ref=ref)})

    case = _case()
    _, run, _, assessment = run_and_load(tmp_path, Drifting(), case, plan_for(case))
    context = run["evaluation_context"]
    assert context["verification"] == "drifted"
    assert context["before"]["subject"]["config"]["value"] == "before"
    assert context["after"]["subject"]["config"]["value"] == "after"
    assert assessment["business_acceptance"] == "passed"


def test_maximum_case_identifier_has_a_valid_generated_session(tmp_path):
    case = _case(case="OK-" + "a" * 125)
    _, _, attempt, _ = run_and_load(tmp_path, FakeTarget(), case, plan_for(case))
    assert attempt["passed"] and len(attempt["session_id"]) <= 128


def test_index_rejects_tampering_cross_scope_missing_files_and_rebound_sessions(tmp_path):
    case = _case()
    root, run, attempt, _ = run_and_load(tmp_path, FakeTarget(), case, plan_for(case))
    index = EvidenceIndex.model_validate_json((root / "evidence-index.json").read_bytes())
    assert verify_evidence_index(root, index, scope="another/world", run_id=run["run_id"])
    trace_item = next(item for item in index.items if item.kind == "trace")
    rebound = index.model_copy(deep=True)
    next(item for item in rebound.items if item.kind == "trace").binding.session_id = "other"
    assert verify_evidence_index(root, rebound, scope="", run_id=run["run_id"])
    (root / attempt["trace_ref"]).write_text("{}")
    with pytest.raises(ValueError, match="HASH_MISMATCH"):
        read_artifact(root, trace_item.ref)
    assert verify_evidence_index(root, index, scope="", run_id=run["run_id"])
    (root / attempt["trace_ref"]).unlink()
    assert verify_evidence_index(root, index, scope="", run_id=run["run_id"])


def test_collection_rejects_symlink_escape_and_foreign_attempt_reference(tmp_path):
    root = tmp_path / "run"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "escape").symlink_to(outside, target_is_directory=True)
    collector = EvidenceCollector(root, scope="project/world", run_id="run-1", target="fake")
    with pytest.raises(ValueError, match="ESCAPES_ROOT"):
        collector.put_json("escape/payload.json", {}, kind="context")
    binding = EvidenceBinding(case="case-1", attempt=1, session_id="session-1", try_id="try-1")
    ref = collector.put_json("traces/first.json", {}, kind="trace", binding=binding)
    with pytest.raises(ValueError, match="ATTEMPT_MISMATCH"):
        collector.validate_refs((ref,), binding.model_copy(update={"session_id": "session-2"}))


def test_standalone_attempt_uses_frozen_identity_and_does_not_run_the_suite(tmp_path):
    case = _case()
    ctx = RunContext(session_id="isolated-session", case_id=case.case, attempt=1)
    result = asyncio.run(
        run_attempt(
            FakeTarget(),
            case,
            ctx,
            out_dir=tmp_path,
            run_id="isolated-run",
            scope="",
            case_plan=plan_for(case).cases[case.case],
            try_id="physical-1",
        )
    )
    receipt = json.loads((tmp_path / result.receipt_ref).read_text())
    assert result.committed and receipt["try_id"] == "physical-1"
    assert receipt["execution_origin"]["execution_id"] is None
    assert not (tmp_path / "run.json").exists()


def test_target_cannot_mutate_the_frozen_case_to_remove_checks(tmp_path):
    class Mutating(FakeTarget):
        async def run(self, case, ctx, answerer):
            case.expect.L2.clear()
            return await super().run(case, ctx, answerer)

    case = _case(expect={"L2": {"expect_value": -999}})
    _, _, attempt, assessment = run_and_load(tmp_path, Mutating(), case, plan_for(case))
    assert not attempt["passed"] and case.expect.L2 == {"expect_value": -999}
    assert assessment["checks"][0]["status"] == "failed"


def test_required_stage_cannot_be_removed_by_assessor_mutating_its_plan(tmp_path):
    class Mutating(FakeTarget):
        def stage_assessor(self):
            return self

        def assess(self, trace, chain, plan):
            plan.stages = ()
            return []

    case = _case()
    _, _, attempt, assessment = run_and_load(
        tmp_path,
        Mutating(),
        case,
        plan_for(case, stages=[stage()]),
    )
    assert attempt["error"] == "EVALUATION_INCOMPLETE"
    assert assessment["stages"][0]["status"] == "unobserved"


def test_stage_cannot_claim_an_unwritten_evidence_reference(tmp_path):
    class Unwritten(FakeTarget):
        def stage_assessor(self):
            return self

        def assess(self, trace, chain, plan):
            return [
                StageRecord(
                    stage_id="route",
                    decision_owner="agent",
                    status="matched",
                    evidence_refs=(json_ref("absent.json", {}),),
                )
            ]

    case = _case()
    _, _, attempt, assessment = run_and_load(
        tmp_path,
        Unwritten(),
        case,
        plan_for(case, stages=[stage()]),
    )
    assert attempt["evaluation_errors"] == ["STAGE_ASSESSMENT_ERROR"]
    assert assessment["harness_correctness"] == "unassessed"


def test_invalid_plan_cli_is_safe_and_exits_before_target_execution(tmp_path, monkeypatch):
    from agentgauge.cli import main

    case = _case()
    monkeypatch.setattr(main, "get_target", lambda _: FakeTarget())
    monkeypatch.setattr(main, "load_suite", lambda *_args, **_kwargs: [case])
    plan = tmp_path / "plan.json"
    plan.write_text('{"schema_version":99,"sensitive":"private-plan-marker"}')
    result = CliRunner().invoke(app, ["run", "--target", "fake", "--assessment-plan", str(plan)])
    assert result.exit_code == 2 and "private-plan-marker" not in result.output


def test_read_validation_rejects_missing_attempts_and_swapped_receipt_links(tmp_path):
    case = _case()
    root, run, _, _ = run_and_load(tmp_path, FakeTarget(), case, plan_for(case), runs_override=2)
    assert validate_run_evidence(root, scope="", run_id=run["run_id"]) == ()
    attempts = run["cases"][0]["attempts"]
    attempts[0]["receipt_ref"] = attempts[1]["receipt_ref"]
    (root / "run.json").write_text(json.dumps(run))
    assert validate_run_evidence(root, scope="", run_id=run["run_id"])
    run["cases"][0]["attempts"] = attempts[1:]
    (root / "run.json").write_text(json.dumps(run))
    assert validate_run_evidence(root, scope="", run_id=run["run_id"])


def test_read_validation_preserves_legacy_as_unknown(tmp_path):
    result = asyncio.run(run_suite(FakeTarget(), [_case()], runs_dir=tmp_path))
    assert validate_run_evidence(tmp_path / result.run_id, scope="", run_id=result.run_id) == (
        "EVIDENCE_INDEX_UNOBSERVED",
    )
