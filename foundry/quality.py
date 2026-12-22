"""Opt-in acceptance checks. The business project owns the contract and oracle."""
import json
import os
import subprocess
from fnmatch import fnmatchcase
from pathlib import Path

from .project import extension


def require(condition, message):
    if not condition:
        raise ValueError(message)


def names(values, label, *, empty=False):
    require(isinstance(values, list) and (values or empty)
            and all(isinstance(v, str) and v.strip() == v and v for v in values)
            and len(values) == len(set(values)), f"{label} 缺失、为空或重复")
    return set(values)


def draft(root, args):
    """Project a single capability without assigning business semantics by case order."""
    from hashlib import sha256
    from .interaction import cases
    from .label import reject_constant, unique_object

    ids = [item["id"] for item in cases(root)]
    roles = args.roles or []
    require(not roles or names(roles, "roles") <= set(ids), "指定了未知用例")
    tools = selected = None
    sources = {"evals/cases.json": sha256((root / "evals/cases.json").read_bytes()).hexdigest()}
    if args.target == "builtin":
        require(not args.trace, "内置工具直接读取项目注册")
        tools = selected = builtin_tools(root)
        sources["business/tools.py"] = sha256((root / "business/tools.py").read_bytes()).hexdigest()
    elif args.trace:
        path = (root / args.trace).resolve(strict=True)
        require(path.is_relative_to(root), "工具快照超出项目")
        raw = path.read_bytes()
        sources[str(path.relative_to(root))] = sha256(raw).hexdigest()
        previous = None
        for line in raw.splitlines():
            event = json.loads(line, object_pairs_hook=unique_object, parse_constant=reject_constant)
            if event["kind"] != "tool_policy":
                continue
            policy = {k: names(event[k], k, empty=True)
                      for k in ("installed", "registered", "selected", "bound")}
            require(policy["selected"] == policy["bound"] <= policy["registered"] <= policy["installed"],
                    "工具快照不一致")
            require(previous is None or previous == policy, "工具快照发生变化，请按适用范围拆分")
            previous = policy
        require(previous is not None, "缺少工具快照")
        tools, selected = sorted(previous["installed"]), sorted(previous["selected"])
    cap = dict.fromkeys(("id", "goal", "owner", "invariant", "allowed", "retire", "paths",
                         "normal", "negative", "variant"))
    cap.update(zip(("normal", "negative", "variant"), roles))
    cap["tools"] = tools
    spec = dict(schema=1, target=args.target, tools=tools, selected=selected,
                infrastructure=None, capabilities=[cap])
    missing = [k for k, v in spec.items() if v is None]
    missing.extend("capabilities[0]." + k for k, v in cap.items() if v is None)
    return dict(state="draft", draft=spec, missing=missing, sources=sources,
                unassigned=[key for key in ids if key not in roles])


def builtin_tools(root):
    tools = extension(root / "business/tools.py").TOOLS
    return sorted(names([getattr(t, "name", None) or t.__name__ for t in tools], "实际工具", empty=True))


def contract(root):
    from .interaction import cases
    items = {item["id"]: item for item in cases(root)}
    spec = json.loads((root / "evals/quality.json").read_text())
    require(spec["schema"] == 1 and spec["target"] in ("builtin", "external"), "未知质量契约或目标")
    inventory = names(spec["tools"], "tools", empty=True)
    selected = names(spec["selected"], "selected", empty=True)
    require(not inventory.intersection(names(spec["infrastructure"], "infrastructure", empty=True)),
            "业务工具与基础工具重叠")
    require(selected <= inventory, "选择了未安装工具")
    if spec["target"] == "builtin":
        actual = set(builtin_tools(root))
        require(actual == inventory == selected, f"内置工具漂移，实际 {sorted(actual)}")
    caps = spec["capabilities"]
    names([c["id"] for c in caps], "能力 ID")
    mapped, covered = set(), set()
    for cap in caps:
        key = cap["id"]
        mapped.update(names(cap["tools"], key, empty=True))
        names(cap["paths"], key + " paths")
        refs = [cap[k] for k in ("normal", "negative", "variant")]
        covered.update(names(refs, key + " 正常、反例、变体应独立"))
        covered.update(names(cap.get("extra", []), key + " extra", empty=True))
        for field in ("goal", "owner", "invariant", "allowed", "retire"):
            require(isinstance(cap[field], str) and cap[field].strip(), f"{key} 缺少 {field}")
    require(covered == items.keys(), f"未映射或不存在的用例 {sorted(covered ^ items.keys())}")
    require(mapped == inventory, f"工具映射有差异 {sorted(mapped ^ inventory)}")
    return spec, items


def history(root, revision, spec, items):
    """Compare independent Git inputs without importing historical code."""
    require(len(revision) in (40, 64) and all(c in "0123456789abcdef" for c in revision),
            "需要完整的独立基线提交 SHA")
    def load(name):
        raw = subprocess.check_output(["git", "-C", root, "show", f"{revision}:./evals/{name}.json"])
        return json.loads(raw)

    def index(records):
        names([row["id"] for row in records], "历史 ID")
        return {row["id"]: row for row in records}

    def probes(records):
        return sorted(json.dumps(dict(p, fail=sorted(p["fail"])), sort_keys=True) for p in records)

    old = load("quality")
    before = index(old["capabilities"])
    after = index(spec["capabilities"])
    original = index(load("cases"))
    current_probes = json.loads((root / "evals/probes.json").read_text())
    changed = lambda a, b: sorted(k for k in a.keys() & b.keys() if a[k] != b[k])
    return dict(removed_capabilities=sorted(before.keys() - after.keys()),
                removed_cases=sorted(original.keys() - items.keys()),
                changed_capabilities=changed(before, after), changed_cases=changed(original, items),
                changed_tools=[k for k in ("tools", "selected", "infrastructure")
                               if sorted(spec[k]) != sorted(old[k])],
                changed_target=old["target"] != spec["target"],
                changed_probes=probes(load("probes")) != probes(current_probes))


def impact(root, caps, base):
    def paths(*args):
        data = subprocess.check_output(["git", "-C", root, *args, "-z", "--", "."])
        return set(data.decode().split("\0")) - {""}

    require(not base.startswith("-"), "需要 Git 基线版本")
    changed = paths("diff", "--relative", "--no-renames", "--name-only", base)
    changed |= paths("ls-files", "--others", "--exclude-standard")
    hits = {p: [c["id"] for c in caps if any(fnmatchcase(p, g) for g in c["paths"])]
            for p in sorted(changed)}
    unknown = [p for p, ids in hits.items() if not ids]
    ids = [c["id"] for c in caps if unknown or any(c["id"] in v for v in hits.values())]
    return {"changed": hits, "unmapped": unknown, "retest": ids}


def assess_evidence(assess, case, answers, events):
    """Keep trusted project scorers from accidentally editing run evidence."""
    # Match the on-disk JSON types, including the distinction between 1 and true.
    original = json.dumps((case, answers, events), ensure_ascii=False, allow_nan=False)
    inputs = json.loads(original)
    checks = assess(*inputs)
    require(json.dumps(inputs, ensure_ascii=False, allow_nan=False) == original,
            "Oracle 改写了用例、回答或事件，请使用局部副本")
    require(isinstance(checks, dict) and checks
            and all(isinstance(k, str) and k.strip() and type(v) is bool for k, v in checks.items()),
            "Oracle 需要返回带检查名称的非空布尔字典")
    return dict(checks)


def check_scorer(root, caps, items):
    probes = json.loads((root / "evals/probes.json").read_text())
    assess = extension(root / "evals/oracle.py").assess
    expected = {(c["id"], kind) for c in caps for kind in ("correct", "wrong", "equivalent", "insufficient")}
    seen = set()
    for probe in probes:
        key = probe["capability"], probe["kind"]
        require(key in expected, f"未知评分样本 {key}")
        cap = next(c for c in caps if c["id"] == key[0])
        require(probe["case"] in [cap[k] for k in ("normal", "negative", "variant")] + cap.get("extra", []),
                f"{key} 用例不属于该能力")
        case = items[probe["case"]]
        answers = probe["answers"]
        require(isinstance(answers, list) and len(answers) == len(case["turns"])
                and all(isinstance(a, str) for a in answers), f"{key} 回答轮数或类型不符")
        checks = assess_evidence(assess, case, answers, probe["events"])
        failed = {k for k, v in checks.items() if not v}
        require(failed == names(probe["fail"], str(key), empty=True)
                and bool(failed) == (key[1] in ("wrong", "insufficient")), f"{key} 实际失败项 {sorted(failed)}")
        seen.add(key)
    require(seen == expected, f"缺少评分样本 {sorted(expected - seen)}")
    return len(probes)


def configure(parser):
    commands = parser.add_subparsers(dest="action", required=True)
    proposal = commands.add_parser("draft", help="从现有用例和工具生成契约草稿，仅输出 JSON")
    proposal.add_argument("--target", choices=("builtin", "external"), required=True)
    proposal.add_argument("--trace", type=Path, help="外部项目内含 tool_policy 的 JSONL")
    proposal.add_argument("--roles", nargs=3, metavar=("NORMAL", "NEGATIVE", "VARIANT"))
    refs = commands.add_parser("references", help="只核对登记说明的本地链接和契约引用")
    refs.add_argument("--plan", required=True, type=Path)
    refs.add_argument("--plan-sha256", required=True)
    cost = commands.add_parser("cost", help="按冻结顺序逐对统计成本，不推断净收益")
    cost.add_argument("ledger", type=Path)
    cost.add_argument("--plan", required=True, type=Path)
    cost.add_argument("--plan-sha256", required=True)
    label = commands.add_parser("label", help="读取候选事实与同轨迹判定，不晋升金标")
    label.add_argument("recipe", type=Path)
    label.add_argument("--revision", required=True)
    label.add_argument("--policy", type=Path, required=True)
    label.add_argument("--policy-sha256", required=True)
    replay = commands.add_parser("replay", help="核对指定范围的 AgentGauge 历史记录，不执行 Target")
    replay.add_argument("run_id")
    replay.add_argument("--store", type=Path, required=True)
    replay.add_argument("--target-version", help="独立冻结的 Target 版本，缺失或不符返回非零")
    commands.add_parser("resume", help="按项目环境登记复查本地测试，无登记显示未启用")
    for action in ("run", "status"):
        command = commands.add_parser(action, help="运行或核对本地 pytest 证据")
        command.add_argument("--suite", required=True)
        command.add_argument("--python", type=Path)
        command.add_argument("--baseline", type=Path, required=True)
        if action == "status":
            source = command.add_mutually_exclusive_group(required=True)
            source.add_argument("--receipt", type=Path)
            source.add_argument("--store", type=Path, help="从专用回执目录复查最近启动的同项目同范围计划")
        else:
            command.add_argument("--receipt", type=Path, required=True)
        command.add_argument("--baseline-sha256", help="独立冻结的历史报告摘要")
        command.add_argument("--env-key", action="append", default=[], help="参与复验的非敏感业务配置名")
        command.add_argument("--input", action="append", type=Path, default=[],
                             help="额外参与复验的源码文件或目录，可重复指定")
        if action == "run":
            command.add_argument("--reason", required=True)
    coverage = commands.add_parser("coverage", help="独立发现 pytest 节点，核对历史与实跑记录")
    coverage.add_argument("--suite", required=True)
    coverage.add_argument("--python", type=Path)
    for flag in ("--baseline", "--report", "--out"):
        coverage.add_argument(flag, type=Path, required=True)
    check = commands.add_parser("check", help="核对能力、规则、工具和用例映射")
    check.add_argument("--baseline-commit", help="独立冻结的完整提交 SHA")
    commands.add_parser("impact", help="计算受影响能力").add_argument("--base", default="HEAD")
    commands.add_parser("scorer", help="执行独立评分样本")
    verify = commands.add_parser("verify", help="检查整批证据和评分样本")
    verify.add_argument("--baseline-commit", help="独立冻结的完整提交 SHA")
    verify.add_argument("run", type=Path)
    verify.add_argument("--mode", choices=("fixture", "live"), required=True)


def execute(root, args):
    result = {"action": args.action}
    try:
        if args.action == "draft":
            print(json.dumps(result | draft(root, args), ensure_ascii=False))
            return 0
        if args.action == "references":
            from hashlib import sha256
            from .quality_run import reference_gaps
            raw = (root / args.plan).read_bytes()
            require(sha256(raw).hexdigest() == args.plan_sha256, "reference plan digest mismatch")
            references = json.loads(raw)
            gaps = reference_gaps(root, references, include_new=True)
            result.update(level="local-references", documents=sorted(references), gaps=gaps,
                          plan_digest=args.plan_sha256, state="failed" if gaps else "passed")
            print(json.dumps(result, ensure_ascii=False))
            return int(bool(gaps))
        if args.action == "cost":
            from .paired_cost import report
            result.update(report(root / args.plan, args.plan_sha256, root / args.ledger))
            print(json.dumps(result, ensure_ascii=False))
            return 1 if result["failures"] else 0
        if args.action == "label":
            from .label import candidate
            result.update(candidate(root, args.recipe, args.revision, args.policy, args.policy_sha256))
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result["state"] == "candidate" else 1
        if args.action == "replay":
            from .gauge_history import replay
            result.update(replay(root, args.run_id, args.store))
            expected = args.target_version
            actual = result["target_version"]
            result["version_check"] = ("missing" if not actual else "unverified" if expected is None
                                       else "matched" if expected == actual else "mismatch")
            print(json.dumps(result, ensure_ascii=False))
            return 0 if expected is None or result["version_check"] == "matched" else 1
        if args.action in ("run", "status", "resume"):
            from .quality_run import check, latest_status, profile_enabled, profile_path, registered_status
            if args.action == "resume":
                result["profile"] = str(profile_path(root))
                if not profile_enabled(root):
                    result.update(state="disabled", summary="未启用本地 pytest 接手复查")
                    print(json.dumps(result, ensure_ascii=False))
                    return 1
                result.update(registered_status(root))
            else:
                result.update(latest_status(root, args) if getattr(args, "store", None) else check(root, args))
            result["summary"] = {
                "missing": "未找到回执，请运行已登记的测试入口",
                "unfinished": "尚无终态，请先核对执行进程及中断记录",
                "blocked": "执行受阻，请检查依赖、配置和日志",
                "invalid": "证据无效，请检查基线和回执完整性",
                "stale": "输入或计划变化，请复验受影响范围",
                "unverified": "未核验基线，请提供独立冻结摘要",
                "failed": "检查失败，请核对首个差异及原始日志",
                "passed": "本地测试通过，业务验收另核",
            }[result["state"]]
            for item in result.get("scopes", []):
                result["summary"] += f'，{item["scope"]} {item["state"]}'
                if "expected" in item:
                    result["summary"] += f' {item["recorded"]}/{item["expected"]}'
                if failure := item.get("first", {}).get("failed"):
                    result["summary"] += f' 首败 {failure}'
            if result.get("activity") == "running":
                result["summary"] = "本次测试仍在执行，请等待当前回执更新"
            elif result.get("activity") == "interrupted":
                result["summary"] = "本次测试已中断，请核对日志后决定是否补跑"
            if "expected" in result:
                result["summary"] += f'，已记录 {result["recorded"]}/{result["expected"]} 项'
            if result.get("retired") or result.get("pending_retirements"):
                result["summary"] += (f'，已复核替代 {len(result["retired"])} 项'
                                      f'，待复核 {len(result["pending_retirements"])} 项')
            if skipped := result.get("counts", {}).get("skipped"):
                node = result["first"]["skipped"]
                result["summary"] += f'，跳过 {skipped} 项，首项 {node}（{result["skip_reasons"][node]}）'
            if outside := result.get("counts", {}).get("failed_outside_scope"):
                result["summary"] += f'，同批次登记范围外失败 {outside} 项，首项 {result["first"]["failed_outside_scope"]}'
            if previous := result.get("previous"):
                result["summary"] += f'，上次执行记录 {previous["recorded"]}/{previous["expected"]} 项'
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result["state"] == "passed" else 1
        if args.action == "coverage":
            from .test_inventory import audit
            result.update(audit(root, args))
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result["aligned"] else 1
        baseline = os.environ.get("FOUNDRY_BASELINE_COMMIT")
        if args.action in ("check", "verify"):
            require(baseline is None or args.baseline_commit in (None, baseline),
                    "命令行基线与交付环境指定的基线冲突")
            baseline = baseline if baseline is not None else args.baseline_commit
            result.update(history="disabled" if baseline is None else "unverified", baseline=baseline)
        spec, items = contract(root)
        caps = spec["capabilities"]
        result.update(capabilities=[c["id"] for c in caps], cases=list(items), target=spec["target"])
        if args.action in ("check", "verify") and baseline is not None:
            delta = history(root, baseline, spec, items)
            result.update(differences=delta, history="changed" if any(delta.values()) else "aligned")
            require(not any(delta.values()), "历史契约发生变化，需要独立复核")
        if args.action == "impact":
            result.update(impact(root, caps, args.base))
        if args.action in ("scorer", "verify"):
            result["probes"] = check_scorer(root, caps, items)
        if args.action == "verify":
            from .verification import verify
            from .quality_run import profile_enabled, registered_status
            registered = profile_enabled(root)
            result["pytest"] = (registered_status(root) if registered
                                else {"state": "disabled"})
            result.update(verify(root, args.run, args.mode, spec, items))
            if registered:
                state = result["pytest"]["state"]
                require(state == "passed", f"已登记 pytest 状态为 {state}，请用 quality resume 查看详情")
    except (ValueError, OSError, KeyError, TypeError, AttributeError, subprocess.CalledProcessError) as exc:
        print(json.dumps(result | {"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result | {"ok": True}, ensure_ascii=False))
    return 0
