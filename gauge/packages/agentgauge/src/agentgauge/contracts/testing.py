"""Target 契约测试（SPEC §14.5）：接入方在自己的 CI 里跑，静态部分不需要起服务。

用法（接入方 tests 里）::

    from agentgauge.contracts.testing import assert_target_contract
    def test_my_target_contract():
        assert_target_contract(MyTarget())
"""

from __future__ import annotations

import inspect
from typing import Any

from agentgauge.contracts.target import Vocab


def assert_target_contract(target: Any) -> None:
    """静态契约：不调用被测系统，验证形状与签名。违反即 AssertionError（带原因）。"""
    assert isinstance(getattr(target, "name", None), str) and target.name, \
        "Target.name 必须是非空字符串"
    vocab = target.vocab()
    assert isinstance(vocab, Vocab), "vocab() 必须返回 agentgauge.contracts.Vocab"
    run = getattr(target, "run", None)
    assert run is not None and inspect.iscoroutinefunction(run), \
        "run 必须是 async 方法"
    params = list(inspect.signature(run).parameters)
    assert params[:3] == ["case", "ctx", "answerer"] or params[:4] == [
        "self", "case", "ctx", "answerer"
    ], f"run 签名必须是 (case, ctx, answerer)，实际 {params}"
    for optional in ("fetch_chain", "preflight", "materials", "fixtures", "version"):
        fn = getattr(target, optional, None)
        assert fn is None or callable(fn), f"{optional} 若提供必须可调用"
    fixtures = getattr(target, "fixtures", None)
    if fixtures is not None:
        hooks = fixtures()
        assert isinstance(hooks, dict) and all(callable(v) for v in hooks.values()), \
            "fixtures() 必须返回 {name: callable}"
