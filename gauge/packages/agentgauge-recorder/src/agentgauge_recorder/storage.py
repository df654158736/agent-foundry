"""记录器的可插拔远端存储契约。

记录器本身保持零网络依赖。接入方可以注入 MinIO/S3 实现；``write`` 必须快速返回，
网络上传应由实现放到后台线程，避免观测能力阻塞 Agent 主链。
"""

from __future__ import annotations

from typing import Any, Protocol


class RawLogRemoteStorage(Protocol):
    def write(self, record: dict[str, Any]) -> None: ...

    def iter_records(
        self,
        days: int,
        *,
        project_id: str = "",
        world_id: str = "",
    ) -> list[dict[str, Any]]: ...
