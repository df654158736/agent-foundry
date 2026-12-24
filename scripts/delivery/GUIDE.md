# Codex 项目接续 · 0.7

只接入已有项目。Python 3.10+、Git、Linux 本地文件系统。入口为项目 AGENTS.md 和 .delivery/project.json。项目自己的规范、活动清单和用户明确决定优先。无需常驻服务或 Hook。脚本只做确定性核对，语义和业务验收由执行会话按证据判断。

## 共享与本机范围

仓库仅维护项目契约、活动清单、规则、目录映射与业务停点。可用 continueFrom 登记从原件逐字引用的 action、basis、stop，首次 bind 时校验。后续变更仍需核对并 align，个人停点不自动写回仓库。新环境缺基线时先查原件，不能继承其他人的验证或授权。

用户数据目录取 XDG_DATA_HOME，缺省为 ~/.local/share。项目在根目录 .delivery/state/local.json 登记本机资料。文件由本人维护，权限 0600。target、project、scope 必须匹配，另可填 checks、calls、related、receipts（仅 @ 文件名）、receiptVersion、evidence（按任务 ID 提供定位字符串）。这些字段只补充本机观察，不改变共享目标、主线和验收判据。新配置不向仓库写会话或个人回执。新的本机检查和调用统计可引用 .delivery/evidence/ 下的脱敏文件并核对摘要。旧证据以 work/ 开头时仍从仓库父目录定位。按 E- 编号在.delivery/evidence/index.json 查询原始位置，未登记的编号仅为历史索引。原始记录留在本机，缺件或换机须重新核实。禁止提交本机状态和生成的页面。

## 正常工作

1. 从项目根运行 `python3 "${XDG_DATA_HOME:-$HOME/.local/share}/codex-delivery/flow.py" status`。先核最新指令和现场差异，再按输出的相对路径及行号读取适用范围。任务提示是定位线索。未给具体方向时根据有效优先级、未结承诺和依赖选下一步。说明用户收益、验收依据、红线和停止条件。无授权只读，不能靠接手续权。
2. 开工核实分工。多会话写入先 claim，写前核实仍持有认领，完成 release。独立需求先查重。补充、缺陷沿用原项，插单记录实际中断的目标、停点和恢复条件。插单结束仅提示符合条件的有效项。自检或用户要求对齐时核实范围，不做实时广播。局部恢复不能解冻其余任务。
3. **由 Codex 主动维护**。在决定、验收、失败、切换或完成时原位更新项目原生 Spec 和 Checklist，已有编号不转录。维护 .delivery/project.json 中受影响的 focus 定位和下一步，移除已撤任务和失效引用。已明确决定直接按授权维护，仅待议部分评审。检查失败和未验不能写成通过。证据按项目约定保存，复用唯一引用。相关决定造成的来源差异经核对后用 align 标记，不可无依据接受整批变化。
4. 需要查漏时运行 audit，从独立的现行规范集合、附件、未编号增量对比活动清单。核对同编号改义、无任务、失败漏记、无证通过和旧项回流。工具只识别已登记源及结构化记录，人工核实未登记文字、真实版本与证据。无理由消失标待核，不自行恢复或取消。明确撤销移出活动范围和分母，暂停保留。取消方案不取消业务目标。重新核验受影响范围，不重跑无关项。
5. 复盘功能收益、反例、退化及下一步。无新依据就停止当前尝试，必要前置写返回条件。修正现行入口。只在明确交出或另有归档要求时按项目契约集中核对一次，核验项目归档副本后清理指定的过期材料，保留原始失败。日常不主动读档、不发布。无正式包的接手从当前清单、版本、修改、认领和最新同范围证据恢复。缺件明示，失联不接管。
6. 问数按本项目质量入口核对环境、权限、World、版本、Oracle、预算、模型实际输入、调用、回执和最终交付。不得从题号或样例倒推生产规则。保留失败和用户条件。区分依赖、信息供给、Harness、模型、评测器与业务契约。供给和纠错路径充分仍误判就停止本层追分。评分改判、工程回归、用户效果分别报告。不擅自补跑实发。

## 命令

在发行目录运行 `python3 flow.py install` 安装当前用户的脚本、看板模板和本文。下文 flow 指 `python3 "${XDG_DATA_HOME:-$HOME/.local/share}/codex-delivery/flow.py"`。除 install、status、audit、publish、verify、detach 外，参数使用一个 JSON 对象，支持标准输入。仅执行可信本机项目，先审阅配置，禁止写入凭据和原始业务日志。

- flow bind < 项目映射.json。必填 project、framework、goal、scope、limits 字符串列表、specs 相对路径列表、checklist 相对路径。可选 rules 路径列表、catalogs 路径到表格首列 ID 正则或 behavior 的映射、focus 数组（id/title/status/anchor/next，anchor 为清单唯一定位短语，可补 restore/owner/evidence/stop）、receipts 受信相对路径列表、coverage 已知范围说明。首次只在核实权威来源后执行。登记包含 AGENTS.md 入口和本地摘要。detach 移除绑定，保留业务材料。新机重新 install 并复核来源，缺基线时不声称完整。数据默认在 ~/.local/share/codex-delivery。活动索引按需重建。
- flow status 或 flow audit --id 编号。flow align 接收 stamp、files（已核实的相对路径列表）、decision（决定依据），只确认指定差异。回执 JSON 对象或数组需 project/scope/id/run/result，失败为 failed。仅登记同批次稳定输出，版本、数据、环境变化要更换 scope。真实证据仍按原项目指引核实。
- flow claim 接收 id、owner、area（共享模块或契约标识数组）。同机同一 Git 仓共享认领。保存返回 token 用于 record 和 release，release 接收 id、token。takeover 另需 previous 原认领 token、decision 明确接管依据、checkpoint 核实过的现场停点。由集成者核实合入版本，进度不自动跨树合并。工具不能阻止外部直接编辑。
- 原生条款在原处维护。仅项目允许追加条款时可用 flow record。传最新 stamp 以及 op。new 需 title、criterion、decision、owner、next，按标题生成稳定 ID，写入首份 Spec 和活动清单。后续传 id。progress 更新 next、reason、stop、owner、status、reviewed（已核失败运行号）。已撤项不能凭旧指令重建。用户明确重新提出同名需求时，new 另传 reopen 为已撤 ID，decision 引用新决定。pause 传 restore、decision，resume 需 decision。change 修改 criterion、decision，cancel 传 decision。fail 和 accept 需 evidence（项目内证据文件）、version。accept 另需 oracle 和 integrated 为 yes，仅在人工验证当前集成版本和独立判据后使用。如有认领附 token。提交前重读 stamp。原生项目不允许追加时不用 record。
- 交出优先使用 session-handoff。缺工具时按项目要求核对一次归档，再用 flow handoff，传 stamp、可选 out（缺省在 .delivery/handoffs/ 创建独立目录，也可显式指定工作区外新目录）、note（已验与未验、版本和本地修改、停点、分工、缺件、下一步）、files（只列明确获准的脱敏证据，可点名 .delivery/evidence/ 下的单个文件，不能附定位表）、missing（已知缺件）。flow receive 传 out 核实摘要和现场。摘要不证明来源可信。跨机另经可信渠道核对入口和清单。交接不代表业务通过。
- 宪法原文由项目配置的 constitution 数组指定。每项用 file 指向 rules 或 specs 中的现行文档，heading 填唯一二级标题（不含 ##），kind 取 goal（目标）、main（展开的红线）或 detail（折叠的依据）。只选可展示的章节。标题缺失、重复或章节为空时停止发布。调整指令在 Codex 执行，维护后按授权重新生成快照。
- 回执与项目按 project、scope、version 匹配。多环境项目在配置和回执中同时声明 environment，或让 scope 唯一标识环境。环境不符不借用，缺少一侧标识先核实。
- flow publish 项目路径 --out 项目路径/.delivery/dashboard/index.html。仅按用户授权发布，先核实映射、证据、脱敏范围。flow verify 使用相同参数。快照离线可用，不连接业务系统，页面截至时间非实时。失败时不要分发旧版，已清除资料涉及旧页时撤下该页。重新核实再发布。发布后核对已知范围、项目身份及复制文本。

## 适用范围与更新

- 出现旧模板、验收放宽或补丁反复无收益时，要做一次实际的只读方案选择，解释保留的保障、反例与返回主线的条件。只给测试计数不构成交付。
- 现有项目可用 retired 映射明确退出编号到决定引用。仅对已核准的范围使用，不把暂停移出。默认只渲染现行条款。checks 可登记已脱敏的工程回归摘要（title/result/version/evidence/sha256），不折算业务通过。先读原回执再登记文件 SHA256，缺摘要、缺件或内容变化只令该项待核。证据路径默认从仓库根定位，work/ 从仓库父目录定位。摘要相同仅表示文件未变，版本与适用范围仍需独立核实。来源或证据变化时先核实再更新。支持 dependencies 按编号或 * 列出影响该结论的输入文件，记录验收时保存这些输入的摘要。未声明时保守对照 Git HEAD，未提交的输入必须显式登记。工具不会解释自然语言或推断关联模块。
- 失败回执带 version、detail、owner。version 对应任务 version 或接入映射 receiptVersion，来自同版同范围才转为失败。以 @ 开头的回执相对项目 .delivery/state/，不复制原始回执到仓库。换机缺此文件时标缺件，先恢复或按项目决定撤销对应登记。仅明确核过的运行号写入 reviewed。其他版本的历史结果只作待核提醒。
- 配置或原生清单变动后查看 status，在核对决定和受影响项后用 align 对齐指定来源。仅变更已登记停点时 files 使用原生清单相对路径。不要用对齐消除未经审查的差异。交接前核实原生清单、验收索引、失败历史和未提交变动。清单为主，页面只有获准发布时更新。

## 0.7 的实际操作

新项目从 AGENTS.md 和 .delivery/project.json 进入 docs/CHECKLIST.md。源码目录的 flow.py 可直接运行。首次接入在项目根核对原件后执行 `python3 "$FLOW" bind < .delivery/project.json`，其中 FLOW 指向发行工具绝对路径。旧项目先备份旧绑定、当前状态及归档，按下述方法迁移。首次 bind 只存定位摘要，旧基线没有全文范围摘要时，先读原件再用 align 补齐。install 遇不同版本会停止，试用可设置独立 XDG_DATA_HOME，后续命令使用同一目录。

- 仅说继续时，status 的 main 是按已核 focus 顺序选出的可执行候选。必须按用户最新明确决定、当前规则、有效 Spec、原清单和实际修改复查。无候选先看 alerts。focus 只投影需要展示的原文，按原件定位，不把目录行当完成率。多范围用独立稳定子项 ID，保留原编号、适用版本与证据。未编号承诺用原文定位，非唯一先核。删除行不自动取消。对规则和未编号增量的影响由 Codex 逐条判断，只有受影响的结论重验。
- 同名的独立目标在 new 加稳定 objective，补充用 change，原缺陷用 progress 保留原 ID 和失败。咨询只读。claim 可加 part 区分同需求的独立工作，area 使用规范化的相对模块路径或共享契约标识。整项与子项、父路径与子路径互斥。release 用返回的完整 id。各自更新独立子项，核实际集成并结束子项认领后才能验整项。关联不等于认领。
- 原生 focus 支持 hold（暂不可推进）、layerClosed（已证本层止步）、impact、result、gap、choice 与 options（含影响的选项列表）、archiveCandidate、resumeReady。只在已核适用条件后填写布尔值。暂停需 restore，恢复必须有明确决定。评测失败、工程修复和真实用户收益分开。合法直答和模型自主表达必须保留。对照实际可见输入、可用路径、纠错机会、调用回执、执行和最终交付，供给充分且系统履约才归模型，缺终态先查同版记录。收益未证则保留失败和未交付责任，不重复追分。
- 待验须有本项 oracle、version、evidence。Codex 实际读过回执并核对同版同范围后，原生项在 align 传 files（含主清单）和 verified（仅本次核准的 ID 数组）。结构化项用 progress 加 status=待验 和上述字段。缺证留在明细。dependencies 精确登记受影响输入，scopeVersion 标识口径变化。无显式输入时跟踪提交与本地差异。审核过的证据摘要只能证明内容未变。验收、归档分别决定。暂停、暂缓和认可局部范围不能消除其他承诺。
- 任务会话仅写入 .delivery/state/local.json 的 threads 对象，键为任务 ID，值为会话记录。禁止在共享映射或清单中写入 thread、localEvidence 或个人定位。只在按主机与 ID 回读任务后填入 verified、repo、task、host、id、title、scope、checked。只证明讨论时标 related，失效时撤销 verified。项目级讨论放入本机 local.json 的 related 数组，沿用上述字段并设 related 为 true，省略 task。总览与会话页独立显示，不计作认领。无标识不填。本人本机展示，禁止分发。calls 用 label、count、source、detail、sha256 指向同一范围实测，source 与检查回执使用相同定位规则，任一来源失效则整组待核，corrections 用 old、current、source 对照已纠正指导。不得填示例值。
- Dashboard 五页只预览或复制。交出给原会话，接手给新会话。独立评审和查漏只读。粘贴指令时核对 target、repo、project、checklist、stamp 和实际工作树，过期先看差异。切换项目或对象不得继承决定。默认不刷新。历史正文退出入口后，单独撤下含旧指导的快照。

### 显式自查与迁移

仅用户实际发出专项处理要求后，由 Codex 对照原件在项目根准备 JSON 输入。health 与 migrate 分开，均从 status 取 target、repo、project、checklist、stamp。默认预览，不写入。执行时另加 apply=true、action（与命令相同）和 decision（本次依据）。预览不授予写入权限。错误目录、绑定冲突、过期指令不得自动换仓重试。

health 的 operations 是已逐项核准的处理动作。每项填写 file、sha（原文 UTF-8 SHA256）、reason 和 action。correct 传唯一 old 和非空 new。archive 仅已结资料，传 closed=true，混合文件另传唯一 fragment。duplicate 只删除无独有信息的废弃件，另传 closed=true 和内容完全相同且不修改的 keep。先检查默认检索、代码、测试、交接和文档依赖，保护唯一证据、在用约定与失败。工具只处理项目入口、文档和仓内评审配置，不改业务代码、不改清单路径。归档索引在 .delivery/archives/index.json，回执和副本在 .delivery/archives/日期/批次/，receipt.json 记录来源、决定、校验值与移除情况。复查整份原位置消失或旧段消失且有效片段仍在。未核来源保留，按新现场重算 operations，无差异不新增记录。

migrate 仅另获授权后使用。先保全未提交差异和旧清单，逐项查验收范围、条件、反例、历史引用和缺件。命令复制原文并重定位 Markdown 相对链接、仓内入口和绑定，保留原件。未支持的外部工具、本机评审配置、非标准链接和历史定位先独立核对。遇冲突保留原入口，不强行重试。切换后核对 focus 和证据，按原件修订必要摘要并 align，再对照 status、独立评审、其他工作树、接收与快照。普通收尾不执行此流程。

### 从原文恢复

缺主线或多项并行时，先用 audit（可加 --id）看原生行号、未映射候选和待核差异，读最新决定、未编号段落、相关回执与红线。由 Codex 判断哪个子项仍有收益、暂停或受阻，不能按绑定顺序、勾选或最近会话猜。已有授权才可用 align 持久化定位。files 含活动清单，continueFrom 的 action、basis、stop 分别引用行动、范围依据、停止条件的唯一原句。默认取活动清单，跨文件用 {"file":"AGENTS.md","quote":"原文摘录"} 指向登记来源。工具只核出处、版本与已知冲突，不替人解释语义。定位不改变验收，范围变化后重新核对，显式传 null 可撤销定位。无写权限时直接引用原件说明判断。
健康自查预览的 findings 只列相同正文与未解析链接线索。核查实际入口、重复件依赖和原始失败后再决定操作，不按线索自动删除。活动条款不得借清理移出。
纠正活动入口、主清单或规范的局部错报，correct 的 basis 提供回执 file（仓内相对路径）、sha（文件 SHA256）与 quote（唯一摘录）。执行者核其真实语义，工具校验定位与版本，不能据此自行宣告通过。清理前还需核外部依赖、动态拼接及未覆盖类型的引用，静态命中只用于阻止误删。

### 并行开发与接手核对

同一仓的关联工作树有有效认领时，status、receive 及看板核对分支相对共同基线的实际改动。认领范围内的待合入文件见 pending，分树共同修改且内容不同的路径见 overlap。工作树失联、同名文件分歧或未解决的 Git 冲突都先核证。分支代码变化会使旧包过期，即使 HEAD 未变。未跟踪且被 Git 忽略的文件和未登记的其他工作树不在此核对范围内。文件一致仍需执行同输入反例和集成回归。

分工完成后核对实际合入文件，再从原树 release。保留未集成分工。确系放弃或已人工整合而内容不同，先在原件保存处置及证据，release 提供 decision 和 checkpoint，不能代替验收。冲突必须先解决。未登记的失败回执要从项目测试入口自行核对，缺证不借用旧结果。

实际因插单打断时，pause 给出 reason、restore 和决定。仅当唯一恢复前提是某项验收，可用 resumeAfter 指向该活动项 ID。证据失效、插单未验收或另有暂停条件时不自动提示。提示仅供核实，不自动恢复或接管。

隔离切片有完整实测清单时，record 的待验或验收可提供 inputs，列出本次实际覆盖的项目相对文件路径。包含实现、测试和影响结果的本地依据，取自已核对版本的运行记录，不能以回执自身替代。它与项目 dependencies 合并，不能省略已有依赖。无法枚举完整范围时保留默认提交及工作区差异核对。验收仍需同版回执和明确范围，另一个任务增加证据不应使已核输入不变的切片重复验收。

### 从已有 Git 分树开工

迁移不会改写其他人的工作树。旧分树可能尚无接续工具提示。为明确获准接入的独立分树，在该树根目录使用下面的开工提示。已有 AGENTS.override.md 时保留原件，按授权合入提示，不能覆盖。无权限改分树时将相同提示作为新会话的工作目录说明。不要复制权威绑定、清单或审批结论。

<!-- linked-worktree-entry -->
请先读本树 AGENTS.md 和适用模块规则，保留其全部约束。当前是 Git 关联工作树。活动清单路径、最新决定和分工须从权威检出核实。先执行 git rev-parse --path-format=absolute --git-common-dir，普通主检出的 .git 所在父目录是权威根。读该根的 AGENTS.md、.delivery/project.json 及其中 checklist 指向的原件。在本树执行 python3 "${XDG_DATA_HOME:-$HOME/.local/share}/codex-delivery/flow.py" status 核对差异。分树旧清单只作线索。没有唯一主线时先对照权威清单页首和各节决定，比较候选各自的授权、优先级、依赖和最新进展，说明先后依据。章节顺序和绑定摘要不代表用户优先级。权威根、绑定或工具不明时报告缺口，不自行新建或接管。实际改动与集成分别核实。
<!-- /linked-worktree-entry -->

## 项目本机资料

安装会创建用户命令 `~/.local/bin/delivery`（可设 XDG_BIN_HOME）。确保该目录在 PATH 中。每个项目在根目录执行 `delivery status` 和 `delivery dashboard`，首次按命令生成，过期时核实来源后执行 `delivery dashboard --refresh`。无桌面加 `--no-open`。页面在 `.delivery/dashboard/index.html`，快照只包含本项目。无需服务。不要公开本机页面。

共享文件仅 `.delivery/project.json`。根 .gitignore 需要依次包含 `/.delivery/*` 和 `!/.delivery/project.json`。禁止强制添加本机资料。常规检查和上下文检索跳过其余子目录，包括 state、dashboard、archives、handoffs、tmp 和 evidence。仅在有依据时读取指定的脱敏回执或原件。Git 忽略不是备份，清理、换机或重新克隆前另行备份这些目录并核对摘要。

迁移旧版前确认没有活动认领。备份原绑定及用户目录的 trees、projects 和旧归档，保留原件。按原项目、target 和 scope 逐项核对后把共享绑定转入 project.json，基线、local.json、回执放入 state，证据定位表放入 evidence/index.json。核实归档回执及摘要后按原相对路径复制到 archives 的独立批次。更新项目规则后仅对实际变更的来源执行 align。核对状态、原始失败、归档和看板后再停用旧入口。遇冲突不得覆盖。

本机证据仅用于核对、回执和获准交接。共享验收操作使用仓内可复核的脱敏证明，不能把私人记录写进共享验收结论。
