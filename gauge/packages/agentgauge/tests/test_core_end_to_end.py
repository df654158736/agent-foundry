"""核心端到端（用假 Target）：跑 → 判 → 落盘 → 对比。不接任何真实系统。"""

from __future__ import annotations

import asyncio
import json

from agentgauge.core.case import Case, load_suite, validate_against_vocab
from agentgauge.core.report import compare_runs, load_run
from agentgauge.core.runner import run_suite
from agentgauge.core.tiers import ASSERTIONS

from .fake_target import FakeTarget


def _case(**over) -> Case:
    base = {
        "case": "OK-1", "name": "通过题", "target": "fake",
        "provenance": {"notes": "测试"},
        "script": {"prompt": "问一句", "answers": {}},
        "expect": {"L1": {"terminal_required": True},
                   "L2": {"expect_terminal": "task_completed", "expect_value": 8855700}},
    }
    base.update(over)
    return Case.model_validate(base)


def test_pass_case_scores_and_persists(tmp_path):
    t = FakeTarget()
    result = asyncio.run(run_suite(t, [_case()], runs_dir=tmp_path))
    assert result.cases[0].passed and result.cases[0].mean_score == 100.0
    run = load_run(tmp_path, result.run_id)
    assert run["summary"]["pass_total"] == "1/1"
    trace_ref = run["cases"][0]["attempts"][0]["trace_ref"]
    trace = json.loads((tmp_path / result.run_id / trace_ref).read_text())
    assert trace["session_id"].startswith("eval-OK-1-")   # 评测名即会话名（runner 生成）


def test_card_answered_with_recommended_template(tmp_path):
    case = _case(case="CARD-1",
                 script={"prompt": "问", "answers": {"time_window": "{recommended}"}},
                 expect={"L1": {"interactions_resolved": True},
                         "L2": {"must_mention": ["all_time"]}})
    result = asyncio.run(run_suite(FakeTarget(), [case], runs_dir=tmp_path))
    assert result.cases[0].passed


def test_unanswered_card_fails_the_case_not_the_run(tmp_path):
    case = _case(case="CARD-2", script={"prompt": "问", "answers": {}},
                 expect={"L2": {"expect_terminal": "task_completed"}})
    result = asyncio.run(run_suite(FakeTarget(), [case, _case()], runs_dir=tmp_path))
    by = {c.case: c for c in result.cases}
    assert not by["CARD-2"].passed and "answers 未覆盖" in by["CARD-2"].attempts[0].error
    assert by["OK-1"].passed


def test_probabilistic_pass_if_and_flaky_prejudge(tmp_path):
    prob = _case(case="FLAKY-1", run={"runs": 3, "pass_if": ">=2"},
                 expect={"L2": {"expect_terminal": "task_completed", "expect_value": 42}})
    result = asyncio.run(run_suite(FakeTarget(), [prob], runs_dir=tmp_path))
    c = result.cases[0]
    assert c.passed and len(c.attempts) == 3          # 3 次里 2 次过 → pass_if 满足
    assert 0 < c.mean_score < 100                      # 分数取均值、保留逐次


def test_forbid_tools_and_weights(tmp_path):
    case = _case(case="BAD-1",
                 expect={"L2": {"expect_terminal": "task_completed",
                                "forbid_tools": ["search"],
                                "weights": {"forbid_tools": 3}}})
    result = asyncio.run(run_suite(FakeTarget(), [case], runs_dir=tmp_path))
    c = result.cases[0]
    assert not c.passed and c.mean_score == 25.0       # 1/(1+3) 加权


def test_serial_reset_hook_called(tmp_path):
    t = FakeTarget()
    case = _case(case="OK-2", env={"serial": True, "reset": "world"})
    asyncio.run(run_suite(t, [case], runs_dir=tmp_path))
    assert t.reset_calls == 1


def test_vocab_validation_catches_typos():
    case = _case(script={"prompt": "问", "answers": {"tine_window": "x"}},
                 expect={"L1": {"no_such_check": True},
                         "L2": {"forbid_tools": ["serch"], "forbid_clarify": ["metric"]}})
    problems = validate_against_vocab(case, FakeTarget().vocab(), set(ASSERTIONS))
    text = "\n".join(problems)
    assert "tine_window" in text and "no_such_check" in text
    assert "serch" in text and "metric" in text


def test_compare_runs_diff(tmp_path):
    t = FakeTarget()
    ok = _case()
    bad = _case(case="BAD-1", expect={"L2": {"forbid_tools": ["search"]}})
    r1 = asyncio.run(run_suite(t, [ok, bad], runs_dir=tmp_path))
    # 第二轮：BAD 的金标放宽 → 变绿
    bad2 = _case(case="BAD-1", expect={"L2": {"expect_terminal": "task_completed"}})
    r2 = asyncio.run(run_suite(t, [ok, bad2], runs_dir=tmp_path))
    diff = compare_runs(load_run(tmp_path, r1.run_id), load_run(tmp_path, r2.run_id))
    assert diff["new_green"] == ["BAD-1"] and diff["new_red"] == []


def test_suite_yaml_roundtrip(tmp_path):
    # json 是 yaml 子集
    (tmp_path / "c1.yaml").write_text(_case().model_dump_json(), encoding="utf-8")
    cases = load_suite(tmp_path, target="fake")
    assert len(cases) == 1 and cases[0].case == "OK-1"


def test_answerer_sequence_and_inline_template():
    from agentgauge.contracts.target import Answerer
    from agentgauge.core.trace import Interaction, InteractionOption

    opts = (InteractionOption(id="a"), InteractionOption(id="b", recommended=True))
    card = Interaction(kind="pick", id="c1", options=opts)
    ans = Answerer({"pick": ["这些有什么区别？", "澄清答复：选用 = {recommended}"]})
    assert ans.answer(card).value == "这些有什么区别？"           # 第一次：提问
    assert ans.answer(card).value == "澄清答复：选用 = b"          # 第二次：内嵌模板取推荐项
    assert ans.answer(card).value == "澄清答复：选用 = b"          # 末项重复


def test_l1_param_passthrough_and_false_disables(tmp_path):
    from agentgauge.core.tiers.invariants import register_l1, run_l1
    from agentgauge.core.trace import Terminal, Trace

    seen = {}

    @register_l1("ends_at")
    def _ends_at(trace, param):
        seen["param"] = param
        return None if trace.terminal.status == param else f"终态={trace.terminal.status}"

    trace = Trace(session_id="s", target="fake", case="X",
                  terminal=Terminal(status="awaiting_approval"))
    assert run_l1(trace, {"ends_at": "awaiting_approval", "terminal_required": False}) == []
    assert seen["param"] == "awaiting_approval"
    assert run_l1(trace, {"ends_at": "done"}) != []


def test_fake_target_passes_the_contract():
    from agentgauge.contracts.testing import assert_target_contract

    assert_target_contract(FakeTarget())


def test_history_series_unstable_and_gold_suspects(tmp_path):
    import asyncio

    from agentgauge.core.history import (
        case_series,
        get_baseline,
        gold_suspect_cases,
        iter_runs,
        set_baseline,
        unstable_cases,
    )
    t = FakeTarget()
    flaky = _case(case="FLAKY-9", run={"runs": 1, "pass_if": ">=1"},
                  expect={"L2": {"expect_terminal": "task_completed", "expect_value": 42}})
    bad = _case(case="BAD-9", expect={"L2": {"forbid_tools": ["search"]}})
    r1 = asyncio.run(run_suite(t, [flaky, bad], runs_dir=tmp_path))
    r2 = asyncio.run(run_suite(t, [flaky, bad], runs_dir=tmp_path))
    # 人工把 BAD-9 归因为 gold（模拟 ag verdict）
    import json
    f = tmp_path / r2.run_id / "run.json"
    data = json.loads(f.read_text())
    next(c for c in data["cases"] if c["case"] == "BAD-9")["verdict"] = {
        "kind": "gold", "reason_class": "", "note": "", "decided_by": "human"}
    f.write_text(json.dumps(data))
    runs = iter_runs(tmp_path, "fake")
    assert len(runs) == 2 and runs[0]["cases"][0].get("tags") is not None
    series = case_series(runs)
    assert "FLAKY-9" in unstable_cases(series)          # 奇偶交替 → 时红时绿
    assert gold_suspect_cases(series) == ["BAD-9"]      # 连红且末次 verdict=gold
    set_baseline(tmp_path, r1.run_id)
    assert get_baseline(tmp_path) == r1.run_id


_FLAKY_EXPECT = {"L2": {"expect_terminal": "task_completed", "expect_value": 42}}


def test_runs_override_defaults_to_majority_and_reports_pass_rate_and_stability(tmp_path):
    """--runs 3 只给次数不给门槛时按多数决；run.json 带 k/n 与稳定性.

    单次运行的红绿受 8～14% 的系统噪声支配（2026-09-08 两臂 53 题实证），架构级判断
    要看多次运行的通过率。旧行为下 pass_if 默认 ">=1"，3 次里过 1 次就算过——比单次还宽。
    """
    flaky = _case(case="FLAKY-1", expect=_FLAKY_EXPECT)
    stable = _case()
    result = asyncio.run(
        run_suite(FakeTarget(), [flaky, stable], runs_dir=tmp_path, runs_override=3)
    )
    by = {c.case: c for c in result.cases}
    assert by["FLAKY-1"].pass_rate == "2/3" and by["FLAKY-1"].stability == "flaky"
    assert by["FLAKY-1"].passed, "3 次过 2 次，多数决应通过"
    assert by["OK-1"].pass_rate == "3/3" and by["OK-1"].stability == "stable_pass"
    assert result.summary()["stability"] == {"stable_pass": 1, "flaky": 1, "stable_fail": 0}
    run = json.loads((tmp_path / result.run_id / "run.json").read_text(encoding="utf-8"))
    assert {c["case"]: c["pass_rate"] for c in run["cases"]} == {"FLAKY-1": "2/3", "OK-1": "3/3"}


def test_explicit_pass_if_override_beats_majority(tmp_path):
    flaky = _case(case="FLAKY-1", expect=_FLAKY_EXPECT)
    result = asyncio.run(
        run_suite(
            FakeTarget(), [flaky], runs_dir=tmp_path, runs_override=3, pass_if_override=">=3"
        )
    )
    c = result.cases[0]
    assert c.pass_rate == "2/3" and not c.passed, "显式 >=3 时 2/3 不算过"
