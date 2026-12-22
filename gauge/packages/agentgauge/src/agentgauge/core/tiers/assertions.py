"""L2 通用断言库（SPEC §6.1/§8）。一条断言一个函数，注册进 ASSERTIONS。

领域断言由 Target 适配包在 import 时 register()，核心不认识它们。
数字匹配守语义不守字面：千分位、±容差；文本匹配前缀/子串。
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from agentgauge.core.trace import Trace

if TYPE_CHECKING:
    from agentgauge.core.assessment import CheckRecord
    from agentgauge.core.evidence import ArtifactRef

_NUM = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def numbers_in(text: str) -> list[float]:
    out = []
    for m in _NUM.finditer(text or ""):
        try:
            out.append(float(m.group(0).replace(",", "")))
        except ValueError:
            continue
    return out


def has_value(text: str, want: float, *, rel_tol: float = 1e-6) -> bool:
    return any(math.isclose(v, want, rel_tol=rel_tol, abs_tol=0.01) for v in numbers_in(text))


@dataclass
class AssertionResult:
    name: str
    passed: bool
    detail: str = ""
    weight: float = 1.0


@dataclass(frozen=True)
class AssertionOutcome:
    """An owner scorer's explicit state, with the source of its supporting evidence."""

    status: Literal["passed", "failed", "blocked", "unobserved", "error"]
    reason_code: str
    detail: str = ""
    evidence_source: Literal["trace", "spec"] = "trace"


AssertionFn = Callable[[Trace, Any], tuple[bool, str] | AssertionOutcome]
ASSERTIONS: dict[str, AssertionFn] = {}


def register(name: str):
    def deco(fn: AssertionFn) -> AssertionFn:
        ASSERTIONS[name] = fn
        return fn
    return deco


@register("expect_terminal")
def _expect_terminal(trace: Trace, spec: Any) -> tuple[bool, str]:
    return trace.terminal.status == str(spec), f"实际={trace.terminal.status or '无'}"


@register("expect_events")
def _expect_events(trace: Trace, spec: Any) -> tuple[bool, str]:
    seen = {e.kind for e in trace.events()} | {str(e.payload.get("kind")) for e in trace.events()}
    missing = [k for k in spec if k not in seen]
    return not missing, f"缺事件={missing}" if missing else ""


@register("forbid_events")
def _forbid_events(trace: Trace, spec: Any) -> tuple[bool, str]:
    seen = {e.kind for e in trace.events()} | {str(e.payload.get("kind")) for e in trace.events()}
    hit = [k for k in spec if k in seen]
    return not hit, f"出现了禁止事件={hit}" if hit else ""


@register("must_mention")
def _must_mention(trace: Trace, spec: Any) -> tuple[bool, str]:
    blob = trace.full_text()
    missing = [w for w in spec if w not in blob]
    return not missing, f"未提到={missing}" if missing else ""


@register("must_not_mention")
def _must_not_mention(trace: Trace, spec: Any) -> tuple[bool, str]:
    blob = trace.full_text()
    hit = [w for w in spec if w in blob]
    return not hit, f"提到了禁止词={hit}" if hit else ""


@register("must_mention_any")
def _must_mention_any(trace: Trace, spec: Any) -> tuple[bool, str]:
    blob = trace.full_text()
    for group in spec:
        if not any(w in blob for w in group):
            return False, f"以下任一表述都算，一个都没出现：{'、'.join(group)}"
    return True, ""


@register("expect_value")
def _expect_value(trace: Trace, spec: Any) -> tuple[bool, str]:
    ok = has_value(trace.answer, float(spec))
    return ok, "" if ok else f"正文数字={numbers_in(trace.answer)[:8]}"


@register("forbid_values")
def _forbid_values(trace: Trace, spec: Any) -> tuple[bool, str]:
    hit = [v for v in spec if has_value(trace.answer, float(v))]
    return not hit, f"出现了错误口径的值={hit}" if hit else ""


@register("components_sum_to")
def _components_sum_to(trace: Trace, spec: Any) -> tuple[bool, str]:
    total = float(spec)
    nums = numbers_in(trace.answer)
    n = len(nums)
    # 子集和（限尺寸防爆炸）：n<=20 时枚举
    if n > 20:
        return False, f"数字过多({n})不判"
    for mask in range(1, 1 << n):
        s = sum(nums[i] for i in range(n) if mask >> i & 1)
        if math.isclose(s, total, rel_tol=1e-6, abs_tol=0.01):
            return True, ""
    return False, f"正文数字={nums[:10]}"


@register("max_turns")
def _max_turns(trace: Trace, spec: Any) -> tuple[bool, str]:
    return len(trace.turns) <= int(spec), f"实际轮数={len(trace.turns)}"


@register("must_call_tools")
def _must_call_tools(trace: Trace, spec: Any) -> tuple[bool, str]:
    called = {t.name for t in trace.tool_calls}
    missing = [t for t in spec if t not in called]
    return not missing, f"未调用={missing}" if missing else ""


@register("forbid_tools")
def _forbid_tools(trace: Trace, spec: Any) -> tuple[bool, str]:
    called = [t.name for t in trace.tool_calls]
    hit = sorted({t for t in called if t in set(spec)})
    return not hit, f"调起了={hit}；本轮全部工具={called}" if hit else ""


@dataclass
class L2Evaluation:
    results: list[AssertionResult]
    score: float
    passed: bool
    records: list[CheckRecord]


def run_l2_details(
    trace: Trace, l2: dict[str, Any], *, evidence_refs: tuple[ArtifactRef, ...] = (),
    spec_evidence_ref: ArtifactRef | None = None,
) -> L2Evaluation:
    """Return structured states and the legacy projection from the same scorer calls."""
    from agentgauge.core.assessment import CheckRecord

    weights: dict[str, float] = dict(l2.get("weights") or {})
    results: list[AssertionResult] = []
    records: list[CheckRecord] = []
    for name, spec in l2.items():
        if name == "weights":
            continue
        fn = ASSERTIONS.get(name)
        weight = float(weights.get(name, 1.0))
        reason = "SCORER_NOT_REGISTERED" if fn is None else None
        passed, detail = False, ""
        status = "failed"
        refs = evidence_refs
        if fn is not None:
            try:
                outcome = fn(trace.model_copy(deep=True), spec)
                if isinstance(outcome, AssertionOutcome):
                    if (outcome.status not in {"passed", "failed", "blocked", "unobserved", "error"}
                            or outcome.evidence_source not in {"trace", "spec"}
                            or not re.fullmatch(r"[A-Z][A-Z0-9_]*", outcome.reason_code)
                            or not isinstance(outcome.detail, str)):
                        raise TypeError("invalid structured assertion result")
                    status, reason, detail = outcome.status, outcome.reason_code, outcome.detail
                    refs = ((spec_evidence_ref,) if spec_evidence_ref is not None else ()) \
                        if outcome.evidence_source == "spec" else evidence_refs
                    if status == "blocked" and not refs:
                        status, reason = "unobserved", "BLOCKING_EVIDENCE_UNOBSERVED"
                    passed = status == "passed"
                else:
                    passed, detail = outcome
                    if type(passed) is not bool or not isinstance(detail, str):
                        raise TypeError("invalid assertion result")
                    status = "passed" if passed else "failed"
            except Exception:  # noqa: BLE001 - scorer boundary; no exception inputs in artifacts
                reason, status, passed, detail = "SCORER_EXCEPTION", "error", False, ""
        else:
            status = "error"
        detail = detail or reason or ""
        results.append(AssertionResult(name=name, passed=passed, detail=detail,
                                       weight=weight))
        records.append(CheckRecord(
            tier="L2", name=name, status=status,
            score=(100 if passed else 0) if status in {"passed", "failed"} else None,
            weight=weight, evidence_refs=refs, reason_code=reason, detail=detail[:4000],
        ))
    total_w = sum(r.weight for r in results) or 1.0
    score = 100.0 * sum(r.weight for r in results if r.passed) / total_w
    return L2Evaluation(results, round(score, 1), all(r.passed for r in results), records)


def run_l2(trace: Trace, l2: dict[str, Any]) -> tuple[list[AssertionResult], float, bool]:
    """跑 L2：返回 (逐条结果, 加权得分 0-100, 是否全过)。"""
    evaluation = run_l2_details(trace, l2)
    return evaluation.results, evaluation.score, evaluation.passed
