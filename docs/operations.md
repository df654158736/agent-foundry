# 使用与升级 · 0.3.0rc1

GitHub 接手按仓库根目录 `ENTRY.md` 准备框架与 AgentGauge 各自的环境。已有业务看[接入指南](adopt.md)。生成的业务目录只承载业务所需的框架文件，维护框架和打包请回到源码根目录。

## 质量页面与证据

查看已有 Dashboard 快照无需启动服务。若要核对当前项目已登记的测试，按[多项目复查](adopt.md#只读复查多个项目)启动本机只读服务。历史快照、当前测试状态和正式业务验收分别判断。只有主动要求更新或交出交接包时才发布快照。

业务项目的[交付看板](adopt.md#已有项目的交付与接续)从项目清单生成。其工具独立安装、升级和回退。运行 `foundry upgrade` 不会更换本机的 `delivery` 命令。

## 固定技术基线

解释器由 .python-version 指定 CPython 3.12.13，uv 0.12.2 解析和验证 uv.lock。直接依赖为 Deep Agents 0.7.5、LangChain 1.4.3、LangGraph 1.2.12、langchain-core 1.6.5 和 langchain-openai 1.6.6。业务包可选择所获授权的工具调用模型，适配端点须支持 OpenAI 兼容的工具调用。使用组织模型时由开发者在进程外注入凭据。

init 创建全新独立目录，复制该发行版的运行时、锁和开发资产。脚手架没有指向开发者个人目录的依赖。首版将运行时代码随项目固定，通过版本清单检查框架文件是否漂移。升级同时验证 Python、锁、引擎和业务结果。

## CLI 与能力边界

命令前缀为 `uv run --locked python -m foundry`。

| 子命令 | 行为 |
| --- | --- |
| init DEST [--example dispatch] [--frontend] | 生成空白业务包或已填写的示例。目标须为新目录 |
| doctor | 列出解释器、框架、工具注册表、Skill 目录及模型配置存在性；不发送模型请求 |
| chat [PROMPT] | 单次提问或进程内多轮会话，输入 /quit 退出。每个会话独立 |
| eval [--case ID] [--fixture] [--out DIR] | 同一题的多轮共享会话，各题独立启动；单独运行目录持续保存实际尝试，完成后统一给退出码 |
| compare BASE CANDIDATE | 比较两次同题同模式运行的自动检查结果；拒绝复用同一次尝试或混用不同判据 |
| upgrade OLD NEW [--frontend] | 从新发行目录创建并行候选；可增选前端 Skill，已启用的前端 Skill 自动保留。目标已有文件时停止，旧项目保持可运行 |

0 表示命令完成且适用的自动检查通过，1 表示已评测且有失败或错误，2 表示输入、环境或依赖不满足。模型依赖错误与业务断言失败在每次尝试内分别记 error 和 fail。进程被中断时 run.json 保留 running 及已完成尝试；新运行另取 ID。真实运行前用 doctor 检查环境，随后用一题验证实际模型和依赖接线。

图通过内存 checkpoint 支持同进程会话；跨进程重启后的业务恢复需在具体宿主接持久存储并实测。运行时仅挂载该业务的 skills/，经工具读取，挂载区域禁止写入。其余临时文件在会话内存中；项目根、开发规则和 Oracle 不挂载。Python 业务工具是本机可信程序，可以访问业务依赖，权限与副作用由工具所有者控制。

## 评测与证据

使用已脱敏、获准记录的用例与模型可见资料。eval 会保存完整问题、模型输入、工具 schema、提案、业务工具回执与答复。trace 文件留在本机的独立运行目录，发布 ZIP 排除运行记录。将底层实发证据与独立真值通过业务回执的引用关联；回调层的入参不证明远端已经成功执行。外部数据变化、采样配置、身份及权限须另行核对并冻结。自动对照只能检查记录中的条件。

每个 attempt 附带 AgentGauge 0.4.0.dev10 Trace 结构的 agentgauge-trace.json，包含原始事件、逻辑轮次、工具调用、用户答复及运行耗时；业务检查仍在 run.json。组织内完整 runner、recorder、封存与在线发布属于可选集成，公共源码包不分发内部 wheel。这是一份 Trace 交换产物，不等价于 AgentGauge 平台已封存的完整 Run。

使用受控模型可在无密钥环境检查安装、Skill 加载、工具分派、状态与证据链。开发者在 evals/simulation.py 中实现 make_model() 供 --fixture 使用，真实模型路径不会导入该文件。模型上线质量须实际运行并复核完整交付。逐题复核意见记录在对应尝试的 reviews/ 中，Checklist 跟踪发现、责任和下一动作。

## 升级与回退

共享项目先保存当前冻结运行和项目绑定。由新版 upgrade 验证旧发行清单与接入契约，拷贝 business/、evals/、SPEC.md、docs/CHECKLIST.md、业务 README 和共享绑定到新候选。框架定制、未知额外文件及业务符号链接需要先审阅，以免丢失原工作。旧运行、Git 历史、环境文件和虚拟环境保留在原目录。复验时从各自目录启动，保持数据版本、模型、权限和用例可比，同时核对性能与相邻回归。切回旧目录即可回退。变更公共接入契约的下一主版本应先提供迁移说明，并用实际旧项目做升级测试。

个人模式的绑定依赖本机清单。为避免把个人配置复制到 Git 可跟踪的位置，自动升级会在创建候选前停止。请先备份整个 `.delivery/`，在独立副本中核对迁移范围和 Git 忽略规则，保留原项目供回退。旧版根目录的 `CHECKLIST.md` 沿用原路径，升级不会自动启用看板。

开发用 Skill 和 reviewer 工作在 Codex 项目作用域；实施时核对实际发现与加载情况。业务运行所用 system.md 和 Skill 与开发资产独立。运行需获得相应业务授权。发行验收另需真实模型与独立开发者在干净宿主上完成一个未见场景，记录耗时和需要原作者解释的事项。

通过 review RUN 查看或追加逐题业务与正文裁定，compare 的 --require-review 可将候选复核纳入退出码。用法和证据范围见 [独立评审](review.md#运行裁定与接手)。

doctor 的 skills 来自锁定运行时的 Skill 发现逻辑。已有 SKILL.md 被跳过时，skipped_skills 列出相对路径，命令返回 2。服务端实际调用情况从 eval 轨迹核验。

## v0.2 可选证据与交互入口

- eval --context FILE 接受仅包含 data、identity_scope、model_config、dependencies、budget 五项字符串证据引用的 JSON。引用已脱敏；未核写 unknown，不记录密码、身份凭据、真实业务内容。compare 会拒绝不同声明或不同 Target 类型；同一声明仍不等于实际环境可比。未声明或缺失按未证处理。版本/目标实际构建须在原运行证据核对。
- eval --external-target 显式调用已有业务的评测侧适配器，见 [已有项目接入](adopt.md)。外部 Target 模型/业务摘要保持未知，不伪装成内置模型。现有 chat 与内置 eval 不改。
- 每题 turns 可继续使用字符串；后续步骤也可使用 {"respond":"clarification-id"}。提供可信 evals/driver.py 的 respond(name, transcript)。transcript 只含此前用户 prompt/实际 answer；不传 Oracle、预期答案或内部 trace。按真实澄清及已确认用户条件生成合法答复，不能猜测未出现的选项。没有合法答复抛出异常，记录未完成而非假装通过。实际发送的 prompt/交付在 interaction.json 及 trace.jsonl，原 case.json 保持冻结；Oracle 用实际证据核对分支。
- run.json 增加资源汇总，内置模型回调提供的 input/output token 总数只在全部有实际记录时合计，缺失为 null；外部 Target 无完整计量契约，token 总数保持未知。调用数是观测到的调用数，不保证外部完整覆盖；外部零次观测不记零。外部仅可见工具名、缺参数时保留原始事件，不构造完整投影调用。分阶段可从 trace 时间和 parent/call 关联核对，但未观测下游不声称完整计量。
- compare 默认仍是自动通过门槛，而不是“能力提高”的证明；显示过程/效率独立裁定和实际资源。可选择 --require-process-review 门槛，详见 review.md。保留原自动评分，评测器升级需明确可比契约及独立验证。
- 并行 upgrade 会保留业务根 archive/（如存在）和旧 Checklist 原文。新版状态规则从 AGENTS 与 docs/archive.md 生效，不覆盖历史内容。可选本地 Hook/自定义 AGENTS 或受管理目录变化仍需审阅差异后单独迁移；不静默复制信任或覆盖。
