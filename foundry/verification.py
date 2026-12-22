"""Verify frozen run evidence against the current project, never rewrite it."""
import json

from .project import ROOT, digest_files, extension, local_business_digest
from .privacy import scrub
from .provenance import CONTEXT_FIELDS
from .quality import assess_evidence, names, require
from .review import accepted, complete_run, evidence_hash, latest


def toolset(events, spec, turn):
    installed, selected = set(spec["tools"]), set(spec["selected"])
    allowed = selected | set(spec["infrastructure"])
    if spec["target"] == "external":
        policies = [e for e in events if e["kind"] == "tool_policy"]
        require(len(policies) == 1, f"轮 {turn} 缺少唯一工具快照")
        policy = policies[0]
        actual = {k: names(policy[k], k, empty=True)
                  for k in ("installed", "registered", "selected", "bound")}
        require(actual["installed"] == installed and selected <= actual["registered"] <= installed
                and actual["selected"] == actual["bound"] == selected, f"轮 {turn} 注册或绑定漂移")
    inputs = [e for e in events if e["kind"] == "model_input"]
    require(inputs, f"轮 {turn} 缺少模型输入")
    for event in inputs:
        loaded = names([t.get("function", t)["name"] for t in event["tools"]], "模型工具", empty=True)
        require(selected <= loaded <= allowed,
                f"轮 {turn} 模型工具差异 {sorted((selected - loaded) | (loaded - allowed))}")
    called = {e["tool"] for e in events if e["kind"] == "tool_request"}
    require(called <= allowed, f"轮 {turn} 调用未选工具")
    return called & installed


def verify(root, folder, mode, spec, items):
    report = complete_run(folder)
    require(report["mode"] == mode and report["target"] == spec["target"], "运行模式或目标不符")
    require(report["planned"] == list(items), "必须运行完整用例集")
    require(report["eval_digest"] == digest_files(root, (root / "evals").rglob("*")), "评测资产已变更")
    if spec["target"] == "builtin":
        require(report["business_digest"] == digest_files(root, (root / "business").rglob("*")), "业务已变更")
    else:
        require(report.get("adapter_digest") == evidence_hash(root / "evals/target.py"), "外部适配器摘要缺失或变化")
        require("local_business_digest" in report
                and report["local_business_digest"] == local_business_digest(root), "本地业务摘要缺失或变化")
    require(report["runtime_digest"] == digest_files(ROOT / "foundry", (ROOT / "foundry").glob("*.py"))
            and report["lock_digest"] == evidence_hash(ROOT / "uv.lock"), "运行时或依赖锁已变更")
    if mode == "live":
        context = report["declared_context"] or {}
        require(all(isinstance(context.get(k), str) and context[k].strip().lower() not in ("", "unknown")
                    for k in CONTEXT_FIELDS), "真实验收缺少环境证据引用")
    called = set()
    for i, attempt in enumerate(report["attempts"], 1):
        key = attempt["case"]
        require(attempt["status"] == "pass" and attempt["checks"]
                and all(v is True for v in attempt["checks"].values()), f"{key} 自动检查未通过")
        path = folder / f"attempt-{i}"
        for name in ("trace.jsonl", "case.json", "delivery.json", "interaction.json", "agentgauge-trace.json"):
            require(evidence_hash(path / name) == attempt["evidence"][name], f"{key} 证据变更 {name}")
        transcript = json.loads((path / "interaction.json").read_text())
        require(json.loads((path / "case.json").read_text()) == scrub(items[key]), f"{key} 用例不符")
        require(len(transcript) == len(items[key]["turns"]) and [t["answer"] for t in transcript]
                == attempt["answers"] == json.loads((path / "delivery.json").read_text()), f"{key} 交互不完整")
        for turn, (step, exchange) in enumerate(zip(items[key]["turns"], transcript, strict=True), 1):
            if isinstance(step, str):
                require(exchange["prompt"] == scrub(step), f"{key} 轮 {turn} 用户问题与原题不符")
        exported = json.loads((path / "agentgauge-trace.json").read_text())
        require([(t["index"], t["prompt"]) for t in exported["turns"]]
                == [(i, t["prompt"]) for i, t in enumerate(transcript, 1)]
                and exported["answer"] == transcript[-1]["answer"], f"{key} 导出交互不一致")
        events = [json.loads(line) for line in (path / "trace.jsonl").read_text().splitlines()]
        require([e["prompt"] for e in events if e["kind"] == "user_turn"] == [t["prompt"] for t in transcript],
                f"{key} 用户交互与轨迹不一致")
        checks = assess_evidence(extension(root / "evals/oracle.py").assess, items[key], attempt["answers"], events)
        require(checks == attempt["checks"] and all(v is True for v in checks.values()), f"{key} 复评与原分不符")
        for turn in range(1, len(transcript) + 1):
            called |= toolset([e for e in events if e["turn"] == turn], spec, turn)
        if mode == "live":
            decision = latest(folder, i)
            require(accepted(decision, require_process=True) and decision["case"] == key
                    and decision["run"] == report["run"] and decision["evidence_sha256"],
                    f"{key} 需当前有效的业务、正文、过程、效率复核")
    return {"mode": mode, "run": report["run"], "called": sorted(called), "selected": spec["selected"]}
