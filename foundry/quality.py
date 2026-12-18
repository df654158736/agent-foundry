"""Opt-in acceptance checks. The business project owns the contract and oracle."""
import json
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


def contract(root):
    from .evaluation import cases
    items = {item["id"]: item for item in cases(root)}
    spec = json.loads((root / "evals/quality.json").read_text())
    require(spec["schema"] == 1 and spec["target"] in ("builtin", "external"), "未知质量契约或目标")
    inventory = names(spec["tools"], "tools", empty=True)
    selected = names(spec["selected"], "selected", empty=True)
    require(not inventory.intersection(names(spec["infrastructure"], "infrastructure", empty=True)),
            "业务工具与基础工具重叠")
    require(selected <= inventory, "选择了未安装工具")
    if spec["target"] == "builtin":
        tools = extension(root / "business/tools.py").TOOLS
        actual = names([getattr(t, "name", None) or t.__name__ for t in tools], "实际工具", empty=True)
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


def impact(root, caps, base):
    def paths(*args):
        data = subprocess.check_output(["git", "-C", root, *args, "-z", "--", "."])
        return set(data.decode().split("\0")) - {""}

    require(not base.startswith("-"), "需要 Git 基线版本")
    changed = paths("diff", "--no-renames", "--name-only", base)
    changed |= paths("ls-files", "--others", "--exclude-standard")
    hits = {p: [c["id"] for c in caps if any(fnmatchcase(p, g) for g in c["paths"])]
            for p in sorted(changed)}
    unknown = [p for p, ids in hits.items() if not ids]
    ids = [c["id"] for c in caps if unknown or any(c["id"] in v for v in hits.values())]
    return {"changed": hits, "unmapped": unknown, "retest": ids}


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
        checks = assess(case, answers, probe["events"])
        require(isinstance(checks, dict) and checks and all(type(v) is bool for v in checks.values()),
                f"{key} 评分器输出无效")
        failed = {k for k, v in checks.items() if not v}
        require(failed == names(probe["fail"], str(key), empty=True)
                and bool(failed) == (key[1] in ("wrong", "insufficient")), f"{key} 实际失败项 {sorted(failed)}")
        seen.add(key)
    require(seen == expected, f"缺少评分样本 {sorted(expected - seen)}")
    return len(probes)


def configure(parser):
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("check", help="核对能力、规则、工具和用例映射")
    commands.add_parser("impact", help="计算受影响能力").add_argument("--base", default="HEAD")
    commands.add_parser("scorer", help="执行独立评分样本")
    verify = commands.add_parser("verify", help="检查整批证据和评分样本")
    verify.add_argument("run", type=Path)
    verify.add_argument("--mode", choices=("fixture", "live"), required=True)


def execute(root, args):
    result = {"action": args.action}
    try:
        spec, items = contract(root)
        caps = spec["capabilities"]
        result.update(capabilities=[c["id"] for c in caps], cases=list(items), target=spec["target"])
        if args.action == "impact":
            result.update(impact(root, caps, args.base))
        if args.action in ("scorer", "verify"):
            result["probes"] = check_scorer(root, caps, items)
        if args.action == "verify":
            from .verification import verify
            result.update(verify(root, args.run, args.mode, spec, items))
    except (ValueError, OSError, KeyError, TypeError, AttributeError, subprocess.CalledProcessError) as exc:
        print(json.dumps(result | {"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result | {"ok": True}, ensure_ascii=False))
    return 0
