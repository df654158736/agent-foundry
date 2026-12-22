# Agent Foundry · 从 GitHub 接手

Codex 从已拉取的仓库根目录开始。核对 git status --short --branch、git remote -v、git rev-parse HEAD，读 AGENTS.md 和 README.md。保留本机改动和 GitHub origin。使用 Python 3.12、uv 0.12.2、Git、OpenSSH，Windows 优先 WSL。按用户授权补齐本机工具。

1. 运行 uv sync --frozen，再运行 uv run --frozen --with pytest python -m pytest -q tests。首次用 .venv/bin/python -m foundry quality resume 会提示未登记，不能算已通过。
2. 若用户提供了可信 SSH 主机或本机归档，用 python3 scripts/restore_snapshot.py "$SOURCE" 恢复私有材料。远程 SOURCE 形式为 用户@主机:.local/share/dingang/handoffs/foundry-cb3302d-private.zip 。只使用用户指定的主机，非默认端口用 SSH 配置别名。已有 .runs/handoff 时直接执行 python3 scripts/publish_dashboard.py verify，预期 matched。没有归档时仍可开发和运行框架测试，报告缺失的接收证据。
3. 在 .runs/handoff 读取 ENTRY.md 的项目背景及后续事项。跳过其中旧的克隆和 bundle 步骤，旧提交号仅标识私有材料来源。SPEC.md、CHECKLIST.md、设计和快照都保留在该目录。AgentGauge 的独立环境在 .runs/handoff/gauge，从那里运行 uv sync --frozen --all-packages，随后在该目录执行 `PYTHONPATH="$(git rev-parse --show-toplevel)" bash ci/guards.sh`。不要将私有文件加入 Git。
4. 打开 .runs/handoff/center.html。按私有入口安装 Playwright 后，从根目录执行 node scripts/check_dashboard.cjs "file://$PWD/.runs/handoff/center.html"。核对两种宽度、清单、历史页面和证据有效性。报告实际提交、快照、通过和未验范围。仅接收不发布，不触发原业务或部署。
5. 只有用户主动要求更新报表或明确交出时才使用 scripts/publish_dashboard.py manual 或 handoff，需先确认可信的 FOUNDRY_REPORT_STATUS_URL。缺少依赖时保留旧版。独立分支提交，用户自行创建和合并 PR。
