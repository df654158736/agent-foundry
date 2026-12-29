# Agent Foundry 的交付工具

## 从发行目录安装

在 Linux 或 WSL 的本地文件系统使用 Git 和 Python 3.10 以上版本。交付工具只用标准库，Agent Foundry 业务运行时仍按框架的 Python 版本安装。以下命令在框架源码或解压后的发行目录运行。

```bash
python3 scripts/delivery/flow.py check
python3 scripts/delivery/flow.py install
export PATH="${XDG_BIN_HOME:-$HOME/.local/bin}:$PATH"
```

第一步按 [版本锁](core.lock.json) 核对来源标识、协议、摘要、文件清单和版本。只从可信发行包安装。安装程序按框架分目录保存版本，遇到已有的其他启动入口会停止。需要隔离旧安装时，先将 `XDG_DATA_HOME` 和 `XDG_BIN_HOME` 指向两个新的独立目录，再执行上述命令。后续在同一环境中使用。

## 接手业务项目

进入业务仓根目录，运行 `delivery --version`，确认 `framework` 为 `agent`。用 `delivery guide` 查看与安装版本匹配的命令说明。项目归属不符时先核对工作目录和配置。首次绑定、资料恢复及工作树操作见[接入指南](../../docs/adopt.md#已有项目的交付与接续)。

- 共享项目运行 `delivery status` 核对现行任务。获准后用 `delivery dashboard --no-open` 生成离线快照，来源变化后先核实再加 `--refresh`。
- 个人项目按项目规则运行 `delivery check --brief`。主仓首次运行 `delivery manage enable` 启用工作台，需要 Linux 或 WSL 用户会话及用户级 systemd。执行 `delivery dashboard` 打开页面。页面可见且空闲时约每 4 秒检查本机资料变化。入口含访问凭据，请勿分享。
- 两种模式都可在主仓用 `delivery verify . --out .delivery/dashboard/index.html` 核对已有入口，预期返回 `matched`。关联工作树使用主仓交付资料，按执行树核实代码和证据。

## 个人工作台

按需求编号接续。先读本次范围、未证条件和原始失败，按实际授权补齐缺口。复用同版证据前核实身份、环境、条件和判据。核心业务、技术验证、专项场景分别核对。样本结论仅适用于已验证范围。

能力矩阵读取工程行为表与能力表，按表头展示核对条件、验证方式和可选的补充断言、本地断言范围、尚不能证明的条件。缺引用按主引用统计，未证条件可单独筛选。其他可在本机展示的列用 `.delivery/reference/agent.json` 的 `displayColumns` 声明表头列表。资料映射展示脱敏基线。质量检查、金标评测和真实业务验收各用自己的证据。

更新回执含 `considerTradeoff` 时，先判断是否需要负责人取舍。说明建议、代价、剩余阻塞、补验条件及对评审、验收和发布的影响，已有答复不重复确认。脚本按退出码判断执行结果，保存标准输出的 JSON 时保留标准错误提醒，或从回执读取该字段。

## 外部验证证据

使用外部运行目录时，维护者可一次性在本机配置 `$XDG_DATA_HOME/codex-delivery/agent-evidence/<target>.json`。默认数据目录为 `~/.local/share`，target 取项目内 delivery status 输出。示例为 `{"directory":"/absolute/path/to/runs","since":1790000000}`。since 为需要追溯的起始 Unix 秒。仅配置可信的专用目录，使用不含敏感信息的独立批次目录名，如 R12-run-01。每批使用新目录，名称由需求编号、连字符及字母数字、点、横线或下划线组成。

检查仅核对直属批次目录内普通文件的修改时间及需求清单引用，跳过链接，不读取外部文件正文。未引用的批次或比清单更新的材料会提示核对。会话轻检按变化提醒，接续及重新加载工作台时可再看。保存回执等也可能触发提示，先核原件再按已有流程在清单中引用目录名。不自动修改进度、执行验证或签收。未配置、嵌套文件、目录外材料和未落盘结果不在发现范围内。删除本机配置即可停用。

## 升级与回退

在新发行目录运行 `python3 scripts/delivery/flow.py install --upgrade`。存在上一版本时可运行 `python3 scripts/delivery/flow.py rollback`。这两个命令只切换 Agent 版工具，不迁移项目，回退前要核对资料格式和备份。切换后在业务项目中复查版本、状态和已有快照。

维护者从 [Delivery Foundry](https://github.com/df654158736/delivery-foundry) 的可信发布版本取得 `core.zip` 和 `core.lock.json`，核对源码复建结果与摘要后一起替换。不要直接编辑压缩包。运行 `python3 scripts/delivery/flow.py check` 和 `uv run --frozen python -m unittest discover -s tests -p 'test_delivery*.py'`。安装与测试均无需同级仓库。
