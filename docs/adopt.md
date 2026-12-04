# 已有智能体接入（不强制迁移运行时）

已有项目先按其现行 AGENTS、业务契约、Checklist 和授权行动。不要使用 init 覆盖业务目录，不使用 upgrade 迁移非 Foundry 项目。借助 [ai-driven-development](https://github.com/df654158736/ai-driven-development) 的接入方式，在自然阶段边界先复用三项核心方法和当前台账，后按需要接入真链、评测与 Reviewer。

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

Oracle 仅在评测过程读取，不跨入口注入业务；已存在评测器可以通过 assess 适配，
不得修改冻结原题、原评分或为题目设计生产逻辑。先验正常入口、失败反例、动态澄清及
缺证据路径。既有项目无需依赖 Foundry 内置运行时或复制其全套源码。
