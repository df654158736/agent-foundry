"""跑法（SPEC §6.5/§9）：并发、runs/pass_if、预算报警、serial/reset、会话命名、落盘。"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agentgauge.contracts.target import RunContext
from agentgauge.core.assessment import AssessmentPlan, AttemptAssessment
from agentgauge.core.attempt import AttemptResult, maybe_await, run_attempt
from agentgauge.core.case import Case
from agentgauge.core.collection import EvidenceCapture, EvidenceCollector
from agentgauge.core.context import (
    ContextProvider,
    EvaluationContext,
    ObservationVerifier,
    RuntimeSnapshot,
    verify_context,
)
from agentgauge.core.evidence import AttemptCommitter, EvidenceBinding
from agentgauge.core.experiment import build_manifest
from agentgauge.core.statistics import assessment_statistics
from agentgauge.core.verdict import Verdict, prejudge


@dataclass
class CaseResult:
    case: str
    name: str
    passed: bool
    deterministic: bool
    attempts: list[AttemptResult] = field(default_factory=list)
    verdict: Verdict | None = None
    #: 「k/n」——通过次数 / 尝试次数。单次运行的红绿受 8～14% 的系统噪声支配，
    #: 架构级判断必须看多次运行的通过率，而不是一次的 PASS/FAIL（2026-09-08 两臂 53 题实证）。
    pass_rate: str = ""
    #: stable_pass（全过）/ flaky（有过有不过）/ stable_fail（全不过）。
    stability: str = ""

    @property
    def mean_score(self) -> float:
        scores = [a.l2_score for a in self.attempts]
        return round(sum(scores) / len(scores), 1) if scores else 0.0


@dataclass
class RunResult:
    run_id: str
    target: str
    target_version: str
    agentgauge_version: str
    started_at: float
    cases: list[CaseResult] = field(default_factory=list)
    assessment_summary: dict[str, Any] | None = None

    def summary(self) -> dict[str, Any]:
        det = [c for c in self.cases if c.deterministic]
        prob = [c for c in self.cases if not c.deterministic]
        result = {
            "pass_total": f"{sum(c.passed for c in self.cases)}/{len(self.cases)}",
            "deterministic": f"{sum(c.passed for c in det)}/{len(det)}",
            "probabilistic": f"{sum(c.passed for c in prob)}/{len(prob)}",
            "l1_violations": sum(bool(a.l1_defects) for c in self.cases for a in c.attempts),
            "stability": {
                k: sum(1 for c in self.cases if c.stability == k)
                for k in ("stable_pass", "flaky", "stable_fail")
            },
        }
        if self.assessment_summary is not None:
            result["assessment"] = self.assessment_summary
        return result


async def run_suite(
    target: Any,
    cases: list[Case],
    *,
    runs_dir: Path,
    concurrency: int = 4,
    target_config: dict[str, Any] | None = None,
    runs_override: int | None = None,
    pass_if_override: str | None = None,
    assessment_plan: AssessmentPlan | None = None,
    execution_mode: str | None = None,
    evidence_level: str | None = None,
    attempt_committer: AttemptCommitter | None = None,
    observation_verifier: ObservationVerifier | None = None,
) -> RunResult:
    from agentgauge import __version__

    manifest = build_manifest(cases, concurrency=concurrency, runs_override=runs_override,
                              pass_if_override=pass_if_override)
    cases = [case.model_copy(deep=True) for case in cases]
    plan = assessment_plan.freeze(cases, scope=manifest.scope) if assessment_plan else None
    if attempt_committer is not None and plan is None:
        raise ValueError("attempt commits require an assessment plan")
    enhanced = plan is not None or execution_mode is not None or evidence_level is not None
    context = (EvaluationContext(mode=execution_mode, evidence_level=evidence_level)
               if enhanced else None)
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    out_dir = runs_dir / run_id
    (out_dir / "traces").mkdir(parents=True, exist_ok=True)
    preflight = getattr(target, "preflight", None)
    if preflight is not None:
        reason = await maybe_await(preflight())
        if reason:
            raise EnvironmentNotReady(reason)

    result = RunResult(
        run_id=run_id, target=target.name,
        target_version=str(getattr(target, "version", lambda: "")() or ""),
        agentgauge_version=__version__, started_at=time.time(),
    )
    collector = EvidenceCollector(out_dir, scope=manifest.scope, run_id=run_id, target=target.name)
    context_errors: dict[str, str] = {}
    assessor = None
    if plan is not None:
        collector.put_json("assessment-plan.json", plan.model_dump(mode="json"), kind="plan")
        provider = getattr(target, "stage_assessor", None)
        if provider is not None:
            try:
                assessor = await maybe_await(provider())
            except Exception:  # noqa: BLE001 - provider setup errors remain visible
                context_errors["stage_assessor"] = "STAGE_ASSESSOR_UNAVAILABLE"
    if context is not None and result.target_version:
        context.provider = ContextProvider(name=target.name, version=result.target_version)

    async def capture(phase: str) -> None:
        hook = getattr(target, "evaluation_context", None)
        if context is None or hook is None:
            return
        try:
            snapshot = await maybe_await(hook(EvidenceCapture(run_id, manifest.scope,
                                                              phase, collector)))
            if snapshot is not None:
                snapshot = RuntimeSnapshot.model_validate(snapshot).model_copy(deep=True)
                for group in (snapshot.conditions, snapshot.subject, snapshot.evaluator):
                    for observation in group.values():
                        ref = observation.evidence_ref
                        if ref is not None:
                            if not ref.path.startswith(f"context/{phase}/"):
                                raise ValueError("context evidence belongs to a different capture")
                            collector.validate_refs((ref,), EvidenceBinding())
            setattr(context, phase, snapshot)
        except Exception:  # noqa: BLE001 - context hook failure cannot become a verified snapshot
            context_errors[phase] = "CONTEXT_CAPTURE_ERROR"

    await capture("before")
    sem = asyncio.Semaphore(max(1, concurrency))
    serial_lock = asyncio.Lock()
    fixtures = (getattr(target, "fixtures", None) or dict)()

    async def one_case(case: Case) -> CaseResult:
        cr = CaseResult(case=case.case, name=case.name, passed=False,
                        deterministic=case.run.deterministic)
        policy = manifest.execution[case.case]
        n_runs, required_passes = policy.runs, policy.required_passes
        for attempt in range(1, n_runs + 1):
            if case.env.reset:
                hook = fixtures.get(case.env.reset)
                if hook is None:
                    cr.attempts.append(AttemptResult(
                        attempt=attempt, session_id="", passed=False,
                        error=f"env.reset 钩子 {case.env.reset!r} 不存在",
                    ))
                    continue
                try:
                    await maybe_await(hook())
                except Exception:  # noqa: BLE001 - reset failures are not agent failures
                    cr.attempts.append(AttemptResult(
                        attempt=attempt, session_id="", passed=False, error="ENV_RESET_ERROR",
                    ))
                    continue
            label = case.case[:80] if plan is not None else case.case
            session_id = f"eval-{label}-{uuid.uuid4().hex[:8]}"
            ctx = RunContext(session_id=session_id, case_id=case.case, attempt=attempt,
                             config=dict(target_config or {}))
            cr.attempts.append(await run_attempt(
                target, case, ctx, out_dir=out_dir, run_id=run_id, scope=manifest.scope,
                case_plan=plan.cases[case.case] if plan else None, collector=collector,
                stage_assessor=assessor, attempt_committer=attempt_committer,
                evaluation_context=context,
            ))
        passes = [a.passed for a in cr.attempts]
        cr.passed = sum(passes) >= required_passes
        cr.pass_rate = f"{sum(passes)}/{len(passes)}"
        cr.stability = (
            "stable_pass" if passes and all(passes)
            else "stable_fail" if not any(passes)
            else "flaky"
        )
        if not cr.passed or not all(passes):
            cr.verdict = prejudge(passes, cr.deterministic)
        return cr

    async def guarded(case: Case) -> CaseResult:
        if case.env.serial:
            async with serial_lock:
                return await one_case(case)
        async with sem:
            return await one_case(case)

    result.cases = list(await asyncio.gather(*(guarded(c) for c in cases)))
    await capture("after")
    verification = verify_context(context, observation_verifier) if context is not None else None
    if context is not None:
        context.verification = verification.status
    if plan is not None:
        result.assessment_summary = assessment_statistics(
            {key: policy.runs for key, policy in manifest.execution.items()},
            [AttemptAssessment.model_validate_json((out_dir / attempt.assessment_ref).read_bytes())
             for case_result in result.cases for attempt in case_result.attempts
             if attempt.assessment_ref],
            mode=execution_mode,
        )
    tags_by_case = {c.case: c.tags for c in cases}
    payload = {
        "run_id": result.run_id, "target": result.target,
        "target_version": result.target_version,
        "agentgauge_version": result.agentgauge_version,
        "manifest": manifest.model_dump(mode="json"),
        "started_at": result.started_at, "summary": result.summary(),
        "cases": [
            {
                "case": c.case, "name": c.name, "passed": c.passed,
                "tags": list(tags_by_case.get(c.case, ())),
                "deterministic": c.deterministic, "mean_score": c.mean_score,
                "pass_rate": c.pass_rate, "stability": c.stability,
                "verdict": c.verdict.model_dump() if c.verdict else None,
                "attempts": [a.__dict__ for a in c.attempts],
            }
            for c in result.cases
        ],
    }
    if context is not None:
        payload["evaluation_context"] = context.model_dump(mode="json")
        payload["context_capture_errors"] = context_errors
        payload["context_verification_reasons"] = verification.reasons
        payload["evidence_index_ref"] = collector.write_index().model_dump(mode="json")
        payload["summary"]["committed_attempts"] = sum(
            attempt.committed is True for case in result.cases for attempt in case.attempts
        )
    (out_dir / "run.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                                      encoding="utf-8")
    return result


class EnvironmentNotReady(Exception):
    """preflight 判环境未就绪：整轮跳过，不判负。"""
