"""假 Target：核心测试的唯一被测系统（守卫：核心测试不起任何真实服务）。

行为可脚本化：按 case.case 前缀决定产出什么样的 Trace，覆盖
通过 / 数值断言 / 交互卡应答 / 未覆盖卡型 / 概率行为 / 串行副作用。
"""

from __future__ import annotations

import time

from agentgauge.contracts.target import Answerer, RunContext, Vocab
from agentgauge.core.trace import (
    Chain,
    ChainCoverage,
    Interaction,
    InteractionOption,
    Terminal,
    Timing,
    ToolCall,
    Trace,
    TraceEvent,
    Turn,
)


class FakeTarget:
    name = "fake"

    def __init__(self) -> None:
        self.flaky_state: dict[str, int] = {}
        self.reset_calls = 0

    def version(self) -> str:
        return "fake-1"

    def vocab(self) -> Vocab:
        return Vocab(
            interactions=frozenset({"time_window", "confirm"}),
            tools=frozenset({"query", "search"}),
            clarify_axes=frozenset({"time_window"}),
            l1_checks=frozenset({"terminal_required", "interactions_resolved",
                                 "no_repeated_interaction"}),
        )

    def fixtures(self):
        def reset():
            self.reset_calls += 1
        return {"world": reset}

    async def run(self, case, ctx: RunContext, answerer: Answerer) -> Trace:
        now = time.time()
        events: list[TraceEvent] = []
        interactions: list[Interaction] = []
        tool_calls: list[ToolCall] = []
        answer = ""
        terminal = Terminal(status="task_completed")

        if case.case.startswith("OK"):
            answer = "近 30 天营业额为 8,855,700 元。"
            tool_calls.append(ToolCall(name="query", status="COMPLETED"))
        elif case.case.startswith("CARD"):
            card = Interaction(kind="time_window", id="item-1", prompt="选时间",
                               options=(InteractionOption(id="last7d"),
                                        InteractionOption(id="all_time", recommended=True)))
            a = answerer.answer(card)                 # answers 未覆盖会抛 UnansweredInteraction
            interactions.append(card.model_copy(update={"answered_with": a.value}))
            answer = f"按 {a.value} 口径：合计 100 元。"
            tool_calls.append(ToolCall(name="query", status="COMPLETED"))
        elif case.case.startswith("FLAKY"):
            n = self.flaky_state.get(case.case, 0)
            self.flaky_state[case.case] = n + 1
            answer = "值为 42。" if n % 2 == 0 else "查询失败。"
            if n % 2:
                terminal = Terminal(status="task_failed", code="NO_NEW_EVIDENCE")
        elif case.case.startswith("BAD"):
            answer = "调用了不该调的工具。"
            tool_calls.append(ToolCall(name="search", status="COMPLETED"))
        events.append(TraceEvent(ts=now, kind="terminal", payload={"status": terminal.status}))
        return Trace(
            session_id=ctx.session_id, target=self.name, case=case.case, attempt=ctx.attempt,
            started_at=now, ended_at=time.time(),
            turns=(Turn(index=0, prompt=case.script.effective_turns()[0].prompt,
                        events=tuple(events)),),
            tool_calls=tuple(tool_calls), interactions=tuple(interactions),
            terminal=terminal, answer=answer, timing=Timing(wall_ms=10),
        )

    async def fetch_chain(self, session_id: str) -> Chain:
        return Chain(session_id=session_id,
                     coverage=ChainCoverage(llm_calls=True, tool_io=True),
                     llm_calls=({"model": "fake", "messages": []},))
