# Agent Foundry · Codex 入口

从 GitHub 接手框架时先读根目录 [ENTRY.md](ENTRY.md)，保留当前 Git 远端和未提交改动。业务项目按下方业务规则接续。已有项目保留实际绑定和原件，未经授权不迁移。框架私有清单在 `.runs/handoff/CHECKLIST.md`，接收前先核实是否存在。接手仅核对已接收快照，普通对话、保存、恢复和测试不发布 Dashboard。仅用户主动要求更新或明确交出时，按入口执行发布脚本。

涉及同仓 AgentGauge 时读 `gauge/README.md`，先运行 `bash gauge/ci/guards.sh --resume` 核对最近回执，变更后再运行完整检查。交付文档改动时运行 `uv run --frozen python -m unittest discover -s tests -p test_documentation.py`，同时核对实际命令与适用范围。

接手框架先读发行 README.md 中的「智能体接手与验收手册」。

## 业务项目

生成的业务项目先读 `docs/quality.md`。已接入 evals/quality.json 的项目按手册运行 quality check、impact、scorer、verify，保留失败、未验项和真实证据。没有 Git 历史时做全量回归。

目标是帮助开发者快速、高效、高质量地交付一个新场景的业务智能体。以真实用户任务的结果、完成时间和返工判断设计价值。

1. 读 `docs/constitution.md`。看到 `business/` 即处于单业务项目，读取本地 `SPEC.md` 和 `docs/CHECKLIST.md` 找到已授权工作与上次停点。在发行源码目录开发新业务时先用 `python -m foundry init <新目录>` 初始化，然后在该目录工作。框架自身的源码和示例由发行维护者管理。
2. 按需读取仓库内 .agents/skills 下的 SKILL.md。新建能力用 foundry-build，场景与金标用 foundry-gold，调查失败或复验用 foundry-iterate。工具接线和依赖见 docs/operations.md。设计目标与权限取舍用 goal-aligned-design，接口与模块改造用 codebase-design；失败调查和分轴判定分别打开 debug-agent-reallink 与 agent-evaluation-scoring；复杂跨会话交接使用 session-handoff。优先从本项目 .agents/skills/<名称>/SKILL.md 打开当前发行版本。线上模型只能使用 business/ 下的业务材料与已注册工具。
需要对已有代码进行专项架构审查时，显式使用 `$improve-codebase-architecture`。启用了前端扩展的项目，在页面开发与评审时可使用 `$web-design-guidelines`。

3. 跨阶段开发、重大调整与整体优化必须读取 [.agents/skills/goal-driven-development/SKILL.md](.agents/skills/goal-driven-development/SKILL.md)，以本发行版 goal-aligned-design 第一准则为智能体专项权威，判断最有价值的下一步。普通小修改使用相称验证。 有明确目标和证据就推进。涉及新授权、业务定义冲突或不可逆操作时带依据请负责人决定。使用项目内的独立 reviewer 前核对角色可用性，见 docs/review.md。开发和发布授权分别确认。
4. 用当前版本、实际入口及独立依据验收。按真实证据更新 Checklist 状态、适用范围和下一动作；受影响既有通过转待复验，保留原历史事实。有据新增、合并或重排活动任务（不删验收 ID），撤销无收益候选不撤销目标。完成活动按 docs/archive.md 的规则使用项目归档索引登记，未关闭长期要求继续保留。临时调查仅留在对应运行中。如独立启用且信任通用项目 Hook，按其 begin/seal 真实登记阶段；未启用照常负责四步收尾，不把 Hook 回执当通过。

接手已有迭代时从总目标和 docs/CHECKLIST.md 的实际差距选择最高价值未关闭事项，打开它的 run、case 和原始证据。使用 `python -m foundry review RUN` 查逐题裁定，按 docs/review.md 登记复验并回写同一项。阶段自评后对照项目总目标选择下一动作。

首次从空业务包启动时，先读 [foundry-build](.agents/skills/foundry-build/SKILL.md) 和[首个能力接入示例](.agents/skills/foundry-build/references/first-capability.md)。按用户真实问题选择一个可独立核验的工作切片，在业务目录写工具、Skill 和系统提示，在评测目录冻结依据。先经 doctor 核对加载，再从 chat 或 eval 走通一题，将首轮运行记入 Checklist。

## 项目看板

程序维护事实和证据关联，AI 判断业务含义及验证边界，负责人决定范围、取舍和签收。个人工作台按需求编号接续，优先读 START.md，按需查未结项和原始证据。按[接入指南](docs/adopt.md#已有项目的交付与接续)核对主工作目录、框架归属与原件。首次绑定需核实来源和授权。关联工作树共用主仓资料，在当前树核对代码、执行验证。常规检索跳过本机私有目录。

- 共享模式运行 `delivery status`，以项目 Spec 和活动清单为准。
- 个人模式按项目规则运行 `delivery check --brief`。查看指定需求用 `delivery next --id R03 --brief`，明确接手换用 `--resume`，将 R03 换成实际编号。更新前读取目标需求的 revision，发生冲突先复读差异。
- `.delivery/` 下只有团队 `project.json` 可随 Git 共享。个人 `project.local.json`、会话、证据和看板保留在本机。仅按授权生成或刷新看板。
