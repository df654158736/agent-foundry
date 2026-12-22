"""Target 插件发现：entry_points("agentgauge.targets") + 测试用直接注册。"""

from __future__ import annotations

from importlib.metadata import entry_points
from typing import Any

_DIRECT: dict[str, Any] = {}


def register_target(target: Any) -> None:
    _DIRECT[target.name] = target


def get_target(name: str) -> Any:
    if name in _DIRECT:
        return _DIRECT[name]
    for ep in entry_points(group="agentgauge.targets"):
        if ep.name == name:
            obj = ep.load()
            if isinstance(obj, type):
                return obj()
            if callable(obj) and not hasattr(obj, "run"):
                return obj()   # 工厂函数
            return obj
    raise KeyError(
        f"Target {name!r} 未注册：检查接入包是否安装、entry_points 组 agentgauge.targets 是否声明"
    )


def list_targets() -> list[str]:
    names = set(_DIRECT)
    names.update(ep.name for ep in entry_points(group="agentgauge.targets"))
    return sorted(names)
