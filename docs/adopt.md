# 已有智能体接入（不强制迁移运行时）

| 目标 | 建议入口 |
| --- | --- |
| 只接入一项能力 | [生成单能力草稿](#生成单能力草稿)，再[适配已有 Target](#可选现有-target-适配) |
| 复用已有 AgentGauge 记录 | [只读核对历史运行](#只读核对历史运行) |
| 防止测试漏跑 | [核对 pytest 清单](#独立核对-pytest-清单)和[共享配置](#让普通-pytest-和接手流程共享配置) |
| 查看多项目测试状态 | [启动只读页面](#只读复查多个项目) |

跨机器恢复已有 Dashboard 请从框架仓库的 `ENTRY.md` 开始。下文中的示例路径须替换成已授权的项目目录。

## 生成单能力草稿

从已有 `evals/cases.json` 读取用例。外部模式不导入 Target。若已有项目内的工具快照，可加 `--trace` 读取 JSONL 中的 tool_policy。每个快照都须满足已绑定与已选一致、已选包含在已注册中、已注册包含在已安装中。快照不一致时按适用范围拆分。没有快照时省略参数，工具保持未知。内置模式使用 `--target builtin`，会执行可信项目的 `business/tools.py` 读取注册。

```bash
python -m foundry --project /authorized/project quality draft --target external
python -m foundry --project /authorized/project quality draft --target external --trace .runs/RUN/attempt-1/trace.jsonl --roles shift missing paraphrase
```

可选的 `--roles` 按正常、反例、合法变体顺序传三个独立用例 ID。输出中的 `draft` 是待核契约，`missing` 列出未填字段，`unassigned` 列出未映射的用例。核对工具来源和时效，按职责拆分能力，补齐业务目标、负责人、约束、合法变化、退役条件、影响路径和基础工具。剩余用例映射到对应能力的 extra 或独立能力。命令不写入契约。经业务方核对后再合入 `evals/quality.json`，运行 check、scorer 和实际评测。生成成功仅表示草稿可读。

## 普通说明的引用复查

仅在独立确认变更只涉及已登记、不会进入运行上下文的说明时，使用 `python -m foundry --project /authorized/project quality references --plan /trusted/refs.json --plan-sha256 "$PIN"`。预先冻结的 JSON 示例为 `{"docs/README.md":["spec.md","design.md#任务范围","../contracts/"]}`。键相对项目根，目标相对说明所在目录。必需引用删除或改向、发现的本地行内链接断开、计划摘要变化均返回非零。目录链接以斜线结尾。

该命令只查本地 Markdown 行内链接，简单标题锚点按井号标题转小写并将空格替换为连字符。外部 URL、引用式链接、复杂标题及渲染器特有语法需另核。它不判定变更范围，也不验证契约语义。提示、工具、验收依据或未知路径变化仍按原流程扩大回归。

## 辅助标注

`python -m foundry --project /authorized/project quality label recipe.json --policy policy.json --policy-sha256 "$FROZEN_SHA" --revision "$SCORER"`

文件路径相对授权目录。业务方选择脱敏标量，提取值会出现在标准输出。recipe 的 case 是用例 ID，document 和 trace 各包含 file 和定位 ID 的 case 路径。fields 按字段列出两侧路径。路径是键与数组下标组成的列表，也支持用 join 分隔符组合 parts 中的路径。默认 exact 比较，金额可指定 kind 为 decimal。scores 指向含 case、inputs（两侧文件 SHA-256）和 history 的 JSON，逐版记录 revision 及 failed 检查名数组。

精确比较保留 JSON 小数的原始写法，区分数字和带引号的文本。为避免精度丢失，输出中的小数以原始文本展示，numeric_tokens 标出来源，独立复算值用 numeric_token 标记。金额按 decimal 比较时仍允许等值的不同小数位数。

标注输入中，同一 JSON 对象的键不得重复，数值必须有限。遇到歧义时保留原件，回到来源核实后重新冻结。

期间字段可显式使用 `"kind":"calendar"`。将完整公历片段按首尾日均包含的区间比较。支持“2024 全年”“2024年2月”“2024年第一季度”“2024年1月1日至6月30日”和“2024-01-01~2024-06-30”。裸年份、倒序、非法日期和未支持表达记 invalid，缺失记 missing。适用于已确认按公历统计的字段。业务方仍需核对上下文、会计期间、事实归属和全篇矛盾，不能把片段匹配当作语义批准。

正文中的字段可用 `{"path":["answer"],"span":[4,6]}` 提取。例如从「约1.2万元。」取得「万元」。位置按解码后的 Unicode 码点从零计数，含起点、不含终点。负数、空区间和非整数位置无效，超出原文或来源非文本为缺证。业务方需核对片段属于目标事实，同时检查上下文、换算、遗漏和矛盾。片段相同不证明整段正确。

独立验收方冻结 policy 文件及其摘要。required 列出业务必核字段，recipe 与 scores 为对应文件摘要，evidence 按相对路径绑定评分脚本与原判文件摘要。active_revision 指定本次验收生效的评分版本。换版时保留旧策略和原判，使用新策略及独立冻结的摘要。格式示例见 tests/test_label.py。

用当前策略查询历史 --revision，可在 history 查看原判。只有所查版本与策略一致、有判定记录且输入有效时 current 才为真。旧策略缺 active_revision 时可读历史，无法证明当前有效。stale_reasons 和 changed 列出失效原因和变化来源。回放旧策略时 current 只相对该快照有效。字段矛盾为 conflict，缺证为 incomplete，其次检查失效 stale 和原判失败 rejected。只有 candidate 退出零，所有状态都保留 truth=unverified。复核者仍需核对实际适用范围、取值路径语义和独立真值。

核对明确的空值时，可用 `{"path":["org"],"predicate":"is_null"}` 检查标量是否为 null，用 `{"path":["scope","ids"],"predicate":"empty_list"}` 检查列表是否为空。缺键或结构不符仍为缺证。两侧均非空只能证明空值条件一致，具体范围、成员和权限需另列字段与证据。

当空值本身就是必核预期时，将该字段同时列入冻结策略的 required 与 required_true。两侧同为假仍判冲突，缺证保留缺证。

## 只读核对历史运行

冻结策略可用 reference 指定额外的复算结果。file 为项目内 JSON，sha256 由独立维护方固定，case 为案例 ID 路径，fields 映射到各字段取值路径。例如 `{"file":"computed.json","sha256":"<digest>","case":["id"],"fields":{"amount":["computed"]}}`。命令分别对照文档和执行轨迹，保留字段路径与各自判定。摘要变化要求重核，即使数值仍然相等。输入文件不同不能证明数据来源独立，须另核计算方法、适用范围、权限和数据快照。

AgentGauge 运行带 v2 执行清单时，回放按清单内的逐题指纹重算数据集摘要，核对版本、并发数、策略字段、题目集合、尝试编号和次数，按原门槛复算判定并核对已有通过率。未知清单版本、矛盾摘要、重复 JSON 键和非标准数值常量会阻止写入索引。execution_check 为 matched 仅表示相应记录内部一致，未对原数据集、评分器源码或业务真值作独立认证。缺少执行清单的旧格式保留原判，标为 unverified。

验收指定版本时为 quality replay 增加 `--target-version "$EXPECTED_TARGET"`。版本缺失或不一致时仍保留原始索引并返回非零。省略参数仅核对历史可读性，version_check 为 missing 或 unverified。matched 仅说明记录值与独立预期一致，若业务 Target.version() 只提供适配器摘要，仍需另核服务端和数据版本。

同一命令也支持 Foundry 原生 schema 1 的完整批次。将 --project 指向业务目录的 .runs，使用原运行 ID。逐题核对交付、交互、轨迹和用例摘要。内置目标保留业务包摘要，外部目标版本缺证时留空。旧目录链接不能提供范围授权，须先核实原记录范围。只读回放不需要编写业务代码。该操作核对封存结果，不能证明当前运行时质量。

`python -m foundry --project /authorized/scope quality replay RUN_ID --store /private/index` 读取指定范围下 RUN_ID/run.json 和关联轨迹，校验用例、尝试、目标及会话标识。仅使用已获准的独立范围目录。目录路径摘要用于本地分区，不能代替身份鉴权。索引置于原范围之外，保留原判、版本、摘要及轮数。相同运行重复核对返回 unchanged，内容冲突或缺轨迹时拒绝。空版本保留 null，禁止用当前安装版本补写。此命令不重执 Target，也不重算业务真值。

## 独立核对 pytest 清单

### 只读复查多个项目

对已登记且可信的项目，使用安装了当前 Foundry 的各项目解释器。从框架源码目录执行以下命令。每个项目重复一次 --project，参数依次为唯一显示名、登记文件和解释器。

```sh
python scripts/quality_server.py --port 8765 \
  --project A /trusted/a/profile.json /trusted/a/.venv/bin/python \
  --project B /trusted/b/profile.json /trusted/b/.venv/bin/python
```

访问 http://127.0.0.1:8765/live 。打开、切换、返回标签页或点击复查时运行所选项目的 quality resume。仅登记且加载插件的 pytest 执行产生新回执。复查不会执行测试。前次对照限于同项目同范围相邻的有完整摘要且稳定的历史执行。登记输入相同仅提示核对复跑原因。源码变化后重新运行已登记入口。不要向未授权用户开放项目路径、回执或敏感数据。

### 在 pytest 入口自动核对

基线可用 `required_functions` 登记同批必测函数，例如 `["tests/test_cart.py::test_total"]`。按完整路径登记，不写参数后缀。即使在主范围外，缺失、取消选择、跳过或任一参数失败均阻止放行。具体参数化节点的历史删减仍需对相应目录登记独立节点基线。更新后重新冻结基线摘要。

同一项目、解释器、输入和环境下有多个必查范围时，在主配置加 `also_check` 数组。每项仅含 `suite`、`baseline`、`sha256`、`store`。每个范围保留自己的独立基线和回执目录。运行额外范围时用 `FOUNDRY_PYTEST_PROFILE` 指定该范围自己的完整配置，保留相同的项目、输入和环境。pytest 只运行本次指定的测试，接手和交付时恢复主配置。

`quality resume` 和 `quality verify` 按登记顺序逐项复查，任何范围未通过均返回非零。顶层状态取首个未通过项，明细见 `scopes` 或 `pytest.scopes`。文件和目录可能重叠，各自核对，不累加节点数。未登记的环境及范围不会被自动发现。

pytest 的收集入口须覆盖声明的完整目录或文件，指定单个 nodeid 会被拒绝。存在 --foundry-input 时，可在 impact.additional 中按外部绝对路径登记独立冻结的 source_digest。未登记或摘要变化自动扩大为全量。外部依赖和共享风险需由业务项目显式声明。

可选的变更选测只在 pytest 插件生效。在原基线 JSON 中增加 impact 对象，再由验收方冻结整个文件的摘要。commit 使用独立核定的完整提交号。files 的键覆盖范围内每个历史测试文件，值列出所有会影响该文件的项目相对路径模式。测试文件自身自动纳入。full 登记权限、状态、评分、提示及共享依赖等高风险路径。模式按 fnmatchcase 匹配，星号可以跨目录。

```json
{
  "commit": "<full commit id>",
  "files": {
    "tests/test_search.py": ["src/search/*", "src/shared/*"],
    "tests/test_export.py": ["src/export/*", "src/shared/*"]
  },
  "full": ["src/shared/*"]
}
```

没有映射、无法读取历史、没有变更、存在未映射文件或命中 full 时运行指定范围的全量离线测试。映射缺少历史文件会阻止执行。selection 给出基线、影响路径和豁免文件，optional 只统计历史中存在且此次仍发现的可免跑节点。新增节点仍应执行，消失节点须复核。status 重新计算影响，无法继承旧范围下的通过。业务方须独立核查映射是否覆盖实际依赖。

让项目测试解释器能导入可信 Foundry 发行包。由项目测试任务配置下列选项，开启后收集和执行共用同一次 pytest 会话，结束时输出含 evidence 目录的 JSON。保留项目原有安全配置，避免全局启用。基线、摘要和范围由独立验收任务提供。

```bash
python -m pytest -p foundry.pytest_plugin --foundry-suite=tests \
  --foundry-baseline="$BASELINE" --foundry-sha256="$FROZEN_SHA" \
  --foundry-store="$STORE" tests
```

适用于单进程执行，范围支持单文件或目录。可重复指定 --foundry-input 和 --foundry-env-key。测试目录相对 pytest rootdir，外部路径建议用绝对路径和等号形式。筛选执行时，冻结范围仍按完整分母核对。pytest 自身通过而存在漏跑时，插件返回非零。单独开发调试可不加载插件，不产生交付回执。回执保留本地，项目内使用 .runs。用下文 status 传入相同解释器、环境、范围、输入和 evidence 目录复查。进程被强行中止时保留未完成记录。未接线或从未启动的测试入口无法自动采集运行记录。

交付环境可预设 FOUNDRY_BASELINE_COMMIT 为独立冻结的 Git 完整提交号。quality check 和 quality verify 自动读取此值，命令行指定不同基线将失败。返回的 history 为 disabled 时没有做历史对照，原有本地检查仍可成功。需要历史保障的交付任务应由可信入口提供该变量并核对 history 为 aligned 和命令退出码为零。变量缺失、基线选择不可信和未执行交付命令仍需交付侧核实。

已接入质量契约的 Git 项目另运行 `python -m foundry --project /path/to/project quality check --baseline-commit "$FROZEN_COMMIT"`。由独立验收方提供基线完整提交号。命令只读取历史 JSON，列出退出的能力和用例、既有定义变化、工具清单及评分样本差异。调整探针排列顺序不影响对照。新增或修订评分样本也需复核。省略该参数只检查当前版本。

独立验收方可在冻结节点基线中增加 `"references": {"README.md": ["docs/contract.md"]}` 并更新受保护摘要。文档名相对项目根，引用相对文档目录。运行和复查都要求存在指定的内联 Markdown 链接文本和项目内目标文件，缺失时查看 `first.references`。仅支持简单本地路径，按文本匹配，代码示例也可能匹配。未登记链接、锚点、渲染效果和契约内容需另验。

### 配对成本复核

等待时间不得超过同次执行的墙钟时间。任一臂执行失败、漏跑、判断错误或未知，该对首次有效交付时间差记为缺失，不计算整组交付时间中位数和最坏值。墙钟、人工和返工消耗仍保留。有 checks 的计划中，若登记 delivery_seconds，检查原件须同步记录相同的值和数值类型。命令只能验证一致性，是否真正达到交付条件须另行独立验收。

在实验目录执行 `python -m foundry quality cost runs.jsonl --plan order.json --plan-sha256 "$PIN"`。实验前独立冻结顺序与摘要。计划示例为 `{"local":["AB","BA"]}`，A 是原流程，B 是候选。按组和执行顺序逐行登记，例如 `{"group":"local","i":0,"arm":"A","code":0,"wall":4.7}`。每对序号从 0 开始，失败与重试耗时计入各臂。用 log 指向原始记录。

wall 为执行秒数。另记首次有效交付 delivery_seconds、等待 wait_seconds、人工 human_minutes、接入 setup_minutes、重复次数 repeats、返工轮次 rework_rounds、模型调用 model_calls 与 tokens。未知留空或省略，禁止用零占位。阻塞等待包含在墙钟内，不重复相加。delta 为 B 减 A，正值表示增加。worst 为样本中最大增量，缺值不算汇总。小样本只看逐对实测，不能推断生产尾部。

顺序、数量或摘要不符时拒绝统计。非零退出、状态失败、漏跑、多跑或计数不符时保留差值并返回非零。描述性统计不能证明两臂任务等价、环境隔离、质量达标或研发净收益，须另验原始证据与留出反例。

固定测试集合且不允许重复运行时，可在实验前把组计划写成 `{"local":{"orders":["AB","BA"],"nodes":151,"receipt_nodes":{"B":13},"wall_limits":{"median":0.63,"worst":1.26}}}` 并冻结摘要。数字仅为示例。每臂都要记录 expected、count、missing、extra 和 repeats。receipt_nodes 指定哪些臂要附 Foundry 回执及对应范围内的节点数。台账 state 和 receipt.state 均须 passed，回执 aligned 为真，expected、discovered、recorded 与计划相符且 evidence 引用不重复。B 减 A 的墙钟中位数或最大值超过本组上限时命令返回非零。此检查只核对台账字段，节点身份与回执原件仍需独立核对。仅有顺序的旧计划不执行这些附加检查。

要同时核对误拦和漏检，在每组计划增加 `checks`。例如 `{"local":{"orders":["AB","BA"],"checks":{"variant":"allow","loss":"block"}}}`。两臂每轮均核同一批检查。每条记录的 checks 按名称填写 decision、evidence 和原件字节的 sha256。evidence 相对台账所在目录，必须在该目录内。JSON 原件须有与台账一致的 code、start_ns、end_ns、wall 和 `"decisions":{"variant":"allow","loss":"block"}`。原件缺失或内容不符记未知，旧记录不再凭路径字符串计入有效判断。摘要无法证明来源，仍需独立复核执行与原始判据。

每臂按计划分别统计误拦 false_blocks 和漏检 misses。total 是该类计划判断次数，errors 为已知错误数，unknown 为未知数。缺少实际判断、证据位置为空或本次运行失败时计未知。分母为零或有未知时，rate 为 null。判断不符或未知均使命令非零，保留全部耗时。失败状态覆盖两臂，查看 failures 区分哪一臂出错。

含 `checks` 的每次执行在启动前生成唯一 `run_id`，将其连同 `group`、`i`、`arm` 同时写入原件与台账。同次执行可以用一份原件承载多项判断。按预登记顺序在同一单调时钟下顺序执行，计时区间须为正且互不重叠。跨行重复 ID、计时倒序或重叠会拒绝汇总。原件身份不符会使相应判断未知。历史记录缺少运行身份时保留旧报告，重新采集，不补造 ID。

单独检查也可在组内预登记 `"wall_limits":{"median":0.06,"worst":0.12}`，单位为 B 减 A 的秒数。两项都要给出。超限和误拦、漏检分别报告。示例数值仅用于解释格式，实际预算须在运行前独立确定。

单独运行 Foundry 复验时可用 `{"omit":{"orders":["AB"],"checks":{"loss":"block"},"block_exit":1,"block_error":"本地业务摘要缺失或变化"}}`。原件中以 stdout 字符串记录 verify 的完整 JSON 输出，取代 decisions。仅在 ok 为假、错误原因与退出码均命中预登记时接受拦截。此格式不能与固定通过节点数混用。按单调时钟 start_ns、end_ns 差值换算 wall 秒数，允许 1 纳秒舍入误差。运行次数、返工轮次、调用数和 Token 数须为非负整数。

### 让普通 pytest 和接手流程共享配置

迁移已独立批准的测试编号时，在专用冻结基线的 `nodes` 保留旧编号，另加 `retirements`，按旧编号逐项登记。每项包括 `scope`、`source`（本次回执源码摘要）、`owner`、`reviewer`、`decision`（approved）、`reason`、`expires`（UTC 日期 YYYY-MM-DD，当日有效）、`evidence`（基线目录内审批原件路径）、`evidence_sha256` 和非空 `replacements` 节点数组。独立验收方须确认身份、原断言和替代行为，另行固定基线摘要。命令核对字段与文件一致性，不能鉴别人员身份或判断语义等效。

只有已固定基线、来源和范围相符、审批仍有效且全部替代项已发现、已计划并通过时才列入 `retired`。其余列入 `pending_retirements`，旧编号继续计入应跑。旧编号重现时照常执行。未固定基线的 coverage 只做原始差异核对。一次性审批完成迁移后停用该基线，将全部现行编号连同失败项纳入下一份冻结基线，留存原件供复验。

“已记录”包括跳过项。跳过和预期失败均不算本地通过。复查摘要显示首个跳过节点和原因，`skip_reasons` 按节点列出登记范围内的原因，过期后查 `previous`。原因保留至多 240 个字符，写入前经过通用凭证过滤。业务项目仍须避免在跳过理由中写入敏感数据。

登记范围内不要临时用 pytest 的 `-o` 或 `--override-ini` 改写 python_files、python_classes、python_functions 或 norecursedirs。收集规则应在项目配置里维护并随变更复核。临时覆盖这些规则会报告 collection_overrides 并拒绝通过，包括试图扩大范围的覆盖。日志参数不受此限制。

需要跨终端复用时，在可信项目根运行 `python -m foundry quality resume`。未设置 `FOUNDRY_PYTEST_PROFILE` 时，输出的 profile 位于用户配置目录下的 agent-foundry/pytest，文件名取项目真实绝对路径的 SHA-256。默认目录为 ~/.config，支持绝对路径 XDG_CONFIG_HOME。由独立维护方按下方格式登记，命令不会自动写入。换目录、用户或主机须重新核对。显式环境变量优先，指定文件缺失或内容错误时不回退。

在项目专属测试环境安装 Foundry 后，可将 `-p foundry.pytest_plugin` 加入已接入项目的 pytest addopts，使新终端的普通 pytest 无需导出插件变量。插件要求完整运行登记范围，局部调试仍需另用未启用插件的环境。仅为个别套件试用时可在 pytest 命令上单独传 `-p foundry.pytest_plugin`，不会影响同项目其他测试。接手仍需宿主调用 resume。

在可信项目专属的启动环境中将 `FOUNDRY_PYTEST_PROFILE` 指向独立维护的 JSON 绝对路径，将 `foundry.pytest_plugin` 加到 `PYTEST_PLUGINS` 的逗号分隔列表。不要全局启用。以下示例须替换项目绝对路径和冻结摘要，相对路径从项目根解析。

```json
{
  "project": "/path/to/project",
  "suite": "tests",
  "baseline": "/path/to/frozen.json",
  "sha256": "<64 lowercase hex digits>",
  "store": ".runs/pytest",
  "input": [],
  "env_key": []
}
```

在同一项目环境运行 `python -m foundry quality resume`、`python -m pytest tests`、`python -m foundry quality resume`。首次无记录、未登记或复查失败均非零。使用配置时不得再传插件参数。既有项目可在本地 AGENTS.md 约定开工、恢复和交付时运行 resume 并报告缺口。启动环境和独立验收方负责保护配置及摘要。只在已登记范围启用该环境，调试其他范围另用未加载插件的环境。未安装全局 Hook，宿主未执行约定时没有接手事件。

### 直接复查

没有计划时返回 missing。计划没有终态时保留 unfinished，另报 activity。同一台 POSIX 主机上，当前回执的执行锁仍被占用时显示 running，执行锁已释放且仍无终态时显示 interrupted。旧回执、缺少锁、跨主机或不支持该检查时显示 unknown。以上都不能作为通过依据，也不触发重发。锁仅说明执行者仍持有该回执，无法判定是否卡住。

本地 pytest 插件与 quality run 共用用户缓存目录 `~/.cache/agent-foundry/locks` 的文件锁。相同项目根和相同测试范围同时只允许一个执行者，切换回执目录仍受约束。竞争时不等待、不重发，先核对在跑进程和回执。锁文件可留存，文件存在不代表正在运行。不同用户、不同主机、父子范围相交或绕过插件的命令不在保护范围内。仅在 Linux 本机验证。

对已授权离线执行的测试目录，可以直接采集和重查本地执行记录。使用独立冻结的基线，每次 run 指定全新回执目录。status 不重跑测试。

```bash
python -m foundry --project /path/to/project quality run --suite tests --baseline baseline.json --baseline-sha256 "$FROZEN_SHA" --reason local --receipt /path/to/new-receipt
python -m foundry --project /path/to/project quality status --suite tests --baseline baseline.json --baseline-sha256 "$FROZEN_SHA" --receipt /path/to/new-receipt
python -m foundry --project /path/to/project quality status --suite tests --baseline baseline.json --baseline-sha256 "$FROZEN_SHA" --store "$STORE"
```

接手、恢复和交付时使用同一环境执行 status --store。STORE 是 pytest 插件的专用回执目录，例如项目下 .runs/pytest，勿混入业务运行或其他文件。按同项目同范围计划的本机启动时间选最新一份重新核对，缺损、同一时间无法区分或未结束均不可通过。用 --receipt 查看旧记录。此入口依赖本机时钟和目录完整性，无法鉴别删除整份记录或跨主机时钟漂移。需要接入宿主接手流程才会自动执行。

复查返回 stale 时，若基线和套件范围未变，previous 保留上次执行的节点数、遗漏和首个差异。它仅使用上次的收集、选测和实跑记录，不代表当前覆盖，也不回推历史文件系统。previous.exit 是测试进程原始退出码，最终结果以复查状态为准。

受阻和已结束的回执都需绑定启动计划摘要。旧受阻记录缺少摘要时，整个目录的自动复查返回 invalid，无法确认该记录是否应排在最近一次通过之后。保留原目录和原判，登记旧路径及阻塞原因，在新专用目录按相同基线完整复跑后再复查。不要事后补写旧摘要。此检查不能防止计划和结果同时被改写。

run 执行指定目录或 Python 文件。保留项目 addopts 和 PYTEST_ADDOPTS，在 PYTHONPATH 前加入项目根。独立收集保留被筛掉的节点，并与 test_*.py、*_test.py 文件核对。缺失整文件须查排除依据。自定义命名和同文件内未收集的新测试仍需人工核实。

FROZEN_SHA 应由独立冻结记录提供。命令只验证一致性，不能证明提供者身份。缺摘要时对齐结果为 unverified。用 --input 追加项目外相关源码路径，用 --env-key 追加非敏感业务环境变量名，两项均可重复。两次命令须保持相同参数。复查核对源码、解释器、安装包名与版本、可读的 RECORD 安装清单摘要、检查脚本、Python 与 pytest 配置和声明输入。缺清单、手工改动安装文件但未更新清单、未声明的业务配置及外部服务仍需独立核实。仅判 local-pytest 层。日志和回执保留在授权目录，项目内使用 .runs。无回执、未结束、阻塞、失效、过期、未验、失败均非零。

当判据、执行器或记录器可能在原安装路径内修改时，用目标测试解释器核实实际加载的包目录，将这些目录写入本地配置的 `input`，或逐个传入 `--input`。仅登记源码仓无法覆盖从安装包加载的判据。优先登记影响验收的具体目录，避免扫描整个虚拟环境。更换安装路径后重新核对登记项。已登记文件内容变化时复查返回 `stale`，`changed` 包含 `additional`。该检查不证明包来源可信。

从发行根运行。只在可信项目使用，收集阶段会加载插件、测试模块和 conftest。默认使用目标项目 .venv/bin/python，可用 --python 指定解释器绝对路径。suite 相对目标项目，报告和新输出文件相对命令工作目录。

```bash
python -m foundry --project /path/to/project quality coverage --suite tests \
  --baseline baseline.json --report actual.json --out audit-01.json
```

两份输入均为 JSON，files 是项目相对路径文件计划，nodes 是 pytest nodeid 到 passed、failed 或 skipped 的映射，status 为整批 pytest 整数退出码。基线来自独立冻结的历史执行。节点对照限于指定子树，整批失败仍阻止成功退出。当前发现与历史节点并集构成待核范围，差异可重叠。缺基线节点、退出不成功、节点缺失或异常返回非零。输出文件不覆盖，可能含参数化测试数据，留在授权目录。aligned 仅说明清单与回执对齐，版本、排除理由、业务验收均需另核。命令不执行测试正文。

已有项目先按其现行 AGENTS、业务契约、Checklist 和授权行动。不要使用 init 覆盖业务目录，不使用 upgrade 迁移非 Foundry 项目。借助 [Delivery Foundry](https://github.com/df654158736/delivery-foundry) 的接入方式，在自然阶段边界先复用三项核心方法和当前台账，后按需要接入真链、评测与 Reviewer。

先核实际正常入口、合法身份和范围、当前模型/工具/Skill/提示词、配置/依赖、原始交互与实际可观察证据。以一个获准任务及独立 Oracle 建立基线；不要求替换现有 Harness。继续对已通过/失败/阻塞/恢复的全过程按第一准则归因。

## 可选现有 Target 适配

在**独立评测目录**下准备 evals/cases.json、evals/oracle.py、evals/target.py。
由可信开发者实现：

    def make_session(root, fixture, recorder):
        # Return an object with ask(prompt: str) -> str.
        # Bind the authorized target, identity, environment, and side-effect policy.
        # fixture=True uses a controlled target; otherwise use the authorized real entry.
        # Call recorder.add(...) only for events actually observed.
        ...

需要释放临时资源时，`make_session` 可以返回由 `contextlib.contextmanager` 创建的上下文管理器，在其中 `yield` 一个具有 `ask` 方法的会话。每题创建一次，跨轮复用，结束或异常时退出，再执行评分。直接返回带 `ask` 方法的对象仍走原路径，由适配器管理其生命周期。适配器应拒绝未授权模式，禁止吞掉执行异常。

从已安装 Foundry 发行根调用：

    python -m foundry --project /path/to/evaluation-workspace eval --external-target --fixture

真实模式去掉 --fixture 前需独立授权和核对真实接线。此接口执行项目自有可信 Python，
不是不可信插件沙箱，也不授予网络、生产或写操作权限。不要把原始凭据写入报告。
每题创建独立 session；ask 返回实际用户收到的正文，不返回预期答案。适配器应保留真实
回执、状态、实际模型/工具证据等脱敏引用，可用 recorder.add(kind, run_id, ...) 追加观察；
事件类型与字段只按实际可观测情况使用。仅有用户正文的黑盒仍可评业务/交互，
内部过程、资源和归因不足时保持未判。外部 Target 不借用本机 FOUNDRY_MODEL 或工程
business 摘要冒充真实目标版本；用 --context 提供有依据的声明及目标构建引用，
实际观测另行验证。fixture/live 是请求模式，外部适配器须证明其实际执行层级。

外部评测每批读取一次 evals/target.py，各题使用同一份入口源码创建会话。run.json 与 quality replay 的 adapter_digest 是这份源码的 SHA-256。它不覆盖导入的模块、远端服务、模型或数据。旧批次无此记录时保留空值。target_version 缺失时仍须独立核对目标版本。

外部项目若有本地 business 目录，运行时另记 local_business_digest，目录不存在时明确记为 null。quality verify 核对适配器和本地目录，变更、增删目录或旧批次缺字段时要求复跑。历史回放保留原记录。本地摘要不能证明远端部署版本或实际加载的外部数据。

Oracle 仅在评测过程读取，不跨入口注入业务；已存在评测器可以通过 assess 适配，
不得修改冻结原题、原评分或为题目设计生产逻辑。先验正常入口、失败反例、动态澄清及
缺证据路径。既有项目无需依赖 Foundry 内置运行时或复制其全套源码。

## 已有项目的交付与接续

在业务工作树根核对 AGENTS.md、当前分支、未提交修改和授权。若需要安装工具，回到 Agent Foundry 源码或解压后的发行目录，按 `scripts/delivery/GUIDE.md` 安装。业务项目无需复制安装包。返回业务仓运行 `delivery --version`，确认 `framework` 为 `agent`。

### 选择现行清单

运行 `git rev-parse --path-format=absolute --git-common-dir`。普通 Git 工作树返回的 `.git` 目录所在父目录就是主工作目录。分支名不决定资料归属。核对主工作目录中的配置。

| 配置 | 接续依据 | 入口 |
| --- | --- | --- |
| 团队 `.delivery/project.json` | `SPEC.md`、`docs/CHECKLIST.md` 或映射指定的原件 | `delivery status` |
| 个人 `.delivery/project.local.json` 或未跟踪且指定个人模式的 `project.json` | `.delivery/CHECKLIST.md` 索引、需求的 START.md、规格与分项依据、工程验证记录 | `delivery check --brief` |
| 无绑定 | 项目自有规范、活动清单及实际证据 | 按项目规则继续，接入前确认资料归属 |

个人配置优先，两份配置共存时须属于同一框架。只有团队 `.delivery/project.json` 可以由 Git 跟踪。克隆仓库不会恢复个人资料、历史会话或授权。换机时先停止写入，核对并恢复可信备份，保留工作区标识。遇到资料缺失或框架冲突时先查明原因，不覆盖原件。

### 首次绑定与日常使用

新建或首次克隆的共享项目，核对配置里的目标、规范、清单和授权后，在主仓建立本机基线。

```bash
delivery bind < .delivery/project.json
delivery status
```

个人项目先按 `delivery guide` 准备个人配置、索引和需求原件。使用个人配置首次绑定时运行 `delivery bind < .delivery/project.local.json`。已有基线直接接续。关联工作树无需重绑，不复制个人目录。

- 在个人项目的原会话说「把刚才讨论的内容新建为独立需求」，或调用 `$delivery-new`。按用户目标组织验收，待取舍问题单列。新建后在需求概览核对范围，开发和签收各需明确授权。
- 查看个人需求用 `delivery next --id R03 --brief`，明确接手时换用 `--resume`，以实际编号替换 R03。关联会话只用于定位。先看主仓 `.delivery/requirements/R03/START.md`，按需读 OPEN.md、SPEC.md 和 verification.json。未生成摘要的项目按原索引查阅。
- 在执行树运行 `delivery update R03` 获取原件和 revision，按实际成果写回。并发更新同一需求时先复读并合入差异。保留原始失败、修复结果、未验证条件和实际被测版本。
- 共享看板用 `delivery dashboard --no-open` 生成，来源变化后核实并加 `--refresh`。个人工作台首次在主仓运行 `delivery manage enable`，随后用 `delivery dashboard` 打开。本机入口含私有资料，不上传、不转发。

### 交付判断

按独立用户结果拆分核心业务验收，技术验证和专项场景单列。已有混合主项保留编号和历史证据，按 `delivery guide` 中的分项结果说明整理。核实环境、身份、版本、条件和判据后复用有效证据。分项确认、原主项和整体签收分别记录。任何类别的未达标或待取舍都保留阻塞。

工程测试、真实运行、轨迹评分与业务验收分别取证。质量检查沿用项目原入口。需要额外授权、投入或改变范围时，主动说明实际影响、建议、代价、剩余风险和可推进的阶段，由负责人决定。已明确的决定不重复询问。
