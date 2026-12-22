"""统一轨迹模型（SPEC §6.2/§6.3）：Trace 是唯一中间语言。

断言、裁判、指标只看 Trace/Chain，不看被测系统的原始事件——这是"核心不定制"的
机械保证。领域信息放不进标准字段时走 ``kind="raw"`` 事件通道（领域断言可读，
通用断言不许）。字段命名尽量对齐 OpenTelemetry GenAI 语义约定，便于导出。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

EventKind = Literal[
    "message", "tool_call", "tool_result", "interaction", "interaction_answer",
    "artifact", "terminal", "metric", "raw",
]


class TraceEvent(BaseModel):
    ts: float
    kind: EventKind
    payload: dict[str, Any] = Field(default_factory=dict)


class ToolCall(BaseModel):
    name: str
    args: dict[str, Any] = Field(default_factory=dict)
    status: str = ""
    code: str = ""
    latency_ms: int = 0
    evidence_ids: tuple[str, ...] = ()


class InteractionOption(BaseModel):
    id: str
    label: str = ""
    #: Target 负责从被测系统的「AI 推荐」标注映射；`{recommended}` 应答模板依赖它
    recommended: bool = False


class Interaction(BaseModel):
    kind: str                      # Target 词汇表里的卡型/交互键
    id: str
    prompt: str = ""
    options: tuple[InteractionOption, ...] = ()
    answered_with: str = ""


class Terminal(BaseModel):
    status: str = ""
    code: str = ""
    message: str = ""


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    llm_calls: int = 0


class Timing(BaseModel):
    wall_ms: int = 0
    max_silence_ms: int = 0


class Turn(BaseModel):
    index: int
    prompt: str = ""
    events: tuple[TraceEvent, ...] = ()


class Trace(BaseModel):
    """一次运行的线上轨迹。tool_calls/interactions 等是 turns[].events 的派生索引。"""

    session_id: str
    target: str
    case: str
    attempt: int = 1
    started_at: float = 0.0
    ended_at: float = 0.0
    turns: tuple[Turn, ...] = ()
    tool_calls: tuple[ToolCall, ...] = ()
    interactions: tuple[Interaction, ...] = ()
    artifacts: tuple[dict[str, Any], ...] = ()
    terminal: Terminal = Field(default_factory=Terminal)
    answer: str = ""
    usage: Usage = Field(default_factory=Usage)
    timing: Timing = Field(default_factory=Timing)

    def events(self) -> list[TraceEvent]:
        return [e for t in self.turns for e in t.events]

    def full_text(self) -> str:
        """answer + 全部事件文本（must_mention 类断言的默认观察面）。"""
        parts = [self.answer]
        for e in self.events():
            parts.append(str(e.payload))
        return "\n".join(parts)


class ChainCoverage(BaseModel):
    llm_calls: bool = False
    tool_io: bool = False
    middleware_tools: bool = False
    sse_events: bool = False
    server_issued: bool = False


class Chain(BaseModel):
    """服务端全链原文（可选，Target.fetch_chain 提供）。"""

    session_id: str
    coverage: ChainCoverage = Field(default_factory=ChainCoverage)
    llm_calls: tuple[dict[str, Any], ...] = ()
    tool_io: tuple[dict[str, Any], ...] = ()
    server_issued: tuple[dict[str, Any], ...] = ()
