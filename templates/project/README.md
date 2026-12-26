# 业务智能体

先读[智能体接手与验收手册](docs/quality.md)，按实际证据更新 docs/CHECKLIST.md。启用质量校验时从发行示例参考 evals/quality.json 和 evals/probes.json。

在本目录打开 Codex，给出一个业务目标，入口见 AGENTS.md。安装 uv 0.12.2 并运行 uv sync --locked。
用 python -m foundry doctor 检查接线（通过 uv run --locked 执行 Python）。
业务入口在 business/，验收依据在 evals/，当前进度在 docs/CHECKLIST.md。命令与升级参见 docs/operations.md。

首次搭建时可直接告诉 Codex：“根据我的业务目标，按 foundry-build 写第一项工具和业务 Skill，运行 doctor，并用第一道原问核对实际交付。” 文件写法和命令见[首个能力接入示例](.agents/skills/foundry-build/references/first-capability.md)。

## 项目看板

仅在需要跟踪交付时安装。回到 Agent Foundry 发行目录，按 `scripts/delivery/GUIDE.md` 校验并安装离线包。再回到本项目运行 `delivery --version`，确认 `framework` 为 `agent`。

按[接入指南](docs/adopt.md#已有项目的交付与接续)核对清单并完成首次绑定。后续运行 `delivery status` 查看进度。运行 `delivery dashboard --no-open` 生成或核对本机看板，打开 `.delivery/dashboard/index.html`。默认共享项目只提交 `.delivery/project.json`，个人模式下整个 `.delivery/` 都留在本机。
