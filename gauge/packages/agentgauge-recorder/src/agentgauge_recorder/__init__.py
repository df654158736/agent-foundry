"""agentgauge-recorder：会话日志记录器（SPEC-EVAL-001 §7A）。

被测系统一侧引入：旁路回调自动记模型/工具调用，三处边界钩子定义"一次对话"。
只做观测、不参与执行决策；不挂载时被测系统行为完全不变。
"""

# 注意别名不能叫 coverage：会遮蔽 agentgauge_recorder.coverage 子模块本身
from .coverage import Coverage
from .coverage import current as coverage_now
from .coverage import declare as declare_coverage
from .raw_llm_log import (
    attach,
    attach_all,
    begin_turn,
    configure_remote_storage,
    end_turn,
    get_session,
    list_sessions,
    raw_llm_handler,
    record_flow_step,
    record_sse_event,
    sanitize_for_audit,
    session_raw_lines,
)

__all__ = [
    "Coverage",
    "attach",
    "attach_all",
    "begin_turn",
    "configure_remote_storage",
    "coverage_now",
    "declare_coverage",
    "end_turn",
    "get_session",
    "list_sessions",
    "raw_llm_handler",
    "record_flow_step",
    "record_sse_event",
    "sanitize_for_audit",
    "session_raw_lines",
]
