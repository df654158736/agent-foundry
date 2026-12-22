"""记录器契约测试：JSONL 结构与读接口形状（智策前端「原始日志」页依赖，SPEC §7A）。

不起任何外部服务、不联网：直接调 API 写临时目录再读回。
"""

from __future__ import annotations

import importlib
import json


def _fresh_module(tmp_path, monkeypatch):
    monkeypatch.setenv("RAW_LLM_LOG_DIR", str(tmp_path))
    monkeypatch.setenv("RAW_LLM_LOG_ENABLED", "1")
    import agentgauge_recorder.raw_llm_log as m

    return importlib.reload(m)


def test_turn_roundtrip_matches_frontend_shape(tmp_path, monkeypatch):
    m = _fresh_module(tmp_path, monkeypatch)
    m.begin_turn(session_id="eval-CASE-1-abc", question="问一句", agent="demo_agent",
                 request_body={"question": "问一句", "apiKey": "sk-secret"}, entry="Svc/Chat")
    m.record_sse_event({"analysisEvent": {"eventType": "task_completed"}})
    m.end_turn(status="done")

    sessions = m.list_sessions(agent="demo_agent", days=1, limit=10)
    assert sessions and sessions[0]["sessionId"] == "eval-CASE-1-abc"
    assert sessions[0]["firstQuestion"] == "问一句"

    detail = m.get_session("eval-CASE-1-abc", days=1)
    assert detail["sessionId"] == "eval-CASE-1-abc"
    turns = detail["turns"]
    assert len(turns) == 1
    # 结构：会话 → 对话 → 记录；sse_event 必在其中
    blob = json.dumps(detail, ensure_ascii=False)
    assert "sse_event" in blob and "task_completed" in blob


def test_credentials_are_redacted(tmp_path, monkeypatch):
    m = _fresh_module(tmp_path, monkeypatch)
    m.begin_turn(session_id="s2", question="q", agent="demo_agent",
                 request_body={"api_key": "sk-abc123", "text": "Bearer sk-abc123xyz"}, entry="e")
    m.end_turn()
    raw = m.session_raw_lines("s2", days=1)
    assert "sk-abc123" not in raw


def test_disabled_flag_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("RAW_LLM_LOG_DIR", str(tmp_path))
    monkeypatch.setenv("RAW_LLM_LOG_ENABLED", "0")
    import agentgauge_recorder.raw_llm_log as m
    importlib.reload(m)
    m.begin_turn(session_id="s3", question="q", agent="a", request_body={}, entry="e")
    m.end_turn()
    assert not list(tmp_path.glob("*.jsonl"))


def test_coverage_declares_only_opens(monkeypatch):
    cov = importlib.reload(importlib.import_module("agentgauge_recorder.coverage"))
    assert cov.current().llm_calls is False
    cov.declare(llm_calls=True, sse_events=True)
    cov.declare(llm_calls=False)          # 只开不关
    c = cov.current()
    assert c.llm_calls is True and c.sse_events is True and c.tool_io is False


def test_remote_storage_receives_redacted_scoped_records(tmp_path, monkeypatch):
    m = _fresh_module(tmp_path, monkeypatch)

    class Remote:
        def __init__(self):
            self.records = []

        def write(self, record):
            self.records.append(record)

        def iter_records(self, days, *, project_id="", world_id=""):
            del days
            return [
                record for record in self.records
                if record.get("projectId") == project_id and record.get("worldId") == world_id
            ]

    remote = Remote()
    m.configure_remote_storage(remote)
    m.begin_turn(
        session_id="scoped",
        question="q",
        agent="demo_agent",
        request_body={"apiKey": "sk-secret-value"},
        entry="e",
        project_id="project-a",
        world_id="world-a",
    )
    m.record_sse_event({"analysisEvent": {"eventType": "task_completed"}})
    m.end_turn()

    assert len(remote.records) == 3
    assert all(record["projectId"] == "project-a" for record in remote.records)
    assert all(record.get("recordId") for record in remote.records)
    assert "sk-secret-value" not in json.dumps(remote.records)
    assert m.list_sessions(
        "demo_agent", project_id="project-a", world_id="world-a"
    )[0]["sessionId"] == "scoped"
    assert m.list_sessions(
        "demo_agent", project_id="project-a", world_id="world-b"
    ) == []


def test_tool_record_keeps_model_tool_call_id(tmp_path, monkeypatch):
    import asyncio
    from uuid import uuid4

    m = _fresh_module(tmp_path, monkeypatch)
    m.begin_turn(session_id="tool-id", question="q", agent="demo_agent", request_body={})
    handler = m.RawLlmCallbackHandler()
    run_id = uuid4()

    async def run_tool() -> None:
        await handler.on_tool_start(
            {"name": "compile_metric_plan"}, "{}", run_id=run_id,
            inputs={"request": {}}, tool_call_id="call_abc",
        )
        await handler.on_tool_end("ok", run_id=run_id)

    asyncio.run(run_tool())
    m.end_turn()

    tool = next(
        record
        for turn in m.get_session("tool-id", days=1)["turns"]
        for record in turn["entries"]
        if record["type"] == "tool_call"
    )
    assert tool["toolCallId"] == "call_abc"
    assert tool["tool"] == "compile_metric_plan"
