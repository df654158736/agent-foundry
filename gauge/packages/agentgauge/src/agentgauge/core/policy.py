"""Strict gates require sealed evidence and owner-verified observations and origins."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator

from agentgauge.core.assessment import AssessmentPlan, AttemptAssessment, unique
from agentgauge.core.collection import read_artifact
from agentgauge.core.context import (
    SNAPSHOT_KEYS,
    EvaluationContext,
    ObservationVerifier,
    compare_contexts,
    verify_context,
)
from agentgauge.core.evidence import ContractModel, EvidenceIndex, Identifier, Nonempty
from agentgauge.core.experiment import ExperimentManifest, Weight, compare_contracts, fingerprint
from agentgauge.core.statistics import OriginVerifier, assessment_statistics
from agentgauge.storage.sealing import PublicationVerifier, verify_sealed_run


class ProtectedCheck(ContractModel):
    case: Identifier
    tier: Literal["L1", "L2", "L3"]
    name: Nonempty


class GatePolicy(ContractModel):
    schema_version: Literal[1] = 1
    purpose: Literal["regression", "release"]
    intended_changes: tuple[str, ...] = ()
    required_evidence_level: Literal["real_entry", "production_shadow"]
    min_independent_runs: int = Field(ge=2, strict=True)
    must_pass_cases: tuple[Identifier, ...] = Field(min_length=1)
    protected_checks: tuple[ProtectedCheck, ...] = ()
    l2_total_tolerance: Weight

    _unique = field_validator("intended_changes", "must_pass_cases")(unique)

    @model_validator(mode="after")
    def declared_keys(self) -> GatePolicy:
        if set(self.intended_changes) - SNAPSHOT_KEYS["subject"]:
            raise ValueError("unknown intended subject changes")
        unique(tuple(f"{c.case}:{c.tier}:{c.name}" for c in self.protected_checks))
        return self


def _bundle(root, verifier, origin_verifier, publication_verifier):
    run = json.loads((root / "run.json").read_bytes())
    manifest = ExperimentManifest.model_validate(run["manifest"])
    failures = verify_sealed_run(root, scope=manifest.scope, run_id=run["run_id"],
                                 publication_verifier=publication_verifier)
    if failures:
        raise ValueError("SEALED_EVIDENCE_UNVERIFIED")
    index = EvidenceIndex.model_validate_json((root / "evidence-index.json").read_bytes())
    items = {item.ref.path: item for item in index.items}
    plan = AssessmentPlan.model_validate_json(
        read_artifact(root, items["assessment-plan.json"].ref)
    )
    records = [AttemptAssessment.model_validate_json(read_artifact(root, item.ref))
               for item in index.items if item.kind == "assessment"]
    context = EvaluationContext.model_validate(run["evaluation_context"])
    contexts = []
    context_slots = set()
    for item in index.items:
        if item.kind != "context":
            continue
        value = json.loads(read_artifact(root, item.ref))
        if "evaluation_context" not in value:
            continue
        slot = (item.binding.case, item.binding.attempt, item.binding.session_id)
        if slot in context_slots:
            raise ValueError("DUPLICATE_ATTEMPT_CONTEXT")
        context_slots.add(slot)
        contexts.append(EvaluationContext.model_validate(value["evaluation_context"]))
    context_errors = []
    for value in [context, *contexts]:
        if verify_context(value, verifier).status != "verified":
            context_errors.append("CONTEXT_UNVERIFIED")
        if compare_contexts(context, value, verifier=verifier).status != "verified":
            context_errors.append("ATTEMPT_CONTEXT_DIFFERS")
    if context_slots != {(r.case, r.attempt, r.session_id) for r in records}:
        raise ValueError("ATTEMPT_CONTEXT_COVERAGE_INVALID")
    stats = assessment_statistics({key: p.runs for key, p in manifest.execution.items()}, records,
                                  mode=context.mode, origin_verifier=origin_verifier)
    return run, manifest, plan, records, context, stats, context_errors


def evaluate_policy_gate(
    baseline_root: Path, candidate_root: Path, policy: GatePolicy, *,
    observation_verifier: ObservationVerifier | None = None,
    origin_verifier: OriginVerifier | None = None,
    publication_verifier: PublicationVerifier | None = None,
) -> dict:
    policy = GatePolicy.model_validate(policy.model_dump(mode="json"))
    result = {
        "status": "inconclusive", "regression": "inconclusive",
        "release_readiness": "inconclusive" if policy.purpose == "release" else "not_requested",
        "policy_sha256": fingerprint(policy.model_dump(mode="json")),
        "baseline": baseline_root.name, "candidate": candidate_root.name,
        "comparison": {"comparable": False, "level": "verified_evidence", "reasons": []},
        "reasons": [], "known_violations": [], "metrics": {}, "counts": {},
        "limitations": ["Verified distinct executions do not prove statistical independence."],
    }
    try:
        bundles = [_bundle(root, observation_verifier, origin_verifier, publication_verifier)
                   for root in (baseline_root, candidate_root)]
        a, b = bundles
        if a[0]["run_id"] == b[0]["run_id"]:
            result["reasons"].append("BASELINE_AND_CANDIDATE_IDENTICAL")
        origins = [{(r.execution_origin.system, r.execution_origin.execution_id) for r in bundle[3]
                    if r.execution_origin.system and r.execution_origin.execution_id}
                   for bundle in bundles]
        if origins[0] & origins[1]:
            result["reasons"].append("BASELINE_AND_CANDIDATE_REUSE_EXECUTIONS")
        comparison = compare_contracts(a[0], b[0])
        if not comparison["comparable"]:
            result["reasons"].extend(comparison["reasons"])
        if a[2] != b[2]:
            result["reasons"].append("ASSESSMENT_PLAN_DIFFERS")
        context_comparison = compare_contexts(
            a[4], b[4], intended_changes=frozenset(policy.intended_changes),
            verifier=observation_verifier,
        )
        result["reasons"].extend(context_comparison.reasons)
        if set(policy.must_pass_cases) - a[1].cases.keys():
            raise ValueError("PROTECTED_CASE_OUTSIDE_SELECTION")
        for check in policy.protected_checks:
            if (check.case not in a[2].cases
                    or f"{check.tier}:{check.name}" not in
                    a[2].cases[check.case].required_checks.keys()):
                raise ValueError("PROTECTED_CHECK_OUTSIDE_PLAN")
        for label, bundle in zip(("baseline", "candidate"), bundles, strict=True):
            run, manifest, plan, records, context, stats, context_errors = bundle
            result["reasons"].extend(f"{label}:{reason}" for reason in context_errors)
            result["counts"][label] = stats
            if context.mode != "live" or context.evidence_level != policy.required_evidence_level:
                result["reasons"].append(f"{label}:REAL_ENTRY_EVIDENCE_REQUIRED")
            if any(c["independence_status"] != "verified"
                   or c["independent_executions"] < policy.min_independent_runs
                   or c["independent_executions"] != c["planned"]
                   for c in stats["cases"].values()):
                result["reasons"].append(f"{label}:INDEPENDENT_EXECUTIONS_INSUFFICIENT")
            for record in records:
                case_plan = plan.cases[record.case]
                required_stages = {s.stage_id for s in case_plan.stages if s.required}
                if (record.execution_status != "complete"
                        or record.business_acceptance in {"blocked", "unassessed"}
                        or record.harness_correctness in {"blocked", "unassessed"}
                        or {c.key for c in record.checks} != case_plan.required_checks.keys()
                        or required_stages - {s.stage_id for s in record.stages}
                        or any(c.status not in {"passed", "failed"} for c in record.checks)
                        or any(s.status not in {"matched", "violated"} for s in record.stages
                               if s.stage_id in required_stages)):
                    result["reasons"].append(f"{label}:{record.case}:ASSESSMENT_INCOMPLETE")
                result["known_violations"].extend(
                    f"{label}:{record.case}:{record.attempt}:{c.key}"
                    for c in record.checks if c.status == "failed"
                )
                result["known_violations"].extend(
                    f"{label}:{record.case}:{record.attempt}:stage:{s.stage_id}"
                    for s in record.stages if s.status == "violated"
                )
        if result["reasons"]:
            return result
        result["comparison"]["comparable"] = True
        totals = []
        passed = []
        for _, manifest, _, records, _, _, _ in bundles:
            by_case = {case: [r for r in records if r.case == case] for case in manifest.cases}
            scores, green = {}, {}
            for case, values in by_case.items():
                scores[case] = sum(
                    sum((c.score or 0) * c.weight for c in r.checks if c.tier == "L2")
                    / (sum(c.weight for c in r.checks if c.tier == "L2") or 1)
                    for r in values
                ) / len(values)
                green[case] = sum(r.business_acceptance == r.harness_correctness == "passed"
                                  for r in values) >= manifest.execution[case].required_passes
            totals.append(round(sum(scores.values()), 1))
            passed.append(green)
        delta = round(totals[1] - totals[0], 1)
        regression = []
        if delta < -policy.l2_total_tolerance:
            regression.append("L2_TOTAL_REGRESSED")
        if any(c.tier == "L1" and c.status == "failed" for r in b[3] for c in r.checks):
            regression.append("CANDIDATE_L1_VIOLATION")
        if any(passed[0][case] and not passed[1][case] and b[1].execution[case].deterministic
               for case in b[1].cases):
            regression.append("DETERMINISTIC_CASE_REGRESSED")
        if any(not passed[1][case] for case in policy.must_pass_cases):
            regression.append("MUST_PASS_CASE_FAILED")
        if any(c.status != "passed" for protected in policy.protected_checks for r in b[3]
               if r.case == protected.case for c in r.checks
               if (c.tier, c.name) == (protected.tier, protected.name)):
            regression.append("PROTECTED_CHECK_FAILED")
        result["metrics"] = {"baseline_l2_total": totals[0], "candidate_l2_total": totals[1],
                             "l2_delta": delta}
        result["regression"] = "failed" if regression else "passed"
        result["reasons"].extend(regression)
        if policy.purpose == "release":
            ready = all(r.business_acceptance == r.harness_correctness == "passed" for r in b[3])
            result["release_readiness"] = "passed" if ready else "failed"
            if not ready:
                result["reasons"].append("CANDIDATE_ABSOLUTE_ACCEPTANCE_FAILED")
        result["status"] = "failed" if result["reasons"] else "passed"
    except (OSError, ValueError, KeyError, TypeError):
        result["reasons"].append("STRICT_GATE_EVIDENCE_OR_POLICY_INVALID")
    finally:
        result["comparison"]["reasons"] = list(result["reasons"])
    return result
