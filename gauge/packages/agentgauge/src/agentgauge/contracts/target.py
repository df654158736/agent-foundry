"""Target / Answerer 契约（SPEC §7）：被测方唯一要实现的东西。

核心永不 import 任何具体 Target；Target import 核心（单向依赖）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from agentgauge.core.trace import Chain, Interaction, Trace


@dataclass(frozen=True)
class Vocab:
    """Target 的词汇表：用例加载期校验的依据（写错一个字=恒判过，历史教训）。"""

    interactions: frozenset[str] = frozenset()   # 卡型/应答键（Case.script.answers 的合法键）
    tools: frozenset[str] = frozenset()
    terminal_codes: frozenset[str] = frozenset()
    clarify_axes: frozenset[str] = frozenset()   # 领域断言可用；无此概念的 Target 留空
    l1_checks: frozenset[str] = frozenset()      # 本 Target 支持的 L1 不变量名


@dataclass(frozen=True)
class Materials:
    """教材四来源（漂移审计用）：系统提示词 / 工具 descriptor / Skill 文本 / 配置覆盖。"""

    system_prompt: str = ""
    tool_descriptors: dict[str, str] = field(default_factory=dict)
    skills: dict[str, str] = field(default_factory=dict)
    overrides: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class RunContext:
    """runner 交给 Target 的运行上下文。session_id 是"评测名即会话名"的唯一出处。"""

    session_id: str
    case_id: str
    attempt: int
    config: dict[str, Any] = field(default_factory=dict)   # agentgauge.toml [targets.<name>] 段


@dataclass(frozen=True)
class Answer:
    value: str
    by: str = ""      # 说明这个应答怎么来的（fixed / {recommended} / {first} / __card_confirmed__）


class UnansweredInteraction(Exception):
    """用例的 answers 没有覆盖这个交互键：用例终止并判缺陷（不是被测系统缺陷）。"""

    def __init__(self, interaction: Interaction):
        self.interaction = interaction
        super().__init__(f"answers 未覆盖交互键 {interaction.kind!r}（id={interaction.id}）")


class Answerer:
    """按 Case.answers 应答交互卡。

    - 值是**序列**（list[str]）时同型卡按序消费、末项重复（治理"挂门提问→重发卡再点选"）；
    - 模板 ``{recommended}`` / ``{first}`` 可整值使用，也可内嵌在文本里
      （"澄清答复：选用 = {recommended}"）；
    - ``__card_confirmed__`` 表示结构化盖章（怎么盖由 Target 决定）。
    """

    def __init__(self, answers: dict[str, str | list[str]]):
        self._answers: dict[str, str | list[str]] = dict(answers)
        self._seq: dict[str, int] = {}

    def answer(self, interaction: Interaction) -> Answer:
        spec = self._answers.get(interaction.kind)
        if spec is None:
            raise UnansweredInteraction(interaction)
        if isinstance(spec, list):
            if not spec:
                raise UnansweredInteraction(interaction)
            idx = self._seq.get(interaction.kind, 0)
            self._seq[interaction.kind] = idx + 1
            spec = str(spec[min(idx, len(spec) - 1)])
        if spec == "__card_confirmed__":
            return Answer(value=spec, by="__card_confirmed__")
        if "{recommended}" in spec or "{first}" in spec:
            first = interaction.options[0].id if interaction.options else ""
            picked = next((o.id for o in interaction.options if o.recommended), first)
            if not first and spec in ("{recommended}", "{first}"):
                raise UnansweredInteraction(interaction)
            value = spec.replace("{recommended}", picked).replace("{first}", first)
            return Answer(value=value, by="{recommended}" if "{recommended}" in spec else "{first}")
        return Answer(value=spec, by="fixed")


@runtime_checkable
class Target(Protocol):
    """被测系统适配器。必须实现 name / vocab / run；其余可选（越实现越好用）。"""

    name: str

    def vocab(self) -> Vocab: ...

    async def run(self, case: Any, ctx: RunContext, answerer: Answerer) -> Trace: ...

    # 可选能力（核心用 getattr 探测，不强制）：
    # async def fetch_chain(self, session_id: str) -> Chain | None
    # def materials(self) -> Materials | None
    # def preflight(self) -> str | None
    # def fixtures(self) -> dict[str, Callable[[], None]]
    # def evaluation_context(self, capture: EvidenceCapture) -> RuntimeSnapshot | None
    # def findings(self, trace, chain, assessment, plan, context_ref, *, scope, run_id,
    #              evidence_level) -> Sequence[Finding]
    # def stage_assessor(self) -> StageAssessor


async def fetch_chain_if_supported(target: Any, session_id: str) -> Chain | None:
    fn = getattr(target, "fetch_chain", None)
    if fn is None:
        return None
    result = fn(session_id)
    if hasattr(result, "__await__"):
        return await result
    return result
