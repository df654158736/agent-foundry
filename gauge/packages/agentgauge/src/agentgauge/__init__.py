"""AgentGauge：面向场景的智能体系统回归与归因评测（SPEC-EVAL-001）。"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("agentgauge")
except PackageNotFoundError:
    __version__ = ""
