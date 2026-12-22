"""Case / Suite 模型与加载（SPEC §6.1）。

用例是纯声明（YAML）；加载期就按 Target 词汇表校验 answers 键、工具名、轴名——
写错一个字必须当场红，而不是运行时"恒判过"（问数 harness 的历史教训）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from agentgauge.contracts.target import Vocab


class Provenance(BaseModel):
    """金标是待验证假设：必须能回答"这条金标从哪来、为什么这样写"。"""

    source_session: str = ""
    notes: str = ""


class ScriptTurn(BaseModel):
    prompt: str
    expect: dict[str, Any] = Field(default_factory=dict)   # 该轮专属断言（结构同 expect.L2）


class Script(BaseModel):
    prompt: str = ""
    turns: tuple[ScriptTurn, ...] = ()      # 多轮脚本；非空时忽略 prompt
    #: 值支持序列（同型卡按序消费、末项重复，语义见 contracts.Answerer）
    answers: dict[str, str | list[str]] = Field(default_factory=dict)
    max_turns: int = 12

    def effective_turns(self) -> tuple[ScriptTurn, ...]:
        if self.turns:
            return self.turns
        return (ScriptTurn(prompt=self.prompt),)


class Expect(BaseModel):
    model_config = ConfigDict(extra="forbid")
    #: 值 False = 关闭；其余值原样传给 L1 检查函数（带参不变量，如治理 ends_at）
    L1: dict[str, Any] = Field(default_factory=dict)
    L2: dict[str, Any] = Field(default_factory=dict)
    L3: dict[str, Any] = Field(default_factory=dict)


class Budget(BaseModel):
    max_wall_seconds: float = 300
    max_silence_seconds: float = 60


class RunPolicy(BaseModel):
    runs: int = 1
    pass_if: str = ">=1"     # 通过的最少次数，形如 ">=2"

    def required_passes(self) -> int:
        return int(self.pass_if.removeprefix(">=").strip())

    @property
    def deterministic(self) -> bool:
        return self.runs == 1


class Env(BaseModel):
    serial: bool = False
    reset: str = ""          # Target.fixtures() 里的清场钩子名


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case: str
    #: Target 自定义负载（如治理的 dag_state / warmup），核心只透传不解读
    context: dict[str, Any] = Field(default_factory=dict)
    name: str = ""
    target: str
    tags: tuple[str, ...] = ()
    provenance: Provenance = Field(default_factory=Provenance)
    script: Script
    expect: Expect = Field(default_factory=Expect)
    budget: Budget = Field(default_factory=Budget)
    run: RunPolicy = Field(default_factory=RunPolicy)
    env: Env = Field(default_factory=Env)


def load_suite(cases_dir: Path, target: str = "") -> list[Case]:
    """读目录下全部 *.yaml（排除 _ 开头的模板）；按文件名排序保证稳定。"""
    documents = (
        (path.as_posix(), path.read_text(encoding="utf-8"))
        for path in sorted(cases_dir.rglob("*.yaml"))
        if not path.name.startswith("_")
    )
    return load_suite_documents(documents, target=target)


def load_suite_documents(
    documents: Any,
    target: str = "",
) -> list[Case]:
    """从 ``(name, yaml_text)`` 加载用例，供对象存储只读适配器复用。"""
    cases: list[Case] = []
    for name, text in sorted(documents, key=lambda item: item[0]):
        if Path(name).name.startswith("_") or not name.endswith((".yaml", ".yml")):
            continue
        data = yaml.safe_load(text)
        if not isinstance(data, dict):
            continue
        case = Case.model_validate(data)
        if target and case.target != target:
            continue
        cases.append(case)
    return cases


def validate_against_vocab(case: Case, vocab: Vocab, known_assertions: set[str]) -> list[str]:
    """返回问题列表（空 = 通过）。只校验词汇与断言名，不校验金标语义。"""
    problems: list[str] = []
    for key in case.script.answers:
        if vocab.interactions and key not in vocab.interactions and key not in vocab.clarify_axes:
            problems.append(f"answers 键 {key!r} 不在 Target 词汇表（interactions/clarify_axes）里")
    for name in case.expect.L1:
        if vocab.l1_checks and name not in vocab.l1_checks:
            problems.append(f"L1 不变量 {name!r} 不在 Target 支持集里")
    for name, _spec in case.expect.L2.items():
        if name == "weights":
            continue
        if name not in known_assertions:
            problems.append(f"L2 断言 {name!r} 未注册")
    for field_name in ("must_call_tools", "forbid_tools"):
        for tool in case.expect.L2.get(field_name, []) or []:
            if vocab.tools and tool not in vocab.tools:
                problems.append(f"{field_name} 里的工具 {tool!r} 不在 Target 词汇表里")
    for field_name in ("expect_clarify", "forbid_clarify"):
        for axis in case.expect.L2.get(field_name, []) or []:
            if vocab.clarify_axes and axis not in vocab.clarify_axes:
                problems.append(f"{field_name} 里的轴 {axis!r} 不在 Target 词汇表里")
    if not case.provenance.source_session and not case.provenance.notes:
        problems.append("缺 provenance（金标是待验证假设，必须写来源或理由）")
    return problems
