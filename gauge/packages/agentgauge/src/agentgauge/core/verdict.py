"""失败归因（SPEC §6.4）：env / gold / capability / flaky / unclassified + 三类规律。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

VerdictKind = Literal["env", "gold", "capability", "flaky", "unclassified"]
ReasonClass = Literal["wording", "extra_hop", "decision", ""]


class Verdict(BaseModel):
    kind: VerdictKind = "unclassified"
    reason_class: ReasonClass = ""       # 109G §13.6：改教材 / 服务端签发 / 必须有门
    note: str = ""
    decided_by: Literal["rule", "human", ""] = ""


def prejudge(attempt_passes: list[bool], deterministic: bool) -> Verdict | None:
    """规则预判。只对确定性题（未声明 runs/pass_if）预判 flaky——概率题的时红时绿是声明过的行为。"""
    if all(attempt_passes):
        return None
    if deterministic and len(attempt_passes) > 1 and any(attempt_passes):
        return Verdict(kind="flaky", decided_by="rule", note="确定性题时红时绿")
    return Verdict(kind="unclassified", decided_by="rule")
