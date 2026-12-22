"""Frozen stage/check plans and independent business and harness conclusions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import Field, field_validator, model_validator

from agentgauge.core.case import Case
from agentgauge.core.evidence import (
    ArtifactRef,
    ContractModel,
    ExecutionOrigin,
    Identifier,
    Nonempty,
    SourceRef,
    scope_path,
)
from agentgauge.core.experiment import Digest, Weight, fingerprint

AcceptanceStatus = Literal["passed", "failed", "blocked", "unassessed"]
ExecutionStatus = Literal["complete", "blocked", "error", "partial"]
CheckStatus = Literal["passed", "failed", "blocked", "unobserved", "error", "not_applicable"]


def unique(values: tuple[str, ...]) -> tuple[str, ...]:
    if len(values) != len(set(values)):
        raise ValueError("duplicate entries are forbidden")
    return values


class RequiredChecks(ContractModel):
    L1: tuple[Nonempty, ...] = ()
    L2: tuple[Nonempty, ...] = ()
    L3: tuple[Nonempty, ...] = ()

    _unique = field_validator("L1", "L2", "L3")(unique)

    def keys(self) -> set[str]:
        return {f"{tier}:{name}" for tier in ("L1", "L2", "L3") for name in getattr(self, tier)}


class AcceptanceAxes(ContractModel):
    business: tuple[Nonempty, ...] = ()
    harness: tuple[Nonempty, ...] = ()

    _unique = field_validator("business", "harness")(unique)


class StageExpectation(ContractModel):
    stage_id: Identifier
    contract_ref: SourceRef
    decision_owner: Nonempty
    input_constraints: tuple[Nonempty, ...] = ()
    allowed_paths: tuple[tuple[Nonempty, ...], ...] = ()
    required_outputs: tuple[Nonempty, ...] = ()
    forbidden_behaviors: tuple[Nonempty, ...] = ()
    required_evidence: tuple[Nonempty, ...] = ()
    required: bool = Field(default=True, strict=True)


class CaseAssessmentPlan(ContractModel):
    case_sha256: Digest
    stages: tuple[StageExpectation, ...] = ()
    required_checks: RequiredChecks
    acceptance_axes: AcceptanceAxes
    judges: tuple[SourceRef, ...] = ()

    @model_validator(mode="after")
    def references_exist(self) -> CaseAssessmentPlan:
        ids = tuple(stage.stage_id for stage in self.stages)
        unique(ids)
        keys = self.required_checks.keys() | {f"stage:{stage_id}" for stage_id in ids}
        if (set(self.acceptance_axes.business) | set(self.acceptance_axes.harness)) - keys:
            raise ValueError("acceptance axes refer to undeclared checks or stages")
        if self.required_checks.L3 and (
            not self.judges or any(judge.revision is None for judge in self.judges)
        ):
            raise ValueError("required L3 checks need versioned judge references")
        return self


class AssessmentPlan(ContractModel):
    schema_version: Literal[1] = 1
    scope: str
    cases: dict[Identifier, CaseAssessmentPlan] = Field(min_length=1)

    _scope = field_validator("scope")(scope_path)

    def freeze(self, cases: list[Case], *, scope: str) -> AssessmentPlan:
        """Check the complete selection before executing anything; never shrink the plan."""
        if self.scope != scope_path(scope):
            raise ValueError("assessment plan scope differs from the run")
        if len({case.case for case in cases}) != len(cases):
            raise ValueError("duplicate case IDs")
        if set(self.cases) != {case.case for case in cases}:
            raise ValueError("assessment plan must cover the selected cases exactly")
        frozen = self.model_copy(deep=True)
        for case in cases:
            plan = frozen.cases[case.case]
            if plan.case_sha256 != fingerprint(case.model_dump(mode="json")):
                raise ValueError(f"case fingerprint differs: {case.case}")
            expected = {
                "L1": {key for key, value in case.expect.L1.items() if value is not False},
                "L2": set(case.expect.L2) - {"weights"},
                "L3": set(case.expect.L3),
            }
            for tier, names in expected.items():
                if set(getattr(plan.required_checks, tier)) != names:
                    raise ValueError(f"{case.case}: {tier} differs from the loaded case")
        return frozen


class CheckRecord(ContractModel):
    tier: Literal["L1", "L2", "L3"]
    name: Nonempty
    status: CheckStatus
    score: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    weight: Weight = 1.0
    evidence_refs: tuple[ArtifactRef, ...] = ()
    reason_code: Nonempty | None = None
    detail: str = Field(default="", max_length=4000)

    @model_validator(mode="after")
    def status_facts(self) -> CheckRecord:
        if self.status not in {"passed", "failed"} and self.score is not None:
            raise ValueError("unassessed checks cannot have an effective score")
        if self.status == "blocked" and (not self.evidence_refs or not self.reason_code):
            raise ValueError("blocked checks need a reason and direct dependency evidence")
        if self.status == "error" and not self.reason_code:
            raise ValueError("scorer errors require a safe reason code")
        return self

    @property
    def key(self) -> str:
        return f"{self.tier}:{self.name}"


class StageRecord(ContractModel):
    stage_id: Identifier
    observed_component: Nonempty | None = None
    decision_owner: Nonempty
    status: Literal["matched", "violated", "unobserved", "blocked"]
    input_refs: tuple[ArtifactRef, ...] = ()
    output_refs: tuple[ArtifactRef, ...] = ()
    constraint_results: dict[str, CheckStatus] = Field(default_factory=dict)
    evidence_refs: tuple[ArtifactRef, ...] = ()
    reason_code: Nonempty | None = None

    @model_validator(mode="after")
    def observed_facts(self) -> StageRecord:
        if self.status in {"matched", "violated", "blocked"} and not (
            self.input_refs or self.output_refs or self.evidence_refs
        ):
            raise ValueError("observed stages require evidence")
        if self.status == "matched" and any(
            result != "passed" for result in self.constraint_results.values()
        ):
            raise ValueError("matched stages cannot contain unresolved or violated constraints")
        return self


class AttemptAssessment(ContractModel):
    schema_version: Literal[1] = 1
    case: Identifier
    attempt: int = Field(ge=1, strict=True)
    session_id: Identifier
    execution_origin: ExecutionOrigin
    checks: tuple[CheckRecord, ...] = ()
    stages: tuple[StageRecord, ...] = ()
    business_acceptance: AcceptanceStatus
    harness_correctness: AcceptanceStatus
    execution_status: ExecutionStatus
    finding_ids: tuple[Identifier, ...] = ()

    @model_validator(mode="after")
    def unique_records(self) -> AttemptAssessment:
        unique(tuple(check.key for check in self.checks))
        unique(tuple(stage.stage_id for stage in self.stages))
        unique(self.finding_ids)
        return self


@dataclass(frozen=True)
class AxisAssessment:
    status: AcceptanceStatus
    reasons: tuple[str, ...]


def assess_axis(
    plan: CaseAssessmentPlan, axis: Literal["business", "harness"],
    checks: tuple[CheckRecord, ...], stages: tuple[StageRecord, ...],
) -> AxisAssessment:
    """Missing observations remain unassessed; a proven violation takes precedence."""
    unique(tuple(check.key for check in checks))
    unique(tuple(stage.stage_id for stage in stages))
    required = plan.required_checks.keys()
    declared_stages = {stage.stage_id for stage in plan.stages}
    if {check.key for check in checks} - required:
        raise ValueError("check records do not match the frozen plan")
    if {stage.stage_id for stage in stages} - declared_stages:
        raise ValueError("stage records do not match the frozen plan")
    owners = {stage.stage_id: stage.decision_owner for stage in plan.stages}
    if any(stage.decision_owner != owners[stage.stage_id] for stage in stages):
        raise ValueError("stage decision owners differ from the frozen plan")
    if any(check.status == "not_applicable" for check in checks if check.key in required):
        raise ValueError("required checks cannot be not_applicable")
    required |= {f"stage:{stage.stage_id}" for stage in plan.stages if stage.required}
    selected = set(getattr(plan.acceptance_axes, axis)) & required
    records = {check.key: check.status for check in checks}
    records.update({f"stage:{stage.stage_id}": stage.status for stage in stages})
    if not selected:
        return AxisAssessment("unassessed", ("EMPTY_ACCEPTANCE_AXIS",))
    values = {key: records.get(key, "unobserved") for key in sorted(selected)}
    reasons = tuple(f"{key}:{status}" for key, status in values.items()
                    if status not in {"passed", "matched"})
    statuses = set(values.values())
    if statuses & {"failed", "violated"}:
        return AxisAssessment("failed", reasons)
    if statuses & {"unobserved", "error", "not_applicable"}:
        return AxisAssessment("unassessed", reasons)
    if "blocked" in statuses:
        return AxisAssessment("blocked", reasons)
    return AxisAssessment("passed", ())


def validate_assessment(plan: CaseAssessmentPlan, assessment: AttemptAssessment) -> None:
    """Reject asserted conclusions that disagree with the frozen checks and observations."""
    business = assess_axis(plan, "business", assessment.checks, assessment.stages)
    harness = assess_axis(plan, "harness", assessment.checks, assessment.stages)
    if (assessment.business_acceptance, assessment.harness_correctness) != (
        business.status, harness.status,
    ):
        raise ValueError("assessment conclusions differ from the observed records")
