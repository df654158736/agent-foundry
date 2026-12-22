"""Compare independent pytest discovery with scoped file plans and node receipts."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time


def source_files(root, scope, patterns=()):
    suite = root / scope
    if suite.is_file():
        return {scope}
    matches = {"test_*.py", "*_test.py", *patterns}
    return {p.relative_to(root).as_posix() for p in suite.rglob("*.py")
            if p.is_file() and any(p.match(pattern) for pattern in matches)}


def affected(root, scope, baseline, additional=None):
    """Only a pinned inventory may opt into a smaller per-change denominator."""
    from .quality import impact, names

    policy = baseline.get("impact")
    if policy is None:
        return None
    base = policy["commit"]
    if len(base) not in (40, 64) or any(c not in "0123456789abcdef" for c in base):
        raise ValueError("expected a frozen commit")
    mapping = policy["files"]
    files = {n.partition("::")[0] for n in baseline["nodes"] if n.startswith((scope + "/", scope + "::"))}
    if not files or set(mapping) != files:
        raise ValueError("impact map must cover every baseline file in scope")
    if policy.get("additional", {}) != (additional or {}):
        return dict(base=base, reason="external_inputs_changed", exempt=[])
    caps = [dict(id=f, paths=[f, *sorted(names(mapping[f], f))]) for f in sorted(files)]
    try:
        plan = impact(root, caps, base)
    except subprocess.CalledProcessError:
        return dict(base=base, reason="history_unavailable", exempt=[])
    from fnmatch import fnmatchcase
    high = names(policy.get("full", []), "full", empty=True)
    if not plan["changed"] or plan["unmapped"] or any(
        fnmatchcase(p, g) for p in plan["changed"] for g in high
    ):
        plan["retest"] = sorted(files)
        return dict(base=base, reason="full", exempt=[], impact=plan)
    return dict(base=base, reason="mapped", exempt=sorted(files - set(plan["retest"])), impact=plan)


def retirement_issue(record, suite, source, current, actual, planned, review_root):
    if not isinstance(record, dict) or record.get("decision") != "approved":
        return "not_approved"
    if not source or record.get("source") != source or record.get("scope") != suite:
        return "unverified_scope_or_version"
    if any(not isinstance(record.get(k), str) or not record[k].strip()
           for k in ("owner", "reviewer", "reason", "evidence")):
        return "incomplete_review"
    if record["owner"].strip().casefold() == record["reviewer"].strip().casefold():
        return "self_review"
    try:
        expires = datetime.strptime(record["expires"], "%Y-%m-%d").date()
    except (KeyError, ValueError, TypeError):
        return "invalid_expiry"
    if expires < datetime.now(timezone.utc).date():
        return "expired"
    try:
        path = (review_root / record["evidence"]).resolve(strict=True)
        if (not path.is_relative_to(review_root) or not path.is_file()
                or sha256(path.read_bytes()).hexdigest() != record.get("evidence_sha256")):
            return "review_evidence_changed"
    except (ValueError, TypeError, RuntimeError, OSError):
        return "review_evidence_changed"
    nodes = record.get("replacements")
    if (not isinstance(nodes, list) or not nodes or not all(isinstance(n, str) for n in nodes)
            or len(set(nodes)) != len(nodes)):
        return "invalid_replacements"
    if any(n not in current or n.partition("::")[0] not in planned or actual.get(n) != "passed"
           for n in nodes):
        return "replacement_not_passed"
    return None


def reconcile(suite, discovered, baseline, report, candidates=(), exempt=(), overrides=(),
              *, reviewed_source=None, review_root=None):
    prefix = (suite + "/", suite + "::")
    current = set(discovered)
    if not current or len(current) != len(discovered) or any(not n.startswith(prefix) for n in current):
        raise ValueError("empty, duplicate or out-of-scope discovery")
    for data in (baseline, report):
        if not isinstance(data["nodes"], dict) or not isinstance(data["files"], list):
            raise ValueError("expected nodes map and file list")
        if not all(isinstance(f, str) for f in data["files"]) or type(data["status"]) is not int:
            raise ValueError("invalid report")
    old = {n for n in baseline["nodes"] if n.startswith(prefix)}
    actual = {n: v for n, v in report["nodes"].items() if n.startswith(prefix)}
    # Never exempt a removed or newly discovered node, even in an unrelated file.
    optional = {n for n in old & current if n.partition("::")[0] in exempt}
    planned = set(report["files"])
    retired, pending = {}, {}
    records = baseline.get("retirements", {})
    if not isinstance(records, dict):
        raise ValueError("invalid retirement inventory")
    for node in sorted((old - current) & records.keys()):
        record = records[node]
        issue = retirement_issue(record, suite, reviewed_source, current, actual, planned, review_root)
        if issue:
            pending[node] = issue
        else:
            retired[node] = record
            optional.difference_update(record["replacements"])
    expected = (old | current) - optional - retired.keys()
    # Business contracts may require functions outside the primary discovery scope.
    required = baseline.get("required_functions", [])
    if not isinstance(required, list) or any(
        not isinstance(name, str) or "::" not in name or "[" in name for name in required
    ) or len(required) != len(set(required)):
        raise ValueError("invalid required_functions")
    observed = set()
    incomplete = set()
    if required:
        wanted = set(required)
        for node, outcome in report["nodes"].items():
            name = node.partition("[")[0]
            if name in wanted:
                observed.add(name)
                if outcome != "passed":
                    incomplete.add(node)
        incomplete.update(n for n in report.get("deselected", []) if n.partition("[")[0] in wanted)
        incomplete.update(wanted - observed)
    gaps = {
        "required_functions": incomplete,
        "collection_overrides": set(overrides) | set(report.get("collection_overrides", [])),
        "uncollected_files": set(candidates) - {n.partition("::")[0] for n in current},
        "removed": old - current - retired.keys(),
        "unplanned": {n for n in expected if n.partition("::")[0] not in planned},
        "missing": expected - actual.keys(),
        "unexpected": actual.keys() - (old | current),
        "failed": {n for n, v in actual.items() if v == "failed"},
        "failed_outside_scope": {n for n, v in report["nodes"].items()
                                 if v == "failed" and n not in actual},
        "skipped": {n for n, v in actual.items() if v == "skipped"},
        "unknown": {n for n, v in actual.items() if v not in ("passed", "failed", "skipped")},
    }
    return {
        "aligned": bool(old) and not any(gaps.values()) and report["status"] == 0,
        "baseline_nodes": len(old), "discovered": len(current), "expected": len(expected),
        "required_function_count": len(required),
        "added": sorted(current - old), "retired": retired, "pending_retirements": pending,
        "recorded": len(actual.keys() & expected), "optional": len(optional), "report_exit": report["status"],
        "absent_in_both": sorted(current - old - actual.keys()),
        "gaps": {k: sorted(v) for k, v in gaps.items()},
    }


def test_scope(root, name):
    suite = (root / name).resolve()
    if not (suite.is_dir() or suite.is_file() and suite.suffix == ".py"):
        raise ValueError("expected a test directory or Python file")
    scope = suite.relative_to(root).as_posix()
    if suite == root or scope.startswith(("-", "@")):
        raise ValueError("invalid test scope")
    return scope


def project_env(root):
    paths = [str(root)]
    if os.getenv("PYTHONPATH"):
        paths.append(os.environ["PYTHONPATH"])
    return {**os.environ, "PYTHONPATH": os.pathsep.join(paths)}


def audit(root, args):
    start = time.monotonic()
    scope = test_scope(root, args.suite)
    inputs = {}
    reports = []
    for label, path in (("baseline", args.baseline), ("report", args.report)):
        raw = path.read_bytes()
        inputs[label] = {"path": str(path.resolve()), "sha256": sha256(raw).hexdigest()}
        reports.append(json.loads(raw))
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "nodes.json"
        python = (args.python or root / ".venv/bin/python").absolute()
        cmd = [python, "-B", Path(__file__).with_name("pytest_discovery.py"), scope, path]
        subprocess.run(cmd, cwd=root, check=True, stdout=subprocess.DEVNULL,
                       env=project_env(root))
        inventory = json.loads(path.read_bytes())
    nodes = inventory["nodes"]
    comparison = reconcile(scope, nodes, *reports, source_files(root, scope, inventory["python_files"]),
                           overrides=inventory["collection_overrides"])
    gaps = comparison.pop("gaps")
    absent = comparison.pop("absent_in_both")
    summary = dict(comparison, scope=scope, inputs=inputs, version_status="unverified",
                   seconds=round(time.monotonic()-start, 3), absent_in_both=len(absent),
                   counts={k: len(v) for k, v in gaps.items()}, evidence=str(args.out.resolve()))
    with args.out.open("x", encoding="utf8") as stream:
        json.dump(dict(summary, nodes=sorted(nodes), gaps=gaps, absent_nodes=absent), stream, indent=2)
    return summary
