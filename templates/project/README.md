# 业务智能体

先读[智能体接手与验收手册](docs/quality.md)，按实际证据更新 docs/CHECKLIST.md。启用质量校验时从发行示例参考 evals/quality.json 和 evals/probes.json。

在本目录打开 Codex，给出一个业务目标，入口见 AGENTS.md。安装 uv 0.12.2 并运行 uv sync --locked。
用 python -m foundry doctor 检查接线（通过 uv run --locked 执行 Python）。
业务入口在 business/，验收依据在 evals/，当前进度在 docs/CHECKLIST.md。命令与升级参见 docs/operations.md。

首次搭建时可直接告诉 Codex：“根据我的业务目标，按 foundry-build 写第一项工具和业务 Skill，运行 doctor，并用第一道原问核对实际交付。” 文件写法和命令见[首个能力接入示例](.agents/skills/foundry-build/references/first-capability.md)。

## 项目看板

在已接入项目根目录执行 `delivery dashboard`。首次生成或刷新用 `delivery dashboard --refresh`，离线打开 `.delivery/dashboard/index.html`。仅共享 `.delivery/project.json`。常规搜索、上下文收集和文档扫描排除其余本机资料，仅按任务查指定索引或原件。
