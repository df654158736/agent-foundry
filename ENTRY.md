# Agent Foundry · Codex 接手入口

从 GitHub 接手时先读 [项目规则](AGENTS.md) 和 [README](README.md)。在仓库根核对 `git status --short --branch`、`git remote -v`、`git rev-parse HEAD`。保留原有改动和 GitHub 远端。下文使用 Bash，Windows 建议 WSL。准备 Git、Python 3.12 和 uv 0.12.2，远程恢复另需 OpenSSH。仅在获准的本机安装依赖。

## 选择工作入口

- 维护框架或试跑示例时，按下文核对源码。公开示例无需恢复私人快照。
- 接手已有业务项目时，先按[项目接入说明](docs/adopt.md#已有项目的交付与接续)核对主仓、配置和授权。个人工作台和共享清单各按自身入口读取。缺少个人材料时说明缺口，保留现有绑定。

## 核对源码

```bash
uv sync --frozen
uv run --frozen --with pytest python -m pytest -q tests
.venv/bin/python -m foundry quality resume
```

首次未登记时 `resume` 返回 1 和 `disabled`。单独记录该状态，继续执行与之无关的检查。登记方法见[接入指南](docs/adopt.md)。

完整 GitHub 检出还包括 [AgentGauge](gauge/README.md)。在仓库根目录执行以下命令。源码发行 ZIP 只带模块说明，缺少源码时跳过并报告。

```bash
uv sync --directory gauge --frozen --all-packages
bash gauge/ci/guards.sh --resume
bash gauge/ci/guards.sh
```

第二条只核对既有记录，新机可能尚无记录。第三条运行离线检查并产生新记录。不要使用旧交接包中的同名副本。

## 核对随附的交付工具

从源码或解压后的发行目录运行 `python3 scripts/delivery/flow.py check`，对照[版本锁](scripts/delivery/core.lock.json)核实版本和摘要。仅运行示例或接收私有快照可跳过安装。接续业务项目按[安装指南](scripts/delivery/GUIDE.md)准备工具，在业务仓核对 `delivery --version`。按[接入指南](docs/adopt.md#已有项目的交付与接续)选择共享或个人入口，在实际工作树执行任务。

## 恢复私有材料

只接收用户指定的可信来源。没有私有包时可完成上述源码测试，明确报告未验证的快照与业务证据。已有 `.runs/handoff` 时先核对原件，不覆盖。需要接收另一份资料时用独立检出。

在以下两种方式中选一种。原始交接包 `foundry-cb3302d-private.zip` 已固定校验摘要。替换示例中的主机、用户名和路径，非默认端口示例使用 2222。

```bash
SOURCE='user@host:.local/share/dingang/handoffs/foundry-cb3302d-private.zip'
.venv/bin/python scripts/restore_snapshot.py --port 2222 "$SOURCE"
```

新归档由交出方另行提供可信 SHA-256。指定 `--sha256` 后无需改脚本，远程来源也支持此选项。不要使用来源不明的摘要。

```bash
.venv/bin/python scripts/restore_snapshot.py --sha256 "$TRUSTED_SHA256" "$LOCAL_ZIP"
```

运行 `.venv/bin/python scripts/publish_dashboard.py verify`，预期 `matched`。它检查交接正文与快照编号，业务是否通过需另行验收。当前 Git 提交以 GitHub 检出为准。查看 `.runs/handoff/ENTRY.md` 的业务背景，跳过原机克隆、bundle 和安装步骤。私有 `SPEC.md`、`CHECKLIST.md`、设计和快照均在该目录，不提交 Git。

## 查看 Dashboard

直接打开 `.runs/handoff/center.html`。记录交付判断、待决策事项、负责人和下一步。过期回执不能当作当前通过。七个历史页面用于追溯。需要比较当前项目状态时参见[只读复查](docs/adopt.md#只读复查多个项目)。

自动验证可使用 Node.js 22、npm 和 Chromium。已安装时跳过安装步骤。

```bash
npm install --prefix "$HOME/.local/share/agent-foundry/browser" --ignore-scripts --no-audit --no-fund playwright@1.58.2
"$HOME/.local/share/agent-foundry/browser/node_modules/.bin/playwright" install chromium
node scripts/check_dashboard.cjs "file://$PWD/.runs/handoff/center.html"
```

报告实际提交、快照编号、两个屏宽的菜单和开工说明检查、已通过与未验范围。仅接收不发布，不调用真实业务或部署服务。

## 更新与交出

仅用户主动要求更新时执行 `.venv/bin/python scripts/publish_dashboard.py manual`。明确交出时准备完整草稿，包含 Agent Foundry 和唯一的 `{{dashboard_snapshot}}`，移除旧校验注释，执行 `.venv/bin/python scripts/publish_dashboard.py handoff "$DRAFT"`。再次运行 verify 并核对版本。主动更新后旧交接与新页面可能显示 `different_version`，先查明原因。

发布需要已有快照、浏览器依赖和可信 `FOUNDRY_REPORT_STATUS_URL`。它应提供同一项目的清单与本地回执，参照 `scripts/quality_server.py` 的 `/status`。缺失时保留旧快照。交出命令仅更新入口和页面，归档仍需另行打包，ZIP 根目录须含 ENTRY.md、center.html、SPEC.md 和 CHECKLIST.md。只打包经授权的脱敏资料，并通过可信渠道提供校验摘要。
