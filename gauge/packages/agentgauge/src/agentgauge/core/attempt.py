"""One execution and one scoring pass, shared by suites and owner job coordinators."""

from __future__ import annotations

import asyncio
import inspect
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentgauge.contracts.target import Answerer, RunContext, UnansweredInteraction
from agentgauge.core.assessment import (
    AssessmentPlan,
    AttemptAssessment,
    CaseAssessmentPlan,
    CheckRecord,
    StageRecord,
    assess_axis,
)
from agentgauge.core.case import Case
from agentgauge.core.collection import EvidenceCapture, EvidenceCollector, collect_evidence
from agentgauge.core.context import (
    EvaluationContext,
    ObservationVerifier,
    RuntimeSnapshot,
    verify_context,
)
from agentgauge.core.evidence import (
    ArtifactRef,
    AttemptCommitter,
    AttemptReceipt,
    EvidenceBinding,
    ExecutionOrigin,
    StageAssessor,
)
from agentgauge.core.findings import Finding, assessment_findings, group_findings, render_findings
from agentgauge.core.tiers.assertions import run_l2_details
from agentgauge.core.tiers.invariants import run_l1_details
from agentgauge.core.trace import Chain, Trace

ContextCapture = Callable[[EvidenceCapture, Trace | None, Chain | None], Any]
OriginCapture = Callable[[EvidenceCapture, Trace, Chain | None], Any]


@dataclass
class AttemptResult:
    attempt: int
    session_id: str
    passed: bool
    l1_defects: list[str] = field(default_factory=list)
    l2_score: float = 0.0
    l2_results: list[dict[str, Any]] = field(default_factory=list)
    budget_alarms: list[str] = field(default_factory=list)
    trace_ref: str = ""
    error: str = ""
    assessment_ref: str = ""
    receipt_ref: str = ""
    committed: bool | None = None
    evidence_gaps: tuple[str, ...] = ()
    evaluation_errors: tuple[str, ...] = ()
    finding_refs: tuple[str, ...] = ()
    report_ref: str = ""


async def maybe_await(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


async def _stages(
    assessor: StageAssessor | None,
    trace: Trace,
    chain: Any,
    plan: CaseAssessmentPlan,
    collector: EvidenceCollector,
    binding: EvidenceBinding,
) -> tuple[tuple[StageRecord, ...], tuple[str, ...]]:
    errors: tuple[str, ...] = ()
    stages: tuple[StageRecord, ...] = ()
    if assessor is not None:
        try:
            stages = tuple(
                StageRecord.model_validate(value)
                for value in await maybe_await(
                    assessor.assess(
                        trace.model_copy(deep=True),
                        chain.model_copy(deep=True) if chain is not None else None,
                        plan.model_copy(deep=True),
                    )
                )
            )
            assess_axis(plan, "business", (), stages)
            for stage in stages:
                collector.validate_refs(
                    stage.input_refs + stage.output_refs + stage.evidence_refs, binding
                )
        except Exception:  # noqa: BLE001 - provider boundary; invalid evidence cannot be accepted
            stages, errors = (), ("STAGE_ASSESSMENT_ERROR",)
    observed = {stage.stage_id: stage for stage in stages}
    return tuple(
        observed.get(stage.stage_id)
        or StageRecord(
            stage_id=stage.stage_id,
            decision_owner=stage.decision_owner,
            status="unobserved",
        )
        for stage in plan.stages
    ), errors


async def run_attempt(
    target: Any,
    case: Case,
    ctx: RunContext,
    *,
    out_dir: Path,
    run_id: str,
    scope: str = "",
    case_plan: CaseAssessmentPlan | None = None,
    collector: EvidenceCollector | None = None,
    stage_assessor: StageAssessor | None = None,
    attempt_committer: AttemptCommitter | None = None,
    job_id: str | None = None,
    try_id: str | None = None,
    fence: int = 0,
    execution_origin: ExecutionOrigin | None = None,
    evaluation_context: EvaluationContext | None = None,
    context_capture: ContextCapture | None = None,
    observation_verifier: ObservationVerifier | None = None,
    origin_capture: OriginCapture | None = None,
) -> AttemptResult:
    """The caller owns scheduling, reset hooks, identity authorization and hard process limits."""
    if attempt_committer is not None and case_plan is None:
        raise ValueError("attempt commits require a frozen assessment plan")
    if ctx.case_id != case.case:
        raise ValueError("run context and case identity differ")
    if target.name != case.target:
        raise ValueError("case belongs to a different target")
    case = case.model_copy(deep=True)
    if case_plan is not None:
        case_plan = (
            AssessmentPlan(scope=scope, cases={case.case: case_plan})
            .freeze(
                [case],
                scope=scope,
            )
            .cases[case.case]
        )
    strict = case_plan is not None
    try_id = try_id or uuid.uuid4().hex
    binding = (
        EvidenceBinding(
            case=case.case, attempt=ctx.attempt, session_id=ctx.session_id, try_id=try_id
        )
        if strict
        else None
    )
    origin = (execution_origin or ExecutionOrigin()).model_copy(deep=True)
    if origin_capture is not None and (not strict or origin != ExecutionOrigin()):
        raise ValueError("late origin capture requires a strict attempt with no prior origin")
    collector = collector or EvidenceCollector(
        out_dir, scope=scope, run_id=run_id, target=target.name
    )
    collector.check_identity(out_dir, scope=scope, run_id=run_id, target=target.name)
    if context_capture is not None and not strict:
        raise ValueError("attempt context capture requires a frozen assessment plan")
    context = (evaluation_context or EvaluationContext()).model_copy(deep=True)
    context_errors: dict[str, str] = {}

    async def capture(phase: str, trace: Trace | None = None, chain: Chain | None = None):
        if context_capture is None:
            return
        # Never keep a caller's old snapshot when a fresh observation fails.
        setattr(context, phase, None)
        try:
            snapshot = RuntimeSnapshot.model_validate(
                await maybe_await(
                    context_capture(
                        EvidenceCapture(run_id, scope, phase, collector, binding),
                        trace.model_copy(deep=True) if trace is not None else None,
                        chain.model_copy(deep=True) if chain is not None else None,
                    )
                )
            ).model_copy(deep=True)
            for group in (snapshot.conditions, snapshot.subject, snapshot.evaluator):
                for observation in group.values():
                    ref = observation.evidence_ref
                    if ref is not None:
                        if not ref.path.startswith(f"context/{try_id}/{phase}/"):
                            raise ValueError("context belongs to a different attempt or phase")
                        collector.validate_refs((ref,), binding)
            setattr(context, phase, snapshot)
        except Exception:  # noqa: BLE001 - source payloads must not leak through errors
            context_errors[phase] = "CONTEXT_CAPTURE_ERROR"

    result = AttemptResult(attempt=ctx.attempt, session_id=ctx.session_id, passed=False)
    started_at, started = datetime.now(UTC), time.monotonic()
    receipt_args = dict(
        job_id=job_id,
        run_id=run_id,
        scope=scope,
        case=case.case,
        attempt=ctx.attempt,
        try_id=try_id,
        fence=fence,
        session_id=ctx.session_id,
        execution_origin=origin,
        started_at=started_at,
    )
    if strict:
        case_ref = collector.put_json(
            f"cases/{case.case}-{ctx.attempt}.json", case.model_dump(mode="json"),
            kind="plan", binding=binding,
        )
        # A stopped process can leave this physical try visible for owner reconciliation.
        running = AttemptReceipt(**receipt_args, state="RUNNING")
        path = out_dir / f"running-{try_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as stream:
            stream.write(running.model_dump_json())
    trace: Trace | None = None
    execution_error = ""
    await capture("before")
    try:
        trace = await asyncio.wait_for(
            target.run(case.model_copy(deep=True), ctx, Answerer(case.script.answers)),
            timeout=case.budget.max_wall_seconds * 2,
        )
        trace = Trace.model_validate(trace).model_copy(deep=True)
    except UnansweredInteraction as error:
        execution_error = "UNANSWERED_INTERACTION" if strict else str(error)
    except Exception as error:  # noqa: BLE001 - preserve legacy text only outside new protocol
        execution_error = "TARGET_EXECUTION_ERROR" if strict else f"{type(error).__name__}: {error}"

    refs: tuple[ArtifactRef, ...] = ()
    chain = None
    if trace is not None and strict:
        try:
            evidence = await collect_evidence(target, trace, collector, binding)
            refs, chain = (evidence.trace_ref,), evidence.chain
            result.evidence_gaps = evidence.gaps
            if evidence.chain_ref is not None:
                refs += (evidence.chain_ref,)
        except Exception:  # noqa: BLE001 - do not score a mismatched identity as this execution
            trace, execution_error = None, "TRACE_EVIDENCE_INVALID"
    await capture("after", trace, chain)
    if origin_capture is not None and trace is not None:
        try:
            observed_origin = ExecutionOrigin.model_validate(
                await maybe_await(origin_capture(
                    EvidenceCapture(run_id, scope, "after", collector, binding),
                    trace.model_copy(deep=True),
                    chain.model_copy(deep=True) if chain is not None else None,
                ))
            ).model_copy(deep=True)
            if observed_origin != ExecutionOrigin():
                ref = observed_origin.receipt_ref
                if ref is None or not ref.path.startswith(f"context/{try_id}/after/"):
                    raise ValueError("origin must reference this attempt's after capture")
                collector.validate_refs((ref,), binding)
                origin = observed_origin
                receipt_args["execution_origin"] = origin
        except Exception:  # noqa: BLE001 - an untrusted origin cannot certify a new execution
            result.evidence_gaps += ("ORIGIN_CAPTURE_ERROR",)
    if trace is not None:
        wall = time.monotonic() - started
        if wall > case.budget.max_wall_seconds:
            result.budget_alarms.append(f"墙钟 {wall:.0f}s > {case.budget.max_wall_seconds}s")
        if trace.timing.max_silence_ms / 1000 > case.budget.max_silence_seconds:
            result.budget_alarms.append(f"最大静默 {trace.timing.max_silence_ms / 1000:.1f}s")
        l1 = run_l1_details(trace, case.expect.L1, evidence_refs=refs[:1])
        l2 = run_l2_details(
            trace, case.expect.L2, evidence_refs=refs[:1],
            spec_evidence_ref=case_ref if strict else None,
        )
        checks = tuple(l1.records + l2.records)
        result.l1_defects, result.l2_results = l1.defects, [r.__dict__ for r in l2.results]
        result.l2_score, result.passed = l2.score, not l1.defects and l2.passed
        result.trace_ref = f"traces/{case.case}-{ctx.attempt}.json"
        if not strict:
            destination = out_dir / result.trace_ref
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(trace.model_dump_json(indent=1), encoding="utf-8")
    else:
        checks = ()
    result.error = execution_error
    if not strict:
        return result

    assert case_plan is not None and binding is not None
    assessor_errors: tuple[str, ...] = ()
    if stage_assessor is None and (factory := getattr(target, "stage_assessor", None)) is not None:
        try:
            stage_assessor = await maybe_await(factory())
        except Exception:  # noqa: BLE001 - setup failure is an evidence gap, not an agent defect
            assessor_errors = ("STAGE_ASSESSOR_UNAVAILABLE",)
    if trace is not None:
        stages, result.evaluation_errors = await _stages(
            stage_assessor,
            trace,
            chain,
            case_plan,
            collector,
            binding,
        )
    else:
        stages = tuple(
            StageRecord(
                stage_id=stage.stage_id, decision_owner=stage.decision_owner, status="unobserved"
            )
            for stage in case_plan.stages
        )
    result.evaluation_errors += assessor_errors
    recorded = {check.key for check in checks}
    checks += tuple(
        CheckRecord(
            tier=tier,
            name=name,
            status="unobserved",
            reason_code="EXECUTION_UNOBSERVED" if trace is None else "JUDGE_NOT_ASSEMBLED",
        )
        for tier in ("L1", "L2", "L3")
        for name in getattr(case_plan.required_checks, tier)
        if f"{tier}:{name}" not in recorded
    )
    business = assess_axis(case_plan, "business", checks, stages)
    harness = assess_axis(case_plan, "harness", checks, stages)
    assessment = AttemptAssessment(
        case=case.case,
        attempt=ctx.attempt,
        session_id=ctx.session_id,
        execution_origin=origin,
        checks=checks,
        stages=stages,
        business_acceptance=business.status,
        harness_correctness=harness.status,
        execution_status="error" if execution_error else "complete",
    )
    verification = verify_context(context, observation_verifier)
    context.verification = verification.status
    context_ref = collector.put_json(
        f"context/{case.case}-{ctx.attempt}.json",
        {
            "scope": scope,
            "run_id": run_id,
            "case": case.case,
            "attempt": ctx.attempt,
            "session_id": ctx.session_id,
            "evaluation_context": context.model_dump(mode="json"),
            "verification_reasons": verification.reasons,
            "capture_errors": context_errors,
        },
        kind="context",
        binding=binding,
    )
    findings = assessment_findings(
        assessment,
        case_plan,
        scope=scope,
        run_id=run_id,
        target=target.name,
        context_ref=context_ref,
        evidence_level=context.evidence_level,
    )
    if (provider := getattr(target, "findings", None)) is not None:
        try:
            owner_findings = tuple(
                Finding.model_validate(value)
                for value in await maybe_await(
                    provider(
                        trace.model_copy(deep=True) if trace is not None else None,
                        chain.model_copy(deep=True) if chain is not None else None,
                        assessment.model_copy(deep=True),
                        case_plan.model_copy(deep=True),
                        context_ref.model_copy(deep=True),
                        scope=scope,
                        run_id=run_id,
                        evidence_level=context.evidence_level,
                    )
                )
            )
            for finding in owner_findings:
                if (
                    finding.scope,
                    finding.run_id,
                    finding.case,
                    finding.attempt,
                    finding.reproduction.session_id,
                    finding.context_ref,
                ) != (
                    scope,
                    run_id,
                    case.case,
                    ctx.attempt,
                    ctx.session_id,
                    context_ref,
                ):
                    raise ValueError("owner finding belongs to another attempt")
                collector.validate_refs(finding.references(), binding)
            group_findings(findings + owner_findings)
            findings += owner_findings
        except Exception:  # noqa: BLE001 - provider cannot supply unbound cause evidence
            result.evaluation_errors += ("FINDING_PROVIDER_ERROR",)
    finding_refs = []
    for finding in findings:
        collector.validate_refs(finding.references(), binding)
        finding_refs.append(
            collector.put_json(
                f"findings/{finding.finding_id}.json",
                finding.model_dump(mode="json"),
                kind="finding",
                binding=binding,
            )
        )
    assessment.finding_ids = tuple(finding.finding_id for finding in findings)
    result.finding_refs = tuple(ref.path for ref in finding_refs)
    report_ref = collector.put_markdown(
        f"reports/{case.case}-{ctx.attempt}.md",
        render_findings(findings),
        binding=binding,
    )
    result.report_ref = report_ref.path
    required_stages = {stage.stage_id for stage in case_plan.stages if stage.required}
    incomplete = (
        any(check.status in {"error", "unobserved"} for check in checks)
        or any(
            stage.status == "unobserved" for stage in stages if stage.stage_id in required_stages
        )
        or result.evaluation_errors
        or business.status == "unassessed"
        or harness.status == "unassessed"
    )
    if incomplete and not result.error:
        result.error = "EVALUATION_INCOMPLETE"
    if result.error:
        result.passed = False
    if business.status != "passed" or harness.status != "passed":
        result.passed = False
    assessment_ref = collector.put_json(
        f"assessments/{case.case}-{ctx.attempt}.json",
        assessment.model_dump(mode="json"),
        kind="assessment",
        binding=binding,
    )
    result.assessment_ref = assessment_ref.path
    receipt = AttemptReceipt(
        **receipt_args,
        state="ERROR" if execution_error else "COMMITTED",
        ended_at=datetime.now(UTC),
        trace_ref=refs[0] if refs else None,
        assessment_ref=assessment_ref,
        artifact_refs=refs + (context_ref,) + tuple(finding_refs) + (report_ref,),
        reason_code=execution_error or None,
    )
    try:
        if attempt_committer is not None:
            await attempt_committer.commit(receipt.model_copy(deep=True))
        result.committed = True
    except Exception:  # noqa: BLE001 - an unconfirmed commit must not count as completed
        result.committed, result.passed = False, False
        result.error = "ATTEMPT_COMMIT_UNCONFIRMED"
        receipt = receipt.model_copy(update={"state": "ERROR", "reason_code": result.error})
    result.receipt_ref = collector.put_json(
        f"receipts/{case.case}-{ctx.attempt}.json",
        receipt.model_dump(mode="json"),
        kind="receipt",
        binding=binding,
    ).path
    collector.write_index()
    return result
