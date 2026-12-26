# Agent Foundry 的交付工具

## 从发行目录安装

在 Linux 或 WSL 的本地文件系统使用 Git 和 Python 3.10 以上版本。交付工具只用标准库，Agent Foundry 业务运行时仍按框架的 Python 版本安装。以下命令在框架源码或解压后的发行目录运行。

```bash
python3 scripts/delivery/flow.py check
python3 scripts/delivery/flow.py install
export PATH="${XDG_BIN_HOME:-$HOME/.local/bin}:$PATH"
```

第一步按 [版本锁](core.lock.json) 核对来源标识、协议、摘要、文件清单和版本。只从可信发行包安装。安装程序按框架分目录保存版本，遇到已有的其他启动入口会停止。需要隔离旧安装时，先将 `XDG_DATA_HOME` 和 `XDG_BIN_HOME` 指向两个新的独立目录，再执行上述命令。后续在同一环境中使用。

## 在业务项目中核对

进入项目根目录，运行 `delivery --version` 确认 `framework` 为 `agent`，用 `delivery guide` 查看已安装版本的完整指南。新生成的共享项目核对原件后才运行 `delivery bind < .delivery/project.json`。已有绑定直接运行 `delivery status`。项目归属不匹配时先检查所在目录与绑定，不借用其他框架的安装。

需要查看项目进度时运行 `delivery dashboard --no-open`。首次生成的页面位于 `.delivery/dashboard/index.html`。用 `delivery verify . --out .delivery/dashboard/index.html` 核对，预期返回 `matched`。过期时先核实原件，再运行 `delivery dashboard --refresh --no-open`。共享和个人模式的 Git 边界见[接入指南](../../docs/adopt.md#已有项目的交付与接续)。

## 升级与回退

在新发行目录运行 `python3 scripts/delivery/flow.py install --upgrade`。存在上一版本时可运行 `python3 scripts/delivery/flow.py rollback`。这两个命令只切换 Agent 版工具，不迁移项目，回退前要核对资料格式和备份。切换后在业务项目中复查版本、状态和已有快照。

维护者从 [Delivery Foundry](https://github.com/df654158736/delivery-foundry) 的可信发布版本取得 `core.zip` 和 `core.lock.json`，核对源码复建结果与摘要后一起替换。不要直接编辑压缩包。运行 `python3 scripts/delivery/flow.py check` 和 `uv run --frozen python -m unittest discover -s tests -p 'test_delivery*.py'`。安装与测试均无需同级仓库。

## 个人模式兼容说明

0.35.12 支持 Agent Foundry 个人工作台。确认个人模式并完成资料迁移后，在项目根运行 `delivery check --brief`、`delivery manage enable` 和 `delivery dashboard`。按原需求编号维护进展，能力矩阵读工程 CSV，资料映射读脱敏基线。引入个人模式不改变工程质量检查、模型运行或真实验收授权。保留原框架身份，个人 .delivery 整体排除出 Git。工具回滚必须配套恢复对应项目格式。

0.35.16 起，个人能力矩阵兼容旧八列行为表，按表头读取可选的「补充断言」「本地断言范围」「尚不能证明」。缺引用按主引用统计，未证条件可单独筛选。记录来自工程表，无需另填。接续阻塞阶段或核对收尾回执时，先对照本需求原始失败和未证条件，继续授权内可补的工作。涉及新增授权、投入或风险取舍时，向负责人说明建议、代价、补验条件及评审、验收和发布影响。已有答复不重复确认。

0.35.17 将关键收尾提醒置于更新 JSON 开头，并同步输出到标准错误。保存回执时保留标准错误可见，封装命令时透传或读取 considerTradeoff。按实际退出码判断命令成功。能力矩阵自动展示核对条件、验证方式，并按验证方式筛选。另有可公开的项目列时，可在 .delivery/reference/agent.json 用 displayColumns 声明表头列表，原表无须改造。
