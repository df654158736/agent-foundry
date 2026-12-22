# AgentGauge 同仓模块

本模块在 Foundry 仓库中维护 AgentGauge 核心包、记录器、通用测试和依赖锁。保留原包名、CLI 与 Target 接口。业务题库、身份、领域评分器和在线编排留在消费仓。

接手时运行 `bash ci/guards.sh --resume`，使用已准备的本地 .venv 复查最近一次 packages 测试。不安装依赖、不重跑测试，也不代替完整脚本的包边界检查。未准备环境时先按下方说明同步。出现过期时核对变化并运行完整脚本。

在此目录用 Python 3.12 和 uv 执行。离线首次运行需预置锁定依赖和两版构建器缓存。

同仓验收运行 `bash ci/guards.sh`。脚本仅在测试进程加载上级目录中的 Foundry 插件，两个 wheel 均不依赖 Foundry。初始 `ci/baseline.json` 从独立评审 JUnit 报告提取，核心 187 项，记录器 8 项。新增测试自动计入，删除、改名或排除已登记节点需核对变更并独立复审基线与脚本中的摘要。回执在 `.runs/pytest`，以脚本退出状态和回执共同判定。各包的 pytest 夹具限制常见套接字连接和数据报发送，不能代替操作系统网络隔离。

```bash
uv sync --frozen --all-packages
uv run --frozen --all-packages pytest -q
uv run --frozen --all-packages ruff check .
bash ci/guards.sh
uv build --all-packages --wheel --out-dir dist
```

核心本地候选 0.4.0.dev10+foundry.1 使用 Hatchling 1.33.0，记录器 0.3.1.dev1 使用 1.32.4。两个原制品的摘要见专项 M0 审计。严禁覆盖已交付的同版本包。候选只在独立目录离线安装，禁止放入共享索引。仅固定 ==0.4.0.dev10 也可能匹配本地版本，消费方应继续使用原制品锁与摘要。回退时从原锁重建隔离环境，核对安装版本及摘要，保留原始运行记录。不得将开发者本地目录作为跨仓依赖。
