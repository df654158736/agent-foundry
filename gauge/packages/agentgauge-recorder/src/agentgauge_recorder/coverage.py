"""观测面自报（SPEC-EVAL-001 §7A.3）：哪些通道有埋点、哪些没有。

"看不到"必须显式区别于"没发生"——评测报告与 debug skill 据此提示
"此通道无埋点"，防止把观测缺口误读成行为缺口（方法论：观测面完整性）。
通道在接入方完成对应挂载时打开；默认全 False。
"""

from __future__ import annotations

from pydantic import BaseModel


class Coverage(BaseModel):
    """各观测通道是否有埋点。"""

    llm_calls: bool = False        # attach(model) 后为 True
    tool_io: bool = False          # attach_all(tools) 后为 True（仅业务工具）
    middleware_tools: bool = False  # 框架中间件工具（如 write_todos）通常不可 attach
    sse_events: bool = False       # record_sse_event 接入后为 True
    flow_steps: bool = False       # record_flow_step 接入后为 True


_coverage = Coverage()


def declare(**channels: bool) -> Coverage:
    """接入方声明已挂载的通道（幂等，只开不关）。"""
    global _coverage
    _coverage = _coverage.model_copy(update={k: v for k, v in channels.items() if v})
    return _coverage


def current() -> Coverage:
    return _coverage
