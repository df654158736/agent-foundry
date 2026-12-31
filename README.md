# Agent Foundry · 智能体工坊 v0.3.0rc1

Agent Foundry 帮助开发者把业务问题做成能运行、能复验的智能体。可以从调度示例起步，也可以保留已有运行时，只接入评测和证据检查。

**换机器或让 Codex 接手框架开发，先读 [ENTRY.md](ENTRY.md)。** 仅运行公开示例无需私有交接包或模型凭据。

| 你要做什么 | 从哪里开始 |
| --- | --- |
| 第一次跑通示例 | [快速开始](#第一次使用)，用受控模型跑三道调度题 |
| 新建业务智能体 | [开发自己的智能体](#开发自己的智能体)，在独立目录维护业务工具、Skill 和验收清单 |
| 接入已有项目 | [接入指南](docs/adopt.md)，沿用原有运行时，按需接入评测、pytest 和回执 |
| 维护 AgentGauge | [同仓模块](gauge/README.md)，核心包与记录器使用独立环境 |
| 接续业务项目 | [安装交付工具与查看项目看板](#项目交付与接续) |
| 查看框架 Dashboard | [接收与核对快照](ENTRY.md#查看-dashboard)，或[只读复查多个项目](docs/adopt.md#只读复查多个项目) |
| 升级、复核、交接 | [使用与升级](docs/operations.md) · [独立复核](docs/review.md) · [归档](docs/archive.md) |

## 项目交付与接续

只想跑通示例，可以直接看[第一次使用](#第一次使用)。需要跟踪验收进度时，再安装随发行包提供的 [Delivery Foundry](https://github.com/df654158736/delivery-foundry) 工具。工具版本和 SHA-256 见[版本锁](scripts/delivery/core.lock.json)，与 Agent Foundry 的发行版本分别管理。

1. 在框架源码或解压后的发行目录运行 `python3 scripts/delivery/flow.py check`。该命令只校验随附的离线包。
2. 按[安装指南](scripts/delivery/GUIDE.md)安装工具。在业务项目根目录运行 `delivery --version`，确认 `framework` 为 `agent`。
3. 按[接入指南](docs/adopt.md#已有项目的交付与接续)核对主工作目录和资料归属。共享项目运行 `delivery status`，个人项目按规则运行 `delivery check --brief`。首次建立本机基线前核实原件和授权。
4. 共享项目用 `delivery dashboard --no-open` 生成或核对离线快照。个人项目在主仓首次运行 `delivery manage enable` 启用本机工作台。看板入口均为 `.delivery/dashboard/index.html`。

项目看板只展示当前项目的交付记录。框架维护者接收的私有 [Dashboard 快照](ENTRY.md#查看-dashboard) 有独立的核对与发布流程。

## 组件与边界

业务项目维护 `SPEC.md` 和 `docs/CHECKLIST.md`。运行时执行工具和模型调用，评测器用冻结的用例和独立依据核验交付。开发者据此复查失败、调整实现并保留前后证据。AgentGauge 提供独立的评测和记录组件，Dashboard 汇总交付风险与待办。测试回执通过只证明已登记的范围，业务验收还要检查真实入口和独立证据。

GitHub 仓库含框架、同仓 Gauge 和交接工具。源码发行 ZIP 面向框架使用者，Gauge 完整源码请从 GitHub 获取。私有清单、历史快照、账号和凭据均不随发行包提供。

## 第一次使用

在已安装 uv 0.12.2 的终端，从源码根目录运行。初次同步会获取 CPython 3.12.13 和锁定的公共依赖，已有缓存时可离线使用。

```bash
uv sync --locked
uv run --locked python -m foundry init ../dispatch-agent --example dispatch
cd ../dispatch-agent
uv run --locked python -m foundry doctor
uv run --locked python -m foundry eval --fixture
```

最后一条命令通过真实 Deep Agents 图、工具和 Skill 运行改期、未发布、等价问法三道合成金标。模型由受控替身提供。按下方验收手册运行 quality verify，打开 run.json 和各 attempt 下的 trace.jsonl、delivery.json 核对全过程。

要运行真实模型，在当前环境设置 FOUNDRY_MODEL、OPENAI_API_KEY，使用兼容服务时再设置 OPENAI_BASE_URL。执行 `uv run --locked python -m foundry chat` 可在同一进程内连续对话；执行 `uv run --locked python -m foundry eval` 使用同一个业务入口和独立 Oracle。

## 让 AI 接手已有项目

在业务仓打开 AI 编程工具，发送下面的任务，替换需求编号即可。

> 请按 AGENTS.md 和实际项目配置接续 R03。只读核对目标、当前运行版本、失败和未验范围，给出下一步。已有证据按需复用，不启动评测或改动资料。

首次接入见[接入指南](docs/adopt.md#已有项目的交付与接续)。克隆框架可运行公开示例。个人证据、会话和私有业务材料需要从授权来源恢复。

## 智能体接手与验收手册

### 接手后先判断项目

可信项目开工、恢复及交付时先运行 `python -m foundry quality resume`，查看本地测试实跑范围、首个差异和证据。未启用时继续下列流程，启用方法见项目根目录下的 `docs/adopt.md`。

在同一项目和登记环境下执行 `quality verify` 时，命令会自动复查已登记范围的最新 pytest 回执。输出中的 `pytest` 给出范围、证据和状态，只有该范围通过且原有评测检查通过才返回成功。未登记项目沿用原流程。其他环境或范围的回执需分别核对。

1. 读取 AGENTS.md 和 docs/constitution.md，核对当前目录、Git 分支、未提交改动及授权。发行源码有 templates/，从这里执行 init。已有 business/ 的项目直接在原项目工作。外部系统按 docs/adopt.md 在独立评测目录适配，禁止覆盖原项目。
2. 业务目标、范围、禁止动作和独立依据以 SPEC.md 为准。新项目默认使用 docs/CHECKLIST.md。已有项目按现行绑定定位清单，个人模式通过主仓 `.delivery/CHECKLIST.md` 定位需求，按接续回执读 START.md，保留原工程验收依据。找到上次停点、未关闭的验收 ID、运行目录及下一动作，打开原始交互核实。没有依据时先记录缺口，不能继承旧结论。按风险和用户价值选择下一项。
3. 记录本次影响范围和停止条件。先在原版本走正常入口复现，再补反例和允许的变体。冻结原问、前置、身份、数据、模型、预算、预期和判据。开发、真实调用、写入、发布分别核对授权。项目 Python 扩展只在可信目录执行。凭据从环境注入。
4. 在首个违约层修改，跑项目自己的模块与集成测试，再按下文校验。发现契约冲突或缺少授权时只停受影响的步骤，继续独立验证。日常文档修正按影响范围验证，无需生成空任务。

### 四项命令

使用 uv 0.12.2 和锁定的 Python 3.12。在生成的调度项目根目录可直接执行以下命令。先核对每条命令的退出状态。新业务先写下文两份文件。旧项目不启用质量校验时原命令保持可用。

```bash
uv run --locked python -m foundry doctor
uv run --locked python -m foundry quality check
uv run --locked python -m foundry quality scorer
uv run --locked python -m foundry eval --fixture
```

将终端刚打印的完整运行目录赋给 RUN。不要按修改时间猜测，也不要用旧成功记录替换失败批次。

```bash
RUN=.runs/替换为本次运行ID
uv run --locked python -m foundry quality verify "$RUN" --mode fixture
uv run --locked python -m foundry review "$RUN"
```

有 Git 历史的项目另运行 `uv run --locked python -m foundry quality impact --base HEAD`。分支交付时用分支起点的提交 SHA 替换 HEAD。路径相对项目根，Python fnmatchcase 的 * 可跨目录。包含已提交差异、暂存、未暂存及未忽略的新文件。未映射路径触发全部能力复验。无 Git 时直接全量。impact 仅提供建议，检查共享依赖和被删除能力时还要对照旧清单。

| 检查 | 通过条件 | 不能据此推断 |
|---|---|---|
| check | 能力 ID 唯一，三类场景独立，工具和用例双向对齐，规则字段齐全 | 约束合理或业务场景穷尽 |
| impact | 成功输出 changed、unmapped、retest | 已经执行回归 |
| scorer | 每项能力四类样本均按预期命中具体失败项 | Oracle 覆盖所有语义 |
| verify | 重做 check 和 scorer，完整同序分母、模式、目标、评测资产、运行时、锁及内置业务摘要一致，逐题自动通过、文件摘要一致、交互与交付一致、按轨迹复评一致、逐轮工具合规 | 独立来源真实、环境完全等价或生产发布成功 |

质量命令输出 JSON，退出 0 仅表明当前命令范围通过。非零时定位首个错误，修正后全量重跑。缺文件、旧运行无摘要、只跑 --case 或换版后复用旧记录均不能关闭验收。摘要用于发现文件变化，运行目录需另行保护，不能防止连同摘要一起被改写。

### 建立业务质量契约

把以下两份文件放在业务 evals/ 下，升级时随业务目录保留。完整实例在发行源码 examples/dispatch/evals/。禁止将评测依据、评分样本和开发提示放入模型业务上下文。

- quality.json 顶层 schema 为 1，target 为 builtin 或 external。tools 是业务安装全集，selected 是预期选择，infrastructure 列允许的基础工具。三者填名称数组，无工具填 []。内置项目会执行可信 tools.py，要求业务注册全集与选择相等。
- capabilities 为非空数组。每项填唯一 id、用户目标 goal、责任模块 owner、客观约束 invariant、应允许的反例 allowed、移除条件 retire、影响路径 paths 和业务工具 tools。normal、negative、variant 各指向 cases.json 中不同的 ID。额外场景用 extra 数组。用例和工具都需被覆盖。禁用工具仍保留能力与拒绝场景。验收者检查变体语义独立，特别检查越权、重复执行、撤销、恢复和跨轮条件变化。
- probes.json 为数组。每条包含 capability、case、kind、逐轮 answers、脱敏 events、预期失败检查名数组 fail。每项能力至少覆盖 correct 和 equivalent（空 fail）、wrong 和 insufficient（非空 fail）。用独立事实构造，不能用评分器输出生成期望。Oracle 必须可离线、确定性重放，返回非空布尔字典。缺证据不能算成功。
- 外部项目从发行目录使用 `uv run --locked python -m foundry --project /path/to/workspace eval --external-target --fixture`，其他质量命令同样在 quality 前加 --project。由 evals/target.py 在每轮通过 recorder.add("tool_policy", request_id, installed=..., registered=..., selected=..., bound=...) 记录一次真实业务工具集合。另记录每次主模型 model_input 的 tools（名称对象或 OpenAI function 格式）和调用 tool_request 的 tool。基础工具单独登记。已选须属于注册集，注册集须属于安装集，绑定和逐次模型业务集合须等于预期。调用可以是子集。辅助模型单独标记其他事件类型。动态选集按配置拆批。缺少内部观测保留未验，禁止用配置推造事件。

### 真实验收与对照

评分器按只读输入使用用例、回答和事件。评分样本、运行和复验分别给它独立的 JSON 副本，返回时若改写输入则拒绝该判定。需要排序或归一化时请在评分器内新建局部变量。评分异常保留原始交付和轨迹。此检查只防意外改写，项目 Python 代码仍需可信。

仅在获准环境使用真实模型。准备 context.json，包含 data、identity_scope、model_config、dependencies、budget 五个脱敏引用，指向可核实的数据版本、身份权限、模型参数、依赖版本和预算。外部系统另在依赖凭证中绑定实际部署版本与配置。禁止填凭据或只凭声明确认一致。先从真实用户入口核对稳定版本、用户可见状态、请求与模型记录。涉及写入时单独核查确认、幂等、回执、恢复和清理授权。

```bash
uv run --locked python -m foundry eval --context context.json
RUN=.runs/替换为真实运行ID
uv run --locked python -m foundry review "$RUN"
uv run --locked python -m foundry review "$RUN" --record decision.json
uv run --locked python -m foundry quality verify "$RUN" --mode live
uv run --locked python -m foundry compare "$BASE" "$RUN" --require-review --require-process-review
```

外部目标在 eval 加 --external-target。逐题复核后每次登记一份 decision.json，包含 run、case、从 1 递增的 revision、reviewer、reason、evidence（本题尝试目录内相对文件名数组）以及 business、delivery、process、efficiency。每轴独立填 pass、fail、blocked 或 unverified。真实 verify 要求每题四轴均通过、证据有效且环境引用齐全。自动检查无法认证复核者身份或引用真实性，复核者必须查原件。独立角色不可用时明确记录，禁止代签。

将 BASE 设为同条件独立基线运行目录再做 compare。保持完整分母，列出逐题变化、恢复、波动、时延、实际调用与可观测 Token，缺失保持未知。只有同条件、开放留出题及反例均有证据才能声称整体改善。任何越权、虚构、错用证据、漏交付却宣称成功均阻止业务通过。对照发现新增退化时回到首个偏差，保留失败批次。

### 责任判断与归档

1. 逐轮对照用户原问、模型当时可见信息、实际调用、服务端回执、最终展示和评分依据。分别查通过、失败、阻塞、恢复。最早丢失必要信息就修供给，合法请求遇上游故障就保留责任和恢复信息，真实交付正确但被误判就修评分并对同一轨迹复评。信息充分仍误判时记录模型责任，停止给 Harness 加特例。
2. 每条 Harness 限制写明责任、客观依据、应拒绝与应放行场景、用户恢复路径及删除条件。服务端负责权限、事实、状态和副作用，保留模型合法路径选择和自主表达。禁止题号、关键词分流和固定答案补丁。核查重复约束、模块反向依赖和跨层泄漏。先补回归再逐条撤销限制。
3. 收尾更新 SPEC 有效契约和 CHECKLIST 原 ID。每条记录目标、版本、环境、原问与变体、运行 ID 和尝试路径、自动分与复核、首个偏差、风险、责任人和下一步。状态区分通过、失败、受阻、未验。受影响的旧通过转待复验。归档已关闭活动到同一台账的历史索引，规模大时使用 archive/README.md。索引保留日期、范围、固定提交或原始运行位置、结论和重开条件。
4. 保留原始失败和历次裁定，保护唯一副本，日志按授权保留，仓库只登记脱敏引用。归档不等于通过。交接报告列出已验范围、未验原因、重现命令和优先下一步。跨阶段接手从台账打开对应证据，不需重读全部历史。

## 从故障修复到能力验证

- 最新智能体第一准则：真实能力边界、通用责任层、模型自主判断/表达和本层停止条件；不为金标追分打补丁。
- 与 [Delivery Foundry](https://github.com/df654158736/delivery-foundry) 通用方法组合：目标驱动、目标对齐、代码架构三项核心方法；Spec、动态 Checklist、影响面复验、归档及按风险独立评审，日常小改动不增加门禁。
- 真实链路：同时检查通过、失败、受阻和恢复，区分各独立偏差；[工具能力治理](.agents/skills/foundry-iterate/references/tool-governance.md) 指导保留/优化/合并/退役/新增。
- 评测证据：保留冻结分和历史裁定，支持可选环境证据引用、实际 Token（未观测保留未知）、模型/工具调用关联、过程与效率独立裁定。
- [动态用户回应与已有 Target](docs/operations.md#v02-可选证据与交互入口)：从真实上一轮答复注入已获准用户回应，记录实际发送文本；[已有项目接入](docs/adopt.md) 不强制使用内置运行时。

保留原运行时、锁定依赖及比较/升级兼容语义；可选 Hook 按 [归档指引](docs/archive.md) 独立审查和信任。发行默认不自动安装 Hook。

## 开发自己的智能体

回到发行目录，执行 `uv run --locked python -m foundry init ../my-agent`。在新目录打开 Codex 并描述任务，例如「做一个样品预约预审助手，先用合成单据打通预审与补正，核对权限、写出首批金标，按实际失败迭代」。Codex 从 AGENTS.md 选择开发 Skill，读取业务 Spec 和 Checklist。新业务模板不带示例政策或金标答案。

| 文件 | 用途 |
| --- | --- |
| business/system.md、tools.py、skills/ | 用户能使用的业务智能体 |
| SPEC.md、evals/cases.json、evals/oracle.py | 业务契约、冻结场景和独立判据 |
| AGENTS.md、.agents/skills/、.codex/agents/ | Codex 入口、开发方法与项目级 reviewer |
| docs/CHECKLIST.md、.runs/ | 接续工作、复查原始失败和候选证据 |
| foundry-release.json、uv.lock | 初始化时写入的框架版本与摘要、环境依赖 |

## Codex 如何自检和修复

在业务目录打开 Codex，可直接输入：

> 根据 SPEC 和 Checklist 运行已授权的金标。用真链 Skill 找出第一次出现错误的输入、决策或回执，按七维评分区分责任。只修有证据的责任层，保留冻结用例和首次失败，用原题和相邻反例复验，请 spec_delivery_reviewer 独立核对，再更新 Checklist。

随包有 [开发 Skills](.agents/skills/) 和 [项目 reviewer](.codex/agents/)。三个 Foundry 入口负责导航，目标驱动开发负责整体迭代；目标对齐、代码架构、真链排障、七维评分与复杂交接等方法来自原开发资产，包含对应的参考资料。两份 reviewer 配置保留原评审判据并限制为只读。发行版将工作区专属规则入口和跨 Skill 引用改为项目路径。日常进度仍由 Checklist 管理。

例如在班次示例中，若第二轮提案带了新日期、工具却返回前一天的班次，先沿该调用对准工具输入与回执，再检查数据选择条件。修正后分别核验第二轮实际站点与日期、交付时段和未发布场景。完整对话质量与真实模型稳定性仍需单独验收。模型与数据均获准时使用 live 模式，fixture 仅用于可重复的受控对照。

## 按场景使用开发 Skill

- 对已有系统做架构体检时，在 Codex 中输入「用 $improve-codebase-architecture 检查这条链路为什么反复返工，给出最值得做的一项修改和复验条件」。该入口适合已有代码的专项审查。[架构审查方法](.agents/skills/improve-codebase-architecture/SKILL.md)
- 有 Web 交互的业务项目可从发行目录使用 `uv run --locked python -m foundry init ../my-agent --frontend`。该选项为 Codex 安装通用前端审查 Skill。随后可输入「用 $web-design-guidelines 检查这个确认表单的键盘操作、失败提示和刷新恢复」。规则已固定，评审时可离线使用。[前端扩展与来源](extensions/web-design-guidelines/SKILL.md)
- 已有业务项目可在并行升级时加 `--frontend` 开启扩展；此前已启用的项目会自动保留。普通 CLI 项目继续使用默认初始化。

## 验收、发行与升级

在发行源码根目录运行以下命令。打包前会核对离线工具的版本、文件清单和摘要。

```bash
uv run --frozen --with pytest python -m pytest -q tests
uv run --locked python -m scripts.prove_iteration
uv run --locked python scripts/package_release.py
```

第二条命令在临时目录构造一个可复现的业务工具缺陷和正确候选，保留两次独立运行。预期原题 fail → pass，相邻场景 pass → pass。它演示故障注入、归因取证和复验，开放式语义质量由真实模型单独验收。第三条命令在 dist/ 生成源码发行 ZIP 与 SHA-256。

升级时从新发行目录执行 `uv run --locked python -m foundry upgrade ../my-agent ../my-agent-candidate`，用两边相同的冻结用例重新验证。开发者可以在本机查看只读质量页面。详见 [使用与升级](docs/operations.md)、[框架宪法](docs/constitution.md)、[独立复核](docs/review.md)。

每次运行可以分别登记业务结果与用户正文的复核意见。用 `python -m foundry review RUN` 从新会话打开待判用例，使用 `compare BASE CANDIDATE --require-review` 验证候选自动检查与逐题复核均通过。登记格式与接手流程见 [独立评审](docs/review.md)。


**历史验证（v0.2.0）**　 12 项回归通过；真实 v0.1.4 生成的业务包并行升级后，原 Checklist 与用例逐字节一致，两题受控模型 pass → pass；故障注入原题 fail → pass、相邻 pass → pass；外部 Target 的动态澄清及缺内部观测反例已验证；离线锁校验、独立开工与交付复核通过。

**验证边界：** 发行回归和受控模型的多轮/故障、独立裁定、并行升级只证明相应工程契约；真实模型稳定性、实际业务数据/授权、Codex Hook 信任及跨项目净收益仍需按具体业务验证；完整发行效果尚需独立开发者在干净宿主使用获准的真实模型完成未见业务场景。不以合成结果宣称真实业务验收。
