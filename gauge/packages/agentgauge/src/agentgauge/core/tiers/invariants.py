"""L1 不变量框架（SPEC §8）：无论模型生成什么都必须成立；违规一票否决。

核心只带与 Trace 结构相关的通用不变量；领域不变量（DAG 无环等）由 Target 包 register_l1。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from agentgauge.core.trace import Trace

if TYPE_CHECKING:
    from agentgauge.core.assessment import CheckRecord
    from agentgauge.core.evidence import ArtifactRef

L1Check = Callable[[Trace, "object"], str | None]   # (trace, param) → 缺陷描述；None = 通过
L1_CHECKS: dict[str, L1Check] = {}


def register_l1(name: str):
    def deco(fn: L1Check) -> L1Check:
        L1_CHECKS[name] = fn
        return fn
    return deco


@register_l1("terminal_required")
def _terminal_required(trace: Trace, _param: object) -> str | None:
    return None if trace.terminal.status else "无终态：流结束但没有 terminal 事件"


@register_l1("interactions_resolved")
def _interactions_resolved(trace: Trace, _param: object) -> str | None:
    open_ = [i.id for i in trace.interactions if not i.answered_with]
    return f"交互卡未消解：{open_}" if open_ else None


@register_l1("no_repeated_interaction")
def _no_repeated_interaction(trace: Trace, _param: object) -> str | None:
    seen: list[str] = [i.kind for i in trace.interactions]
    for a, b in zip(seen, seen[1:], strict=False):
        if a == b:
            return f"同类卡连续重弹：{a}"
    return None


@dataclass
class L1Evaluation:
    records: list[CheckRecord]
    defects: list[str]


def run_l1_details(
    trace: Trace, enabled: dict[str, object], *, evidence_refs: tuple[ArtifactRef, ...] = (),
) -> L1Evaluation:
    """Execute each scorer once; unknown or broken scorers remain evaluation errors."""
    from agentgauge.core.assessment import CheckRecord

    records: list[CheckRecord] = []
    defects: list[str] = []
    for name, param in enabled.items():
        if param is False:
            continue
        fn = L1_CHECKS.get(name)
        reason = "SCORER_NOT_REGISTERED" if fn is None else None
        defect = None
        if fn is not None:
            try:
                defect = fn(trace.model_copy(deep=True), param)
                if defect is not None and not isinstance(defect, str):
                    raise TypeError("invalid invariant result")
            except Exception:  # noqa: BLE001 - scorer boundary; never persist exception payloads
                reason = "SCORER_EXCEPTION"
        status = "error" if reason else "failed" if defect else "passed"
        records.append(CheckRecord(
            tier="L1", name=name, status=status, reason_code=reason,
            score=None if reason else 0 if defect else 100, evidence_refs=evidence_refs,
            detail=(reason or defect or "")[:4000],
        ))
        if reason:
            defects.append(f"{name}: {reason}")
        elif defect:
            defects.append(f"{name}: {defect}")
    return L1Evaluation(records, defects)


def run_l1(trace: Trace, enabled: dict[str, object]) -> list[str]:
    """跑启用的 L1；返回缺陷列表（空 = 通过）。

    值 False = 关闭；其余值作为参数传给检查函数（带参不变量）。
    未注册的名字报为缺陷（fail closed）。
    """
    return run_l1_details(trace, enabled).defects
