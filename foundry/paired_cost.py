"""Descriptive paired costs. A complete ledger does not establish net benefit."""
from hashlib import sha256
import json
from math import isfinite
from statistics import median

from .label import reject_constant, unique_object


METRICS = ("wall", "delivery_seconds", "wait_seconds", "human_minutes", "repeats",
           "rework_rounds", "model_calls", "tokens", "setup_minutes")


def contract(spec):
    if isinstance(spec, list):
        return spec, None, {}
    if not isinstance(spec, dict):
        raise ValueError("invalid paired contract")
    checks = spec.get("checks", {})
    if "checks" in spec and (not isinstance(checks, dict) or not checks or any(
            not isinstance(k, str) or not k.strip() or v not in ("allow", "block")
            for k, v in checks.items())):
        raise ValueError("invalid quality checks")
    if "block_error" in spec and ("block_exit" not in spec or not isinstance(spec["block_error"], str)
                                  or not spec["block_error"].strip()):
        raise ValueError("invalid expected block error")
    if "block_exit" in spec and (type(spec["block_exit"]) is not int
            or not 1 <= spec["block_exit"] <= 125 or len(checks) != 1
            or set(spec) - {"wall_limits", "block_error"} != {"orders", "checks", "block_exit"}):
        raise ValueError("invalid expected block exit")
    if "wall_limits" in spec:
        limits = spec["wall_limits"]
        if (not isinstance(limits, dict) or set(limits) != {"median", "worst"}
                or any(type(x) not in (int, float) or not isfinite(x) for x in limits.values())
                or limits["median"] > limits["worst"]):
            raise ValueError("invalid paired limits")
    if set(spec) - {"block_exit", "block_error", "wall_limits"} == {"orders", "checks"}:
        return spec["orders"], None, checks
    if set(spec) - {"checks"} != {"orders", "nodes", "receipt_nodes", "wall_limits"}:
        raise ValueError("invalid paired contract")
    counts = spec["receipt_nodes"]
    if (type(spec["nodes"]) is not int or spec["nodes"] <= 0
            or not isinstance(counts, dict) or counts.keys() - {"A", "B"}
            or any(type(n) is not int or not 0 < n <= spec["nodes"] for n in counts.values())):
        raise ValueError("invalid paired counts or limits")
    return spec["orders"], spec, checks


def observation_for(row, name):
    observation = row.get("checks", {}).get(name)
    if not isinstance(observation, dict):
        return "unknown", None
    evidence = observation.get("evidence")
    decision = observation.get("decision")
    if decision not in ("allow", "block") or not isinstance(evidence, str) or not evidence.strip():
        return "unknown", None
    return decision, evidence


def quality_counts(runs, checks, failures, invalid_runs):
    quality = {}
    for arm in "AB":
        quality[arm] = {}
        for expected, metric in (("allow", "false_blocks"), ("block", "misses")):
            errors = total = unknown = 0
            for (i, side), row in runs.items():
                if side != arm:
                    continue
                for name, wanted in checks.items():
                    if wanted != expected:
                        continue
                    total += 1
                    decision, evidence = observation_for(row, name)
                    if (row["group"], i, arm) in invalid_runs:
                        decision = "unknown"
                    if decision == "unknown":
                        unknown += 1
                    elif decision == expected:
                        continue
                    else:
                        errors += 1
                    failures.append(dict(group=row["group"], i=i, arm=arm, check=name,
                                         expected=expected, decision=decision, evidence=evidence))
            quality[arm][metric] = dict(total=total, unknown=unknown, errors=errors,
                                        rate=errors / total if total and not unknown else None)
    return quality


def evidence_errors(row, spec, seen):
    errors = []
    if (any(type(row.get(k)) is not int or row[k] != spec["nodes"] for k in ("count", "expected"))
            or row.get("missing") != [] or row.get("extra") != []):
        errors.append("population")
    if type(row.get("repeats")) is not int or row["repeats"] != 0:
        errors.append("repeats")
    n = spec["receipt_nodes"].get(row["arm"])
    if n is None:
        return errors
    receipt = row.get("receipt")
    if (not isinstance(receipt, dict) or row.get("state") != "passed"
            or receipt.get("state") != "passed" or receipt.get("aligned") is not True
            or any(type(receipt.get(k)) is not int or receipt[k] != n
                   for k in ("expected", "discovered", "recorded"))):
        errors.append("receipt")
    else:
        ref = receipt.get("evidence")
        if not isinstance(ref, str) or not ref.strip() or ref in seen:
            errors.append("receipt_reference")
        else:
            seen.add(ref)
    return errors


def summarize(plan, rows):
    expected = []
    contracts = {group: contract(spec) for group, spec in plan.items()}
    for group, (orders, _, _) in contracts.items():
        if (not group or not isinstance(orders, list) or not orders
                or any(order not in ("AB", "BA") for order in orders)):
            raise ValueError("invalid paired plan")
        expected.extend((group, i, arm) for i, order in enumerate(orders) for arm in order)
    if not expected or len(rows) != len(expected):
        raise ValueError(f"expected {len(expected)} runs, received {len(rows)}")
    failures = []
    invalid_runs = set()
    seen = set()
    for row, key in zip(rows, expected):
        if type(row["i"]) is not int or (row["group"], row["i"], row["arm"]) != key:
            raise ValueError(f"missing, duplicated or out-of-order run at {key}")
        if type(row["code"]) is not int or row.get("wall") is None:
            raise ValueError(f"missing exit or elapsed time at {key}")
        for field in METRICS:
            value = row.get(field)
            if value is not None and (type(value) not in (int, float) or value < 0
                                      or type(value) is float and not isfinite(value)):
                raise ValueError(f"invalid {field} at {key}")
        for field in ("repeats", "rework_rounds", "model_calls", "tokens"):
            if row.get(field) is not None and type(row[field]) is not int:
                raise ValueError(f"invalid count {field} at {key}")
        if row.get("wait_seconds") is not None and row["wait_seconds"] > row["wall"]:
            raise ValueError(f"wait_seconds exceeds wall at {key}")
        if "start_ns" in row or "end_ns" in row:
            start, end = row.get("start_ns"), row.get("end_ns")
            if (type(start) is not int or type(end) is not int or end < start
                    or abs(row["wall"] - (end - start) / 1e9) > 1e-9):
                raise ValueError(f"invalid elapsed time at {key}")
        _, spec, checks = contracts[key[0]]
        observed = row.get("checks", {})
        if not isinstance(observed, dict) or observed.keys() - checks.keys():
            raise ValueError(f"unexpected checks at {key}")
        errors = evidence_errors(row, spec, seen) if spec else []
        group_plan = plan[key[0]]
        expected_code = 0
        if isinstance(group_plan, dict) and "block_exit" in group_plan:
            decision, _ = observation_for(row, next(iter(checks)))
            if decision == "block":
                expected_code = group_plan["block_exit"]
        if (errors or row["code"] != expected_code or row.get("state") not in (None, "passed") or row.get("missing")
                or row.get("extra") or row.get("expected") != row.get("count")):
            invalid_runs.add(key)
            failures.append(dict(group=key[0], i=key[1], arm=key[2], code=row["code"],
                                 state=row.get("state"), log=row.get("log"), errors=errors))
    groups = {}
    for group, (orders, spec, checks) in contracts.items():
        runs = {(r["i"], r["arm"]): r for r in rows if r["group"] == group}
        quality = quality_counts(runs, checks, failures, invalid_runs) if checks else None
        incomplete = {f["i"] for f in failures if f["group"] == group and "i" in f}
        metrics = {}
        for field in METRICS:
            differences = []
            for i in range(len(orders)):
                if field == "delivery_seconds" and i in incomplete:
                    differences.append(None)
                    continue
                a, b = (runs[i, arm].get(field) for arm in "AB")
                differences.append(None if a is None or b is None else b - a)
            if None in differences:
                metrics[field] = None if all(x is None for x in differences) else dict(delta=differences)
            else:
                metrics[field] = dict(delta=differences, median=median(differences),
                                      worst=max(differences))
        groups[group] = dict(pairs=len(orders), metrics=metrics)
        if quality:
            groups[group]["quality"] = quality
        if isinstance(plan[group], dict) and "wall_limits" in plan[group]:
            limits = plan[group]["wall_limits"]
            groups[group]["wall_limits"] = limits
            for stat, limit in limits.items():
                value = metrics["wall"][stat]
                if value > limit:
                    failures.append(dict(group=group, metric="wall", stat=stat, value=value, limit=limit))
    return dict(groups=groups, failures=failures, net_benefit="unverified",
                state="failed" if failures else "descriptive")


def original_matches(base, row, name, spec, parse):
    decision, evidence = observation_for(row, name)
    if not evidence:
        return False
    try:
        path = (base / evidence).resolve()
        if not path.is_relative_to(base) or not path.is_file():
            return False
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != row["checks"][name].get("sha256"):
            return False
        receipt = parse(raw)
        if (type(receipt.get("delivery_seconds")) is not type(row.get("delivery_seconds"))
                or receipt.get("delivery_seconds") != row.get("delivery_seconds")):
            return False
        for key in ("group", "i", "arm", "run_id", "code", "start_ns", "end_ns", "wall"):
            if type(receipt[key]) is not type(row[key]) or receipt[key] != row[key]:
                return False
        if "block_exit" not in spec:
            return receipt["decisions"][name] == decision
        result = parse(receipt["stdout"])
        if result.get("action") != "verify":
            return False
        if decision == "allow":
            return result.get("ok") is True and not result.get("error")
        return (result.get("ok") is False and "block_error" in spec
                and result.get("error") == spec["block_error"])
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        return False


def report(plan, pin, ledger):
    raw = plan.read_bytes()
    if sha256(raw).hexdigest() != pin:
        raise ValueError("paired plan digest mismatch")
    records = ledger.read_bytes()
    def parse(data):
        value = json.loads(data, parse_constant=reject_constant, object_pairs_hook=unique_object)
        if not isinstance(value, dict):
            raise ValueError("expected paired plan or record object")
        return value

    specs = parse(raw)
    rows = [parse(line) for line in records.splitlines()]
    base = ledger.parent.resolve()
    runs = set()
    end = None
    for row in rows:
        spec = specs[row["group"]]
        if isinstance(spec, dict) and "checks" in spec:
            run_id = row.get("run_id")
            if not isinstance(run_id, str) or not run_id.strip() or run_id in runs:
                raise ValueError("missing or reused paired run ID")
            runs.add(run_id)
            start, stop = row.get("start_ns"), row.get("end_ns")
            if (type(start) is not int or type(stop) is not int or stop <= start
                    or end is not None and start < end):
                raise ValueError("missing, overlapping or unordered paired clock")
            end = stop
        if isinstance(spec, dict) and isinstance(row.get("checks"), dict):
            for name in contract(spec)[2]:
                if not original_matches(base, row, name, spec, parse):
                    row["checks"][name] = None
    result = summarize(specs, rows)
    return dict(result, plan_digest=pin, ledger_digest=sha256(records).hexdigest())
