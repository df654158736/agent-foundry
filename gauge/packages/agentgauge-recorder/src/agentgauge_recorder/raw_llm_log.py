"""原始 LLM 交互日志 —— 全量、不精简、落盘（agentgauge-recorder）。

抬自智策 `agent_core/raw_llm_log.py`（SPEC-EVAL-001 §7A）：行为、JSONL 结构与读接口
形状保持一致；差异仅两处——structlog 换 stdlib logging（依赖白名单），LangChain 回调
改为可选依赖（无 langchain-core 时 `attach` 退化为不记录并告警一次）。

挂载点两处，正式链路与 6693 Demo 服务**共用这一套实现**（不做两套）：

* 正式链路：``metric_insight/application.py`` 的本轮 LLM + ``tool_factory`` 出厂的工具
  + gRPC servicer 的一次对话边界；
* Demo 服务：``metric_insight/demo_server.py``。

与既有 ``llm_trace`` / ``graph_trace`` 的区别（三者互不干扰、各写各的）：

* ``llm_trace``   —— 内存 50 条，按"一次提问"平铺，漏记 Agent 内部子调用；
* ``graph_trace`` —— 内存 50 条，只记 LangGraph 节点步骤；
* 本模块         —— **在模型客户端 / 工具对象上挂旁路回调**，凡是有人调模型、调工具都被
  自动记下（含 Agent 内部套娃调用），按 `会话 → 对话 → 每次调用` 三层落到 JSONL 文件，
  服务重启不丢。

第一性原理：记录模型实际可见的有界内容，但凭据永不属于可审计业务内容。入参消息、工具
JSON Schema、模型返回、工具结果和 SSE 事件在统一递归脱敏后入库；密钥、令牌和认证头始终替换。

只做观测，不参与任何执行决策；本模块不被调用时 Agent 行为完全不变。
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
import re
import sys
import time
import traceback
from contextvars import ContextVar
from itertools import count
from pathlib import Path
from threading import Lock
from typing import Any
from uuid import UUID, uuid4

from .storage import RawLogRemoteStorage


class _KwargsLogger:
    """stdlib logging 的 structlog 风格薄壳：logger.warning("event", k=v) 形态保持不变。"""

    def __init__(self) -> None:
        self._log = logging.getLogger("agentgauge_recorder")

    def _fmt(self, event: str, kw: dict[str, Any]) -> str:
        return event + ("" if not kw else " " + " ".join(f"{k}={v}" for k, v in kw.items()))

    def debug(self, event: str, **kw: Any) -> None:
        self._log.debug(self._fmt(event, kw))

    def info(self, event: str, **kw: Any) -> None:
        self._log.info(self._fmt(event, kw))

    def warning(self, event: str, **kw: Any) -> None:
        self._log.warning(self._fmt(event, kw))


logger = _KwargsLogger()

try:  # langchain 是可选 extra：没有它照样能手工埋点/读日志
    from langchain_core.callbacks import AsyncCallbackHandler
except ImportError:  # pragma: no cover - 取决于安装环境
    AsyncCallbackHandler = object  # type: ignore[assignment,misc]

# ────────── 落盘位置与保留策略 ──────────

#: 源码根目录。日志里的代码位置只留仓库内相对路径，便于直接照着路径去看那段代码。
_SRC_ROOT = Path.cwd()

_DEFAULT_DIR = Path(os.getenv("AGENTGAUGE_HOME", ".")) / "logs" / "raw-llm"
_LOG_DIR = Path(os.getenv("RAW_LLM_LOG_DIR", str(_DEFAULT_DIR)))
# 按天分文件，默认只留最近 7 天（避免原文全量日志撑爆磁盘）
_KEEP_DAYS = int(os.getenv("RAW_LLM_LOG_KEEP_DAYS", "7"))
#: 落盘总开关。测试进程必须关掉：单测直接驱动 Agent、不走 gRPC 入口，因而没有对话
#: 上下文，写出来的全是 `(未知)` 无主记录，会把这份**给人看的**观测日志淹掉。
#: 2026-08-12 实测：一次 metric_insight 单测跑完贡献 348 条无主记录，
#: 历史累计 8031 条无主记录里 5461 条来自测试线程（t-bundle / t-ground / t-e10 …）。
_WRITE_ENABLED = os.getenv("RAW_LLM_LOG_ENABLED", "1").strip().lower() not in {
    "0", "false", "no", "off",
}

#: 无主记录的占位标识：调用路径没走 `begin_turn` 时兜底成这些值。
#: 提成常量是为了让"哪些地方在处理无主记录"可被搜索到——散落的字面量正是
#: 2026-08-12 那次漂移长期没被发现的原因之一。
ORPHAN_AGENT = "(未知)"
ORPHAN_SESSION = "(无会话号)"
ORPHAN_TURN = "(无对话)"

_write_lock = Lock()
_seq = count(1)
_remote_storage: RawLogRemoteStorage | None = None

_REDACTED = "[REDACTED]"
_SENSITIVE_KEYS = frozenset(
    {
        "apikey",
        "api_key",
        "authorization",
        "cookie",
        "setcookie",
        "set_cookie",
        "password",
        "passwd",
        "secret",
        "token",
        "accesstoken",
        "access_token",
        "refreshtoken",
        "refresh_token",
        "resumetoken",
        "resume_token",
        "requerytoken",
        "requery_token",
    }
)
_BEARER_PATTERN = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_API_KEY_PATTERN = re.compile(r"\b(?:sk|ak)-[A-Za-z0-9_-]{8,}\b")


def _day(ts: float) -> str:
    return time.strftime("%Y%m%d", time.localtime(ts))


def _log_file(ts: float) -> Path:
    return _LOG_DIR / f"raw-llm-{_day(ts)}.jsonl"


def _purge_old_files() -> None:
    """删掉超过保留天数的日志文件（只删本模块自己按命名规则产出的文件）。"""
    keep = {
        _day(time.time() - i * 86400)
        for i in range(_KEEP_DAYS)
    }
    for f in _LOG_DIR.glob("raw-llm-*.jsonl"):
        if f.stem.removeprefix("raw-llm-") not in keep:
            try:
                f.unlink()
            except OSError as e:
                logger.warning("raw_llm_log.purge_failed", file=str(f), error=str(e))


def _json_safe(v: Any) -> Any:
    """递归转成可 JSON 序列化的结构；无法转换的对象退化成 str（不丢信息、不截断）。"""
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    if isinstance(v, dict):
        return {str(k): _json_safe(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_json_safe(x) for x in v]
    if dataclasses.is_dataclass(v) and not isinstance(v, type):
        try:
            return _json_safe(dataclasses.asdict(v))
        except Exception as e:  # noqa: BLE001 — 落日志用，转换失败退化为 str 不影响主链路
            logger.debug("raw_llm_log.asdict_failed", error=str(e))
    if hasattr(v, "model_dump"):
        try:
            return _json_safe(v.model_dump())
        except Exception as e:  # noqa: BLE001 — 落日志用，转换失败退化为 str 不影响主链路
            logger.debug("raw_llm_log.model_dump_failed", error=str(e))
    if hasattr(v, "dict") and callable(v.dict):
        try:
            return _json_safe(v.dict())
        except Exception as e:  # noqa: BLE001 — 同上
            logger.debug("raw_llm_log.dict_failed", error=str(e))
    return str(v)


def sanitize_for_audit(value: Any, *, field_name: str = "") -> Any:
    """递归移除凭据；无法安全解析的配置 JSON fail-closed 为占位符。"""
    normalized = re.sub(r"[^a-z0-9_]", "", field_name.lower())
    if normalized in _SENSITIVE_KEYS:
        return _REDACTED
    safe = _json_safe(value)
    if isinstance(safe, dict):
        return {
            str(key): sanitize_for_audit(item, field_name=str(key))
            for key, item in safe.items()
        }
    if isinstance(safe, list):
        return [sanitize_for_audit(item) for item in safe]
    if isinstance(safe, str):
        if normalized in {"agentconfigjson", "agent_config_json"}:
            try:
                parsed = json.loads(safe)
            except (TypeError, ValueError):
                return _REDACTED
            return sanitize_for_audit(parsed)
        # Tool and event protocols may carry JSON inside a string. Preserve that
        # carrier type while applying the same credential policy to its contents.
        if safe.lstrip().startswith(("{", "[")):
            try:
                parsed = json.loads(safe)
            except (TypeError, ValueError):
                pass
            else:
                if isinstance(parsed, (dict, list)):
                    return json.dumps(sanitize_for_audit(parsed), ensure_ascii=False)
        return _API_KEY_PATTERN.sub(_REDACTED, _BEARER_PATTERN.sub("Bearer " + _REDACTED, safe))
    return safe


def _write(record: dict[str, Any]) -> None:
    """把一条记录整行追加到当天的 JSONL；写失败只告警，绝不影响主链路。"""
    if not _WRITE_ENABLED:
        return
    safe_record = sanitize_for_audit(record)
    safe_record.setdefault("recordId", uuid4().hex)
    try:
        _LOG_DIR.mkdir(parents=True, exist_ok=True)
        line = json.dumps(safe_record, ensure_ascii=False, default=str)
        with _write_lock:
            with _log_file(record.get("ts", time.time())).open("a", encoding="utf-8") as f:
                f.write(line + "\n")
    except Exception as e:  # noqa: BLE001 — 观测失败不许拖垮 Agent
        logger.warning("raw_llm_log.write_failed", error=str(e))
    if _remote_storage is not None:
        try:
            _remote_storage.write(safe_record)
        except Exception as e:  # noqa: BLE001 — 远端观测失败不许拖垮 Agent
            logger.warning("raw_llm_log.remote_write_failed", error=str(e))


# ────────── 请求级上下文（会话 / 对话 / 当前所在工具）──────────

_turn_ctx: ContextVar[dict[str, Any] | None] = ContextVar("raw_llm_turn", default=None)
_tool_ctx: ContextVar[dict[str, Any] | None] = ContextVar("raw_llm_tool", default=None)

# 会话内第几次对话（内存计数，仅用于展示序号；读取端也会按顺序重新编号）
_turn_seq: dict[str, int] = {}


#: 只告警一次，避免刷屏；换句话说这是"这个进程里出现过无主记录"的信号灯。
_orphan_warned = False


def _warn_orphan_once() -> None:
    """没有对话上下文就产出记录时告警一次，并带上调用栈。

    **静默兜底是这类问题最难查的形态**：它让"没接上"看起来像"没数据"。
    2026-08-12 真机即由此漂移——metric_insight 的会话在 UI 上全是
    「0 次模型调用 · 0 次工具」，而所有调用挤在一个 `(无会话号)` 桶里，
    没有任何一条日志提示过归属丢失。带栈是为了直接指出是哪条调用路径漏了
    ``begin_turn``。
    """
    global _orphan_warned
    if _orphan_warned:
        return
    _orphan_warned = True
    logger.warning(
        "raw_llm_log.record_without_turn_context",
        hint="该调用路径未调用 begin_turn，记录将成为无主记录",
        stack="".join(traceback.format_stack(limit=12)),
    )


def _ctx_fields() -> dict[str, Any]:
    turn = _turn_ctx.get()
    tool = _tool_ctx.get()
    if turn is None:
        _warn_orphan_once()
    return {
        "sessionId": (turn or {}).get("sessionId") or ORPHAN_SESSION,
        "turnId": (turn or {}).get("turnId") or ORPHAN_TURN,
        "turnSeq": (turn or {}).get("turnSeq", 0),
        "agent": (turn or {}).get("agent") or ORPHAN_AGENT,
        "projectId": (turn or {}).get("projectId") or "",
        "worldId": (turn or {}).get("worldId") or "",
        "parentTool": (tool or {}).get("tool"),
        "parentToolRunId": (tool or {}).get("runId"),
        "depth": 1 if tool else 0,
    }


def begin_turn(
    session_id: str,
    question: str,
    agent: str,
    request_body: dict,
    *,
    entry: str = "",
    project_id: str = "",
    world_id: str = "",
) -> dict[str, Any]:
    """一次对话开始（前端发来一条提问）。整包请求原文入库。

    ``entry`` 记录这次对话是从哪扇门进来的（``ChatWithMetrics`` 老问数入口 /
    ``StreamAnalyze`` 深度分析入口）。同一个 Agent 现在有多个入口，不记入口
    就无法解释同一条会话里为什么走了不同的流程。
    """
    _purge_old_files()
    sid = session_id or ORPHAN_SESSION
    _turn_seq[sid] = _turn_seq.get(sid, 0) + 1
    turn = {
        "sessionId": sid,
        "turnId": f"turn-{uuid4().hex[:12]}",
        "turnSeq": _turn_seq[sid],
        "agent": agent,
        "projectId": project_id,
        "worldId": world_id,
        "startedAt": time.time(),
    }
    _turn_ctx.set(turn)
    _write({
        "type": "turn_start",
        "ts": turn["startedAt"],
        "seq": next(_seq),
        "sessionId": turn["sessionId"],
        "turnId": turn["turnId"],
        "turnSeq": turn["turnSeq"],
        "agent": agent,
        "projectId": project_id,
        "worldId": world_id,
        "entry": entry,
        "question": question,
        # 前端发过来的整包原文（message / history / context / pageContext 全在里面）
        "requestBody": request_body,
    })
    return turn


def record_flow_step(
    step: str,
    title: str,
    detail: dict[str, Any] | None = None,
    *,
    produced_by: str = "",
) -> None:
    """记一条由**代码**执行的流程步骤（路由判定 / 闸门判定 …）。

    模型调用与工具执行由旁路回调自动记录，但纯代码跑出来的步骤回调看不见。少了这一条，
    日志里会出现"问题进来 → 直接开始调模型"的断层，读日志的人无从判断这次为什么走了
    这条路。

    落的是**事实、不是形容词**：``executedBy`` 恒为 ``code``（这个函数只用于代码步骤，
    模型跑的步骤走 ``llm_call`` 记录，不从这里进），``recordedAt`` 由调用栈现取——
    哪一行写的这条日志就是哪一行，改了代码日志跟着变，不会出现日志说一套代码做一套。
    ``produced_by`` 由调用方写明真正做判定的那个函数，便于顺着日志跳回代码。
    """
    turn = _turn_ctx.get()
    _write({
        "type": "flow_step",
        "ts": time.time(),
        "seq": next(_seq),
        **_ctx_fields(),
        "step": step,
        "title": title,
        # 这一步是谁跑的：代码。模型跑的会在时间线上以「模型调用」单独出现一条。
        "executedBy": "code",
        "producedBy": produced_by,
        "recordedAt": _caller_site(),
        "detail": _json_safe(detail or {}),
    })
    if turn is None:
        logger.debug("raw_llm_log.flow_step_without_turn", step=step)


def _caller_site() -> str:
    """取"谁写的这条记录"：文件:行 函数名。取不到就留空，不编。"""
    try:
        frame = sys._getframe(2)
    except (ValueError, AttributeError):
        return ""
    code = frame.f_code
    try:
        path = str(Path(code.co_filename).relative_to(_SRC_ROOT))
    except ValueError:
        path = code.co_filename
    return f"{path}:{frame.f_lineno} {code.co_name}"


def end_turn(status: str = "done", error: str | None = None) -> None:
    """一次对话结束。"""
    turn = _turn_ctx.get()
    if turn is None:
        return
    now = time.time()
    _write({
        "type": "turn_end",
        "ts": now,
        "seq": next(_seq),
        "sessionId": turn["sessionId"],
        "turnId": turn["turnId"],
        "turnSeq": turn["turnSeq"],
        "agent": turn["agent"],
        "projectId": turn.get("projectId", ""),
        "worldId": turn.get("worldId", ""),
        "status": status,
        "error": error,
        "latencyMs": int((now - turn["startedAt"]) * 1000),
    })
    _turn_ctx.set(None)


def record_sse_event(event: dict) -> None:
    """记一条真正发回前端的 SSE 事件原文（出口侧数据流）。"""
    turn = _turn_ctx.get()
    if turn is None:
        return
    _write({
        "type": "sse_event",
        "ts": time.time(),
        "seq": next(_seq),
        "sessionId": turn["sessionId"],
        "turnId": turn["turnId"],
        "turnSeq": turn["turnSeq"],
        "agent": turn["agent"],
        "projectId": turn.get("projectId", ""),
        "worldId": turn.get("worldId", ""),
        "event": event,
    })


# ────────── 旁路回调：挂在模型 / 工具上，只观测不干预 ──────────


class RawLlmCallbackHandler(AsyncCallbackHandler):
    """LangChain 回调：把每次模型调用、每次工具执行的原文落盘。

    挂载点在模型实例与工具实例的 ``callbacks`` 字段上，因此**不管是主控循环、
    LangGraph 内部节点，还是 Agent 内部子生成器**（起口径 / 下钻推荐 / 归因解释 /
    意图解析 / 追问建议 …）调的模型，都会被记录。
    """

    #: 回调自身异常不外抛（LangChain 语义），避免观测拖垮主链路
    raise_error: bool = False

    def __init__(self) -> None:
        super().__init__()
        self._active: dict[str, dict[str, Any]] = {}
        self._lock = Lock()

    # —— 模型调用 ——

    async def on_chat_model_start(
        self,
        serialized: dict[str, Any],
        messages: list[list[Any]],
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        self._start(run_id, parent_run_id, serialized, tags, metadata, kwargs,
                    inputMessages=[_json_safe(m) for batch in messages for m in batch])

    async def on_llm_start(
        self,
        serialized: dict[str, Any],
        prompts: list[str],
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        """纯文本补全型调用（非 chat 模型）也一并记录。"""
        self._start(run_id, parent_run_id, serialized, tags, metadata, kwargs,
                    inputPrompts=list(prompts))

    def _start(
        self,
        run_id: UUID,
        parent_run_id: UUID | None,
        serialized: dict[str, Any],
        tags: list[str] | None,
        metadata: dict[str, Any] | None,
        kwargs: dict[str, Any],
        **payload: Any,
    ) -> None:
        rec = {
            "type": "llm_call",
            "seq": next(_seq),
            "runId": str(run_id),
            "parentRunId": str(parent_run_id) if parent_run_id else None,
            "startedAt": time.time(),
            **_ctx_fields(),
            **payload,
            # 真正发给模型的调用参数原文：模型名、温度、绑定的工具 JSON Schema 全在里面
            "invocationParams": _json_safe(kwargs.get("invocation_params")),
            "serialized": _json_safe(serialized),
            "tags": list(tags or []),
            "metadata": _json_safe(metadata),
            "extraKwargs": _json_safe(
                {k: v for k, v in kwargs.items() if k != "invocation_params"}
            ),
        }
        with self._lock:
            self._active[str(run_id)] = rec

    async def on_llm_end(self, response: Any, *, run_id: UUID, **kwargs: Any) -> None:
        self._finish(run_id, status="ok", output=_dump_llm_result(response))

    async def on_llm_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self._finish(run_id, status="error", output=None, error=f"{type(error).__name__}: {error}")

    def _finish(self, run_id: UUID, status: str, output: Any, error: str | None = None) -> None:
        with self._lock:
            rec = self._active.pop(str(run_id), None)
        if rec is None:
            return
        now = time.time()
        rec["finishedAt"] = now
        rec["ts"] = now
        rec["latencyMs"] = int((now - rec["startedAt"]) * 1000)
        rec["status"] = status
        rec["output"] = output
        rec["error"] = error
        rec["model"] = _model_name(rec, output)
        rec["tokens"] = _usage(output)
        _write(rec)

    # —— 工具执行 ——

    async def on_tool_start(
        self,
        serialized: dict[str, Any],
        input_str: str,
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        inputs: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        name = (serialized or {}).get("name") or "(未知工具)"
        rec = {
            "type": "tool_call",
            "seq": next(_seq),
            "runId": str(run_id),
            "parentRunId": str(parent_run_id) if parent_run_id else None,
            "startedAt": time.time(),
            **_ctx_fields(),
            "tool": name,
            # 模型发起这次调用时给的 id（LangChain 随回调传入）：没有它，同一步里并行的
            # 多个调用无法与模型输出里的 tool_calls 逐一对上。
            "toolCallId": kwargs.get("tool_call_id"),
            "inputStr": input_str,
            "inputs": _json_safe(inputs),
            "serialized": _json_safe(serialized),
            "tags": list(tags or []),
            "metadata": _json_safe(metadata),
        }
        with self._lock:
            self._active[str(run_id)] = rec
        # 工具执行期间发生的模型调用 = 该工具的子调用（contextvar 随 task 复制，天然隔离）
        _tool_ctx.set({"tool": name, "runId": str(run_id)})

    async def on_tool_end(self, output: Any, *, run_id: UUID, **kwargs: Any) -> None:
        self._finish_tool(run_id, status="ok", output=_json_safe(output))

    async def on_tool_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self._finish_tool(run_id, status="error", output=None,
                          error=f"{type(error).__name__}: {error}")

    def _finish_tool(
        self, run_id: UUID, status: str, output: Any, error: str | None = None
    ) -> None:
        with self._lock:
            rec = self._active.pop(str(run_id), None)
        cur = _tool_ctx.get()
        if cur and cur.get("runId") == str(run_id):
            _tool_ctx.set(None)
        if rec is None:
            return
        now = time.time()
        rec["finishedAt"] = now
        rec["ts"] = now
        rec["latencyMs"] = int((now - rec["startedAt"]) * 1000)
        rec["status"] = status
        # 工具返回原文（未经任何精简；喂回模型的版本另见下一次 llm_call 的入参）
        rec["output"] = output
        rec["error"] = error
        _write(rec)


def _dump_llm_result(response: Any) -> Any:
    """完整导出模型返回。

    直接 ``LLMResult.model_dump()`` 会按基类 ``BaseMessage`` 序列化，把 ``tool_calls`` /
    ``usage_metadata`` 这些子类字段吞掉；这里逐条对消息对象自己 dump，保证一字不丢。
    """
    generations = getattr(response, "generations", None)
    if generations is None:
        return _json_safe(response)
    dumped: list[list[dict[str, Any]]] = []
    for batch in generations:
        rows: list[dict[str, Any]] = []
        for gen in batch or []:
            row = {
                "text": getattr(gen, "text", None),
                "generation_info": _json_safe(getattr(gen, "generation_info", None)),
                "type": type(gen).__name__,
            }
            msg = getattr(gen, "message", None)
            if msg is not None:
                row["message"] = _json_safe(msg)
            rows.append(row)
        dumped.append(rows)
    return {
        "generations": dumped,
        "llm_output": _json_safe(getattr(response, "llm_output", None)),
        "run": _json_safe(getattr(response, "run", None)),
        "type": type(response).__name__,
    }


def _model_name(rec: dict[str, Any], output: Any) -> str:
    params = rec.get("invocationParams") or {}
    if isinstance(params, dict) and params.get("model"):
        return str(params["model"])
    if isinstance(params, dict) and params.get("model_name"):
        return str(params["model_name"])
    if isinstance(output, dict):
        meta = output.get("llm_output") or {}
        if isinstance(meta, dict) and meta.get("model_name"):
            return str(meta["model_name"])
    return ""


def _usage(output: Any) -> dict[str, Any] | None:
    """从模型返回里捞 token 用量（捞不到就留空，不猜）。"""
    if not isinstance(output, dict):
        return None
    llm_output = output.get("llm_output")
    if isinstance(llm_output, dict) and isinstance(llm_output.get("token_usage"), dict):
        return llm_output["token_usage"]
    for batch in output.get("generations") or []:
        for gen in batch or []:
            msg = (gen or {}).get("message") if isinstance(gen, dict) else None
            if isinstance(msg, dict) and isinstance(msg.get("usage_metadata"), dict):
                return msg["usage_metadata"]
    return None


_handler: RawLlmCallbackHandler | None = None


def raw_llm_handler() -> RawLlmCallbackHandler:
    """全局单例回调（重复挂载同一个实例不会重复记录）。"""
    global _handler
    if _handler is None:
        _handler = RawLlmCallbackHandler()
    return _handler


def attach(target: Any) -> None:
    """把旁路回调挂到一个模型实例或工具实例上（幂等）。"""
    handler = raw_llm_handler()
    try:
        existing = list(getattr(target, "callbacks", None) or [])
        if any(cb is handler for cb in existing):
            return
        target.callbacks = [*existing, handler]
    except Exception as e:  # noqa: BLE001 — 挂不上就退化为不记录，不影响主链路
        logger.warning("raw_llm_log.attach_failed", target=str(type(target)), error=str(e))


def attach_all(targets: Any) -> None:
    """批量挂载（工具列表等）。"""
    for t in targets or []:
        attach(t)


# ────────── 只读：按会话 / 对话 / 调用还原 ──────────


def configure_remote_storage(storage: RawLogRemoteStorage | None) -> None:
    """注入远端日志存储；传 ``None`` 恢复纯本地模式。"""
    global _remote_storage
    _remote_storage = storage


def _scope_matches(record: dict[str, Any], project_id: str, world_id: str) -> bool:
    if project_id and record.get("projectId") != project_id:
        return False
    return not world_id or record.get("worldId") == world_id


def _iter_records(
    days: int,
    *,
    project_id: str = "",
    world_id: str = "",
) -> list[dict[str, Any]]:
    """读最近 ``days`` 天的记录（按写入顺序）。"""
    out: list[dict[str, Any]] = []
    now = time.time()
    for i in range(max(days, 1) - 1, -1, -1):
        f = _log_file(now - i * 86400)
        if not f.exists():
            continue
        try:
            with f.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                        if _scope_matches(record, project_id, world_id):
                            out.append(record)
                    except ValueError as e:
                        logger.debug("raw_llm_log.bad_line", error=str(e))
        except OSError as e:
            logger.warning("raw_llm_log.read_failed", file=str(f), error=str(e))
    if _remote_storage is not None:
        try:
            out.extend(_remote_storage.iter_records(
                days, project_id=project_id, world_id=world_id
            ))
        except Exception as e:  # noqa: BLE001 — 远端观测失败不影响主链
            logger.warning("raw_llm_log.remote_read_failed", error=str(e))
    deduplicated: dict[str, dict[str, Any]] = {}
    for record in out:
        identity = str(record.get("recordId") or json.dumps(
            record, ensure_ascii=False, sort_keys=True, default=str
        ))
        deduplicated[identity] = record
    return sorted(
        deduplicated.values(),
        key=lambda record: (record.get("ts", 0), record.get("seq", 0)),
    )


def list_sessions(
    agent: str = "",
    days: int = 7,
    limit: int = 100,
    *,
    project_id: str = "",
    world_id: str = "",
) -> list[dict[str, Any]]:
    """会话列表（新 → 旧）：每个会话有几次对话、几次模型调用、用了多少 token。"""
    sessions: dict[str, dict[str, Any]] = {}
    for r in _iter_records(days, project_id=project_id, world_id=world_id):
        # 无主记录**不再**豁免 Agent 过滤。豁免的本意是"别让它彻底消失"，代价却是
        # 每个 Agent 的页面都被同一坨污染：2026-08-12 真机，metric_insight 页面上
        # 真实会话全是「0 次模型调用 · 0 次工具」，而 502 次模型调用 / 8545 次工具
        # 挤成一个 `(无会话号)` 条目把它们全淹了。要看无主记录请显式传
        # ``agent=ORPHAN_AGENT``，它们不该混进任何一个真实 Agent 的视图。
        if agent and r.get("agent") != agent:
            continue
        sid = r.get("sessionId") or ORPHAN_SESSION
        s = sessions.setdefault(sid, {
            "sessionId": sid, "agents": [], "startedAt": r.get("ts", 0), "lastAt": r.get("ts", 0),
            "turns": 0, "llmCalls": 0, "toolCalls": 0, "totalTokens": 0, "firstQuestion": "",
            "questions": [],
        })
        s["lastAt"] = max(s["lastAt"], r.get("ts", 0))
        s["startedAt"] = min(s["startedAt"], r.get("ts", 0))
        if r.get("agent") and r["agent"] not in s["agents"]:
            s["agents"].append(r["agent"])
        kind = r.get("type")
        if kind == "turn_start":
            s["turns"] += 1
            q = r.get("question") or ""
            s["questions"].append(q)
            if not s["firstQuestion"]:
                s["firstQuestion"] = q
        elif kind == "llm_call":
            s["llmCalls"] += 1
            usage = r.get("tokens") or {}
            s["totalTokens"] += int(usage.get("total_tokens") or usage.get("totalTokens") or 0)
        elif kind == "tool_call":
            s["toolCalls"] += 1
    items = sorted(sessions.values(), key=lambda x: x["lastAt"], reverse=True)
    return items[:limit]


def get_session(
    session_id: str,
    days: int = 7,
    *,
    project_id: str = "",
    world_id: str = "",
) -> dict[str, Any]:
    """一个会话的完整还原：对话（turn）→ 该对话下按时间排好的全部调用记录。"""
    turns: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    for r in _iter_records(days, project_id=project_id, world_id=world_id):
        if (r.get("sessionId") or ORPHAN_SESSION) != session_id:
            continue
        tid = r.get("turnId") or ORPHAN_TURN
        turn = by_id.get(tid)
        if turn is None:
            turn = {
                "turnId": tid, "turnSeq": len(turns) + 1, "agent": r.get("agent", ""),
                "question": "", "entry": "", "startedAt": r.get("ts", 0),
                "finishedAt": None, "status": "running", "latencyMs": None,
                "requestBody": None, "entries": [],
            }
            by_id[tid] = turn
            turns.append(turn)
        kind = r.get("type")
        if kind == "turn_start":
            turn["question"] = r.get("question") or ""
            turn["entry"] = r.get("entry") or ""
            turn["requestBody"] = r.get("requestBody")
            turn["startedAt"] = r.get("ts", turn["startedAt"])
            turn["agent"] = r.get("agent", turn["agent"])
        elif kind == "turn_end":
            turn["finishedAt"] = r.get("ts")
            turn["status"] = r.get("status", "done")
            turn["latencyMs"] = r.get("latencyMs")
        else:
            turn["entries"].append(r)
    for t in turns:
        # 按"开始时刻"排，父工具排在它内部子调用前面（记录是在结束时才落盘的）
        t["entries"].sort(key=lambda x: (x.get("startedAt") or x.get("ts", 0), x.get("seq", 0)))
        t["llmCalls"] = sum(1 for e in t["entries"] if e.get("type") == "llm_call")
        t["toolCalls"] = sum(1 for e in t["entries"] if e.get("type") == "tool_call")
        t["flowSteps"] = sum(1 for e in t["entries"] if e.get("type") == "flow_step")
    return {"sessionId": session_id, "turns": turns}


def session_raw_lines(
    session_id: str,
    days: int = 7,
    *,
    project_id: str = "",
    world_id: str = "",
) -> str:
    """该会话命中的原始 JSONL 行（原样导出，用于离线细看）。"""
    lines = [
        json.dumps(r, ensure_ascii=False)
        for r in _iter_records(days, project_id=project_id, world_id=world_id)
        if (r.get("sessionId") or ORPHAN_SESSION) == session_id
    ]
    return "\n".join(lines)
