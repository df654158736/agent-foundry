"""只读查询路由（可选 extra: fastapi）。与智策原有 `/raw-llm/sessions` 形状一致——对外契约。"""

from __future__ import annotations

from fastapi import APIRouter, Response

from .raw_llm_log import get_session, list_sessions, session_raw_lines

router = APIRouter(prefix="/raw-llm", tags=["raw-llm-log"])


@router.get("/sessions")
async def raw_llm_sessions(agent: str = "", days: int = 7, limit: int = 100) -> dict:
    """会话列表（新 → 旧）。``agent`` 传 Agent code 只看该 Agent。"""
    return {"sessions": list_sessions(agent=agent, days=days, limit=limit)}


@router.get("/sessions/{session_id}")
async def raw_llm_session(session_id: str, days: int = 7) -> dict:
    """一个会话的完整还原：对话 → 每次模型调用 / 工具执行 / 出口事件的全量原文。"""
    return get_session(session_id, days=days)


@router.get("/sessions/{session_id}/raw")
async def raw_llm_session_raw(session_id: str, days: int = 7) -> Response:
    """该会话命中的原始 JSONL 行，原样导出。"""
    return Response(content=session_raw_lines(session_id, days=days),
                    media_type="application/x-ndjson; charset=utf-8")
