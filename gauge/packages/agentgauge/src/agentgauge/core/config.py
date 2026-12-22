"""配置装载（SPEC §14.6）：env > agentgauge.toml > 默认；密钥只从 env 取。"""

from __future__ import annotations

import os
import re
import tomllib
from pathlib import Path
from typing import Any

_SCOPE_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def current_scope() -> str:
    """返回校验后的 ``AG_SCOPE``；对象存储键与本地目录共用这一作用域。"""
    raw_scope = os.getenv("AG_SCOPE", "").strip().strip("/")
    if not raw_scope:
        return ""
    segments = raw_scope.split("/")
    if any(not _SCOPE_SEGMENT.fullmatch(segment) for segment in segments):
        raise ValueError("AG_SCOPE 只能包含以 / 分隔的字母、数字、点、下划线或连字符")
    return "/".join(segments)


def scoped_path(root: Path) -> Path:
    """按 ``AG_SCOPE=project/world`` 将用例与运行目录隔离。

    AgentGauge 核心不解释 scope 的业务含义；接入方负责传入稳定的层级标识。
    未设置时保持原有全局目录行为，兼容独立使用场景。
    """
    raw_scope = current_scope()
    if not raw_scope:
        return root
    return root.joinpath("scopes", *raw_scope.split("/"))


def load_config(start: Path | None = None) -> dict[str, Any]:
    """从 start（默认 CWD）向上找 agentgauge.toml；没有则空配置。"""
    cur = (start or Path.cwd()).resolve()
    for p in (cur, *cur.parents):
        f = p / "agentgauge.toml"
        if f.exists():
            with f.open("rb") as fh:
                return tomllib.load(fh)
    return {}


def runner_settings(cfg: dict[str, Any]) -> tuple[int, Path]:
    r = cfg.get("runner") or {}
    concurrency = int(os.getenv("AG_CONCURRENCY", r.get("concurrency", 4)))
    runs_dir = scoped_path(Path(os.getenv("AG_RUNS_DIR", r.get("runs_dir", "runs"))))
    return concurrency, runs_dir
