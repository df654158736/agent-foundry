"""Synthetic contracts, including fake authority callbacks; never evidence of a real agent run."""

import asyncio
import hashlib
import json

import pytest
from agentgauge.contracts.target import RunContext
from agentgauge.core.attempt import run_attempt
from agentgauge.core.collection import EvidenceCollector, json_bytes
from agentgauge.core.context import SNAPSHOT_KEYS, EvaluationContext
from agentgauge.core.evidence import ExecutionOrigin
from agentgauge.core.experiment import build_manifest
from agentgauge.core.policy import GatePolicy, evaluate_policy_gate
from agentgauge.storage.sealing import publish_sealed_run, seal_run, verify_sealed_run

from .test_experiment_gate import ExampleTarget, sample
from .test_object_storage import MemoryStore
from .test_runner_evidence import plan_for


def policy(**overrides):
    return GatePolicy.model_validate({
        "purpose": "release", "required_evidence_level": "real_entry",
        "min_independent_runs": 2, "must_pass_cases": ["sample-A"],
        "protected_checks": [{"case": "sample-A", "tier": "L1", "name": "terminal_required"}],
        "l2_total_tolerance": 100, **overrides,
    })


def fixture_run(root, *, wrong=(), duplicate_origin=False, mode="live", unknown_context=False):
    root.mkdir()
    case = sample(run={"runs": 2, "pass_if": ">=2"})
    plan = plan_for(case)
    collector = EvidenceCollector(root, scope="project/world", run_id=root.name, target="example")
    plan.scope = "project/world"
    collector.put_json("assessment-plan.json", plan.model_dump(mode="json"), kind="plan")
    source = collector.put_json("context/source.json", {"fixture": True}, kind="context")
    snapshot = {group: {key: {"value": "fixture", "evidence_ref": source.model_dump()}
                        for key in keys} for group, keys in SNAPSHOT_KEYS.items()}
    context = EvaluationContext(mode=mode, evidence_level="real_entry",
                                provider={"name": "synthetic-test", "version": "1"},
                                before=None if unknown_context else snapshot, after=snapshot)
    manifest = build_manifest([case], concurrency=1)
    manifest.scope = "project/world"
    attempts = []
    for number in (1, 2):
        origin_source = collector.put_json(f"context/origin-{number}.json",
                                           {"fixture_execution": number}, kind="context")
        origin = ExecutionOrigin(system="fixture-authority", execution_id=(
            "same" if duplicate_origin else f"{root.name}-{number}"), receipt_ref=origin_source)
        result = asyncio.run(run_attempt(
            ExampleTarget(wrong=wrong), case, RunContext(f"{root.name}-session-{number}",
                                                       case.case, number, {}),
            out_dir=root, run_id=root.name, scope="project/world", collector=collector,
            case_plan=plan.cases[case.case], execution_origin=origin, evaluation_context=context,
            observation_verifier=lambda *_: True,
        ))
        attempts.append(result.__dict__)
    index = collector.write_index()
    run = {"run_id": root.name, "target": "example", "manifest": manifest.model_dump(mode="json"),
           "evaluation_context": context.model_dump(mode="json"),
           "evidence_index_ref": index.model_dump(mode="json"),
           "cases": [{"case": case.case, "attempts": attempts}]}
    (root / "run.json").write_bytes(json_bytes(run))
    seal_run(root, scope="project/world", run_id=root.name)
    return root


def gate(a, b, selected=None, **kwargs):
    return evaluate_policy_gate(a, b, selected or policy(),
                                observation_verifier=lambda *_: True,
                                origin_verifier=lambda _: True, **kwargs)


def test_sealing_is_idempotent_and_tampered_sidecars_are_rejected(tmp_path):
    root = fixture_run(tmp_path / "one")
    seal = seal_run(root, scope="project/world", run_id="one")
    assert seal_run(root, scope="project/world", run_id="one") == seal
    assert verify_sealed_run(root, scope="project/world", run_id="one") == ()
    (root / "traces/sample-A-1.json").write_bytes(b"{}")
    assert verify_sealed_run(root, scope="project/world", run_id="one")
    with pytest.raises(ValueError):
        seal_run(root, scope="project/world", run_id="one")


def test_seal_is_published_last_and_conflicting_content_is_never_overwritten(tmp_path):
    root = fixture_run(tmp_path / "one")
    store = MemoryStore()
    ref = publish_sealed_run(store, root, runs_prefix="agentgauge/runs",
                             scope="project/world", run_id="one")
    assert list(store.objects)[-1] == ref.path
    assert hashlib.sha256(store.get_bytes(ref.path)).hexdigest() == ref.sha256
    assert publish_sealed_run(store, root, runs_prefix="agentgauge/runs",
                              scope="project/world", run_id="one") == ref
    key = "agentgauge/runs/scopes/project/world/one/run.json"
    store.objects[key] = b"conflict"
    with pytest.raises(ValueError, match="SEALED_CONTENT_CONFLICT"):
        publish_sealed_run(store, root, runs_prefix="agentgauge/runs",
                           scope="project/world", run_id="one")
    assert store.objects[key] == b"conflict"


def test_lost_fence_cannot_publish_a_seal(tmp_path):
    root = fixture_run(tmp_path / "one")
    store = MemoryStore()

    def stopped():
        if any(path.endswith("run.json") for path in store.objects):
            raise RuntimeError("fence lost")

    with pytest.raises(RuntimeError):
        publish_sealed_run(store, root, runs_prefix="agentgauge/runs", scope="project/world",
                           run_id="one", ensure_current=stopped)
    assert not any(path.endswith("seal.json") for path in store.objects)


def test_online_seal_alone_is_not_authoritative_publication(tmp_path):
    root = fixture_run(tmp_path / "one")
    (root / "seal.json").unlink()
    seal_run(root, scope="project/world", run_id="one", job_id="job", fence=2,
             source_refs=({"path": "committed/one.json", "sha256": "a" * 64},))
    assert verify_sealed_run(root, scope="project/world", run_id="one") \
        == ("ONLINE_PUBLICATION_UNVERIFIED",)


def test_verified_contracts_pass_but_self_reported_context_and_origins_do_not(tmp_path):
    a, b = fixture_run(tmp_path / "a"), fixture_run(tmp_path / "b")
    assert gate(a, b)["status"] == "passed"
    result = evaluate_policy_gate(a, b, policy())
    assert result["status"] == "inconclusive"
    assert gate(a, fixture_run(tmp_path / "duplicate", duplicate_origin=True))["status"] \
        == "inconclusive"
    assert gate(a, fixture_run(tmp_path / "unknown", unknown_context=True))["status"] \
        == "inconclusive"
    assert gate(a, fixture_run(tmp_path / "replay", mode="replay"))["status"] == "inconclusive"


def test_both_red_does_not_mean_release_ready_and_tolerance_cannot_hide_protection(tmp_path):
    a, b = fixture_run(tmp_path / "a", wrong=(1, 2)), fixture_run(tmp_path / "b", wrong=(1, 2))
    result = gate(a, b)
    assert result["status"] == result["release_readiness"] == "failed"
    assert "CANDIDATE_ABSOLUTE_ACCEPTANCE_FAILED" in result["reasons"]
    assert result["known_violations"]
    a = fixture_run(tmp_path / "green")
    result = gate(a, b, policy(protected_checks=[
        {"case": "sample-A", "tier": "L2", "name": "must_mention"}]))
    assert "PROTECTED_CHECK_FAILED" in result["reasons"]


def test_invalid_policy_and_scope_mismatch_are_not_green(tmp_path):
    with pytest.raises(ValueError):
        policy(min_independent_runs=True)
    a, b = fixture_run(tmp_path / "a"), fixture_run(tmp_path / "b")
    assert gate(a, b, policy(must_pass_cases=["absent"]))["status"] == "inconclusive"
    data = json.loads((b / "run.json").read_bytes())
    data["manifest"]["scope"] = "other/world"
    (b / "run.json").write_bytes(json_bytes(data))
    assert gate(a, b)["status"] == "inconclusive"
