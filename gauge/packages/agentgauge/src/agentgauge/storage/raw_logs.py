"""原始交互日志的 MinIO/S3 后台存储。

记录器先同步写本地 JSONL，本类只在一次 turn 结束后把该 turn 压缩成不可变对象并由后台
线程上传。网络故障不会阻塞或打断 Agent；读取时按 project/world/date 前缀严格隔离。
"""

from __future__ import annotations

import atexit
import gzip
import hashlib
import json
import logging
import queue
import re
import threading
import time
from typing import Any

from .object_store import ObjectStore

logger = logging.getLogger("agentgauge.storage.raw_logs")
_SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _segment(value: str) -> str:
    if _SAFE_SEGMENT.fullmatch(value):
        return value
    return "sha256-" + hashlib.sha256(value.encode()).hexdigest()[:24]


class BufferedS3RawLogStorage:
    """按 turn 聚合、gzip 后异步上传的远端日志存储。"""

    def __init__(
        self,
        store: ObjectStore,
        *,
        prefix: str = "ai-assistant/raw-llm",
        queue_size: int = 1000,
    ) -> None:
        self.store = store
        self.prefix = prefix.strip("/")
        self._pending: dict[tuple[str, str, str, str], list[dict[str, Any]]] = {}
        self._pending_lock = threading.Lock()
        self._queue: queue.Queue[tuple[str, list[dict[str, Any]]] | None] = queue.Queue(
            maxsize=queue_size
        )
        self._worker = threading.Thread(
            target=self._upload_loop,
            name="agentgauge-s3-log-uploader",
            daemon=True,
        )
        self._worker.start()
        atexit.register(self.close)

    def write(self, record: dict[str, Any]) -> None:
        project_id = str(record.get("projectId") or "")
        world_id = str(record.get("worldId") or "")
        if not project_id or not world_id:
            return
        identity = (
            project_id,
            world_id,
            str(record.get("sessionId") or "unknown-session"),
            str(record.get("turnId") or "unknown-turn"),
        )
        batch = None
        with self._pending_lock:
            self._pending.setdefault(identity, []).append(dict(record))
            if record.get("type") == "turn_end":
                batch = self._pending.pop(identity)
        if batch is not None:
            self._queue.put_nowait((self._object_key(identity, batch), batch))

    def _object_key(
        self,
        identity: tuple[str, str, str, str],
        records: list[dict[str, Any]],
    ) -> str:
        project_id, world_id, session_id, turn_id = identity
        timestamp = float(records[0].get("ts") or time.time())
        day = time.strftime("%Y%m%d", time.gmtime(timestamp))
        return "/".join((
            self.prefix,
            _segment(project_id),
            _segment(world_id),
            day,
            _segment(session_id),
            _segment(turn_id) + ".jsonl.gz",
        ))

    def _upload_loop(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is None:
                    return
                key, records = item
                raw = "".join(
                    json.dumps(record, ensure_ascii=False, default=str) + "\n"
                    for record in records
                ).encode()
                payload = gzip.compress(raw, compresslevel=6)
                for attempt in range(3):
                    try:
                        self.store.put_bytes(
                            key,
                            payload,
                            content_type="application/x-ndjson",
                            if_absent=True,
                        )
                        break
                    except FileExistsError:
                        break
                    except Exception:  # noqa: BLE001 — 后台观测上传只告警
                        if attempt == 2:
                            logger.exception("raw log object upload failed: %s", key)
                        else:
                            time.sleep(0.1 * (attempt + 1))
            finally:
                self._queue.task_done()

    def iter_records(
        self,
        days: int,
        *,
        project_id: str = "",
        world_id: str = "",
    ) -> list[dict[str, Any]]:
        if not project_id or not world_id:
            return []
        records: list[dict[str, Any]] = []
        now = time.time()
        for offset in range(max(days, 1) - 1, -1, -1):
            day = time.strftime("%Y%m%d", time.gmtime(now - offset * 86400))
            prefix = "/".join((
                self.prefix, _segment(project_id), _segment(world_id), day,
            )) + "/"
            for key in self.store.list_keys(prefix):
                if not key.endswith(".jsonl.gz"):
                    continue
                try:
                    text = gzip.decompress(self.store.get_bytes(key)).decode("utf-8")
                    records.extend(
                        json.loads(line) for line in text.splitlines() if line.strip()
                    )
                except (FileNotFoundError, OSError, UnicodeDecodeError, json.JSONDecodeError):
                    logger.warning("invalid raw log object: %s", key, exc_info=True)
        return records

    def flush(self, *, include_incomplete: bool = False) -> None:
        if include_incomplete:
            with self._pending_lock:
                pending = list(self._pending.items())
                self._pending.clear()
            for identity, records in pending:
                self._queue.put_nowait((self._object_key(identity, records), records))
        self._queue.join()

    def close(self) -> None:
        if not self._worker.is_alive():
            return
        try:
            self.flush(include_incomplete=True)
            self._queue.put_nowait(None)
            self._worker.join(timeout=2)
        except Exception:  # noqa: BLE001 — 解释器退出阶段只尽力而为
            logger.exception("raw log storage close failed")
