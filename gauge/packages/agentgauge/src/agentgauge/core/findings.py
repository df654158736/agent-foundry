"""Evidence-bound issue reports; a failed observation does not establish its root cause."""

from __future__ import annotations

from collections import defaultdict
from typing import Literal

from pydantic import Field, field_validator, model_validator

from agentgauge.core.assessment import AttemptAssessment, CaseAssessmentPlan
from agentgauge.core.evidence import (
    ArtifactRef,
    ContractModel,
    Identifier,
    Nonempty,
    SourceRef,
    scope_path,
)
from agentgauge.core.experiment import fingerprint


class Component(ContractModel):
    service: Nonempty
    layer: Nonempty | None = None
    owner: Nonempty | None = None


class Reproduction(ContractModel):
    session_id: Identifier | None = None
    steps: tuple[Nonempty, ...] = Field(min_length=1)
    evidence_level: (
        Literal["mock", "fixture", "contract", "integration", "real_entry", "production_shadow"]
        | None
    ) = None


class Finding(ContractModel):
    schema_version: Literal[1] = 1
    finding_id: Identifier
    scope: str
    run_id: Identifier | None = None
    case: Identifier | None = None
    attempt: int | None = Field(default=None, ge=1, strict=True)
    evaluation_tier: Literal["L1", "L2", "L3"] | None = None
    component: Component
    category: Literal[
        "agent",
        "harness",
        "foundation_service",
        "data_permission",
        "environment",
        "evaluator",
        "gold_or_spec",
        "unclassified",
    ]
    confidence: Literal["suspected", "confirmed", "unknown"]
    contract_ref: SourceRef
    expected: Nonempty
    actual: Nonempty
    difference_pattern: Nonempty
    first_divergent_stage: Identifier | None = None
    first_divergence_pending: Nonempty | None = None
    reproduction: Reproduction
    evidence_refs: tuple[ArtifactRef, ...] = ()
    root_cause_evidence_refs: tuple[ArtifactRef, ...] = ()
    impact: dict[Nonempty, Nonempty]
    owner_role: Nonempty
    next_action: Nonempty
    recovery_criteria: tuple[Nonempty, ...] = Field(min_length=1)
    status: Literal["open", "acknowledged", "resolved", "verified", "disputed"] = "open"
    context_ref: ArtifactRef
    recovery_evidence_refs: tuple[ArtifactRef, ...] = ()
    dispute_options: tuple[Nonempty, ...] = ()
    dispute_decision_owner: Nonempty | None = None

    _scope = field_validator("scope")(scope_path)

    @model_validator(mode="after")
    def evidence_requirements(self) -> Finding:
        identity = (self.run_id, self.case, self.attempt)
        if any(value is not None for value in identity) and any(
            value is None for value in identity
        ):
            raise ValueError("findings require a complete attempt identity or a preflight identity")
        if self.run_id is None and self.reproduction.session_id is not None:
            raise ValueError("preflight findings cannot invent an execution session")
        if self.first_divergent_stage is None and self.first_divergence_pending is None:
            raise ValueError("unknown first divergence requires an investigation step")
        if self.confidence == "confirmed" and (
            self.category == "unclassified"
            or self.contract_ref.revision is None
            or not self.evidence_refs
            or not self.root_cause_evidence_refs
            or self.actual == self.expected
        ):
            raise ValueError(
                "confirmed causes require a versioned contract and direct cause evidence"
            )
        if self.status == "verified" and (
            not self.recovery_evidence_refs
            or any(ref in self.evidence_refs for ref in self.recovery_evidence_refs)
        ):
            raise ValueError("verification requires new recovery evidence")
        if (
            self.status == "disputed"
            and self.category == "gold_or_spec"
            and (
                self.contract_ref.revision is None
                or len(set(self.dispute_options)) < 2
                or self.dispute_decision_owner is None
            )
        ):
            raise ValueError(
                "spec disputes require the original revision, options and decision owner"
            )
        return self

    @property
    def dedup_key(self) -> str:
        return fingerprint(
            {
                "scope": self.scope,
                "component": self.component.model_dump(mode="json"),
                "contract_ref": self.contract_ref.model_dump(mode="json", exclude={"evidence_ref"}),
                "difference_pattern": self.difference_pattern,
            }
        )

    def references(self) -> tuple[ArtifactRef, ...]:
        refs = (self.context_ref,) + self.evidence_refs + self.root_cause_evidence_refs
        refs += self.recovery_evidence_refs
        if self.contract_ref.evidence_ref is not None:
            refs += (self.contract_ref.evidence_ref,)
        return tuple({(ref.path, ref.sha256, ref.media_type): ref for ref in refs}.values())


def group_findings(findings: tuple[Finding, ...]) -> tuple[tuple[Finding, ...], ...]:
    """Group repeated differences while preserving every affected execution."""
    groups: dict[str, list[Finding]] = defaultdict(list)
    seen: set[str] = set()
    for finding in findings:
        if finding.finding_id in seen:
            raise ValueError("duplicate finding identity")
        seen.add(finding.finding_id)
        groups[finding.dedup_key].append(finding)
    return tuple(tuple(groups[key]) for key in sorted(groups))


def assessment_findings(
    assessment: AttemptAssessment,
    plan: CaseAssessmentPlan,
    *,
    scope: str,
    run_id: str,
    target: str,
    context_ref: ArtifactRef,
    evidence_level: str | None = None,
) -> tuple[Finding, ...]:
    """Report observations conservatively; domain attribution belongs to the owner."""
    common = dict(
        scope=scope,
        run_id=run_id,
        case=assessment.case,
        attempt=assessment.attempt,
        reproduction=Reproduction(
            session_id=assessment.session_id,
            evidence_level=evidence_level,
            steps=("Re-run the frozen case and assessment plan in the recorded context.",),
        ),
        context_ref=context_ref,
        impact={
            "business_acceptance": assessment.business_acceptance,
            "harness_correctness": assessment.harness_correctness,
            "execution_status": assessment.execution_status,
        },
        first_divergence_pending="Inspect ordered inputs and outputs for the first divergence.",
        owner_role="triage",
        next_action="Assign the owner after checking the referenced observations.",
        recovery_criteria=(
            "Repeat the frozen case with complete evidence and satisfy its contract.",
        ),
    )
    items = []
    for check in assessment.checks:
        if check.status == "passed":
            continue
        items.append(
            dict(
                evaluation_tier=check.tier,
                component=Component(service=target, layer="evaluation"),
                category="evaluator" if check.status in {"error", "unobserved"} else "unclassified",
                confidence="suspected" if check.status == "error" else "unknown",
                contract_ref=SourceRef(kind="case", id=assessment.case, revision=plan.case_sha256),
                expected=f"{check.key}: passed",
                actual=(f"{check.key}: {check.status}"
                        + (f"; {check.detail}" if check.detail else "")),
                difference_pattern=(
                    f"check:{check.key}:{check.status}:{check.reason_code or 'unspecified'}"
                ),
                evidence_refs=check.evidence_refs,
            )
        )
    expectations = {stage.stage_id: stage for stage in plan.stages}
    for stage in assessment.stages:
        if stage.status == "matched" or not expectations[stage.stage_id].required:
            continue
        items.append(
            dict(
                component=Component(
                    service=target, layer=stage.observed_component or stage.stage_id
                ),
                category="unclassified",
                confidence="unknown",
                contract_ref=expectations[stage.stage_id].contract_ref,
                expected=f"stage:{stage.stage_id}: matched",
                actual=(
                    f"stage:{stage.stage_id}: {stage.status}; "
                    f"{stage.reason_code or 'reason unobserved'}"
                ),
                difference_pattern=f"stage:{stage.stage_id}:{stage.status}",
                evidence_refs=tuple(
                    {
                        ref.path: ref
                        for ref in (stage.input_refs + stage.output_refs + stage.evidence_refs)
                    }.values()
                ),
            )
        )
    if assessment.execution_status == "error":
        items.append(
            dict(
                component=Component(service=target),
                category="unclassified",
                confidence="unknown",
                contract_ref=SourceRef(kind="case", id=assessment.case, revision=plan.case_sha256),
                expected="Execution produces an assessable trace.",
                actual="Execution evidence is unavailable.",
                difference_pattern="execution:evidence_unavailable",
            )
        )
    findings = []
    for item in items:
        finding = Finding.model_validate({**common, **item, "finding_id": "pending"})
        finding.finding_id = (
            "finding-" + fingerprint(finding.model_dump(mode="json", exclude={"finding_id"}))[:32]
        )
        findings.append(finding)
    return tuple(findings)


def render_findings(findings: tuple[Finding, ...]) -> str:
    """Transferable Markdown generated from credential-free owner evidence."""
    lines = ["# Evaluation Findings", ""]
    for group in group_findings(findings):
        first = group[0]
        lines += [
            f"## {first.difference_pattern}",
            "",
            f"Category: {first.category}; confidence: {first.confidence}.",
            "",
            f"Component: {first.component.service} / {first.component.layer or 'unknown'}.",
            "",
            f"Evaluation tier: {first.evaluation_tier or 'not assigned'}.",
            "",
            f"Contract: {first.contract_ref.kind}:{first.contract_ref.id} "
            f"@ {first.contract_ref.revision or 'unknown'}.",
            "",
            f"Expected: {first.expected}",
            "",
            f"Actual: {first.actual}",
            "",
        ]
        for item in group:
            divergence = item.first_divergent_stage or item.first_divergence_pending
            lines += [
                f"- Finding: {item.finding_id}; status: {item.status}; "
                f"run: {item.run_id or 'preflight'}; case: {item.case or 'none'}; "
                f"attempt: {item.attempt}; session: {item.reproduction.session_id or 'none'}; "
                f"evidence level: {item.reproduction.evidence_level or 'unknown'}.",
                f"- Impact: {item.impact}",
                f"- First divergence: {divergence}",
                f"- Owner: {item.owner_role}; next action: {item.next_action}",
            ]
            lines += [f"- Reproduction: {step}" for step in item.reproduction.steps]
            lines += [f"- Recovery: {criterion}" for criterion in item.recovery_criteria]
            lines += [f"- Dispute option: {option}" for option in item.dispute_options]
            if item.dispute_decision_owner is not None:
                lines += [f"- Dispute decision owner: {item.dispute_decision_owner}"]
            lines += [f"- Evidence: {ref.path} (sha256:{ref.sha256})" for ref in item.references()]
            lines += [""]
    if not findings:
        lines += [
            "No reportable differences were recorded; this does not certify unobserved stages.",
            "",
        ]
    return "\n".join(lines)
