"""Offline index of scoped AgentGauge output. Never load a target."""
from hashlib import sha256
import json
import math
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from .label import reject_constant, unique_object


def read(folder, ref):
    path = (folder / ref).resolve(strict=True)
    if not path.is_relative_to(folder) or path.suffix != ".json":
        raise ValueError("invalid evidence reference")
    raw = path.read_bytes()
    return json.loads(raw, object_pairs_hook=unique_object, parse_constant=reject_constant), sha256(raw).hexdigest()


def foundry_cases(folder, data):
    if data["schema"] != 1 or data["state"] != "complete" or data["target"] not in ("builtin", "external"):
        raise ValueError("unsupported or incomplete Foundry run")
    if data["planned"] != [a["case"] for a in data["attempts"]]:
        raise ValueError("incomplete Foundry denominator")
    target = "foundry" if data["target"] == "builtin" else "external"
    cases = []
    for i, item in enumerate(data["attempts"], 1):
        directory = f"attempt-{i}"
        if item["attempt"] != directory or item["status"] not in ("pass", "fail", "error"):
            raise ValueError("invalid Foundry attempt")
        for name in ("case.json", "delivery.json", "interaction.json", "trace.jsonl", "agentgauge-trace.json"):
            path = (folder / directory / name).resolve(strict=True)
            if not path.is_relative_to(folder) or sha256(path.read_bytes()).hexdigest() != item["evidence"][name]:
                raise ValueError("Foundry evidence changed")
        ref = f"{directory}/agentgauge-trace.json"
        trace, checksum = read(folder, ref)
        passed = item["status"] == "pass"
        if passed and (not item["checks"] or any(v is not True for v in item["checks"].values())):
            raise ValueError("invalid Foundry verdict")
        cases.append(dict(case=item["case"], passed=passed, attempts=[
            dict(attempt=1, session_id=trace["session_id"], passed=passed, trace_ref=ref, digest=checksum)
        ]))
    return dict(run_id=data["run"], target=target, cases=cases,
                adapter_digest=data.get("adapter_digest") if target == "external" else None,
                target_version=data["business_digest"] if target == "foundry" else None)


def validate_manifest(manifest, rows):
    """Mirror AgentGauge's v2 wire contract without importing its runtime or targets."""
    fields = {"schema_version", "scope", "dataset_sha256", "cases", "execution",
              "concurrency", "evaluator_sha256"}
    if (not isinstance(manifest, dict) or set(manifest) != fields
            or type(manifest["schema_version"]) is not int or manifest["schema_version"] != 2
            or not isinstance(manifest["scope"], str) or type(manifest["concurrency"]) is not int
            or manifest["concurrency"] < 1):
        raise ValueError("invalid execution manifest")
    cases, execution = manifest["cases"], manifest["execution"]
    if (not isinstance(cases, dict) or not isinstance(execution, dict)
            or cases.keys() != rows.keys() or execution.keys() != rows.keys()):
        raise ValueError("inconsistent case denominator")
    digests = list(cases.values())
    if manifest["evaluator_sha256"] is not None:
        digests.append(manifest["evaluator_sha256"])
    payload = json.dumps(cases, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()
    if (any(not isinstance(d, str) or not re.fullmatch("[0-9a-f]{64}", d) for d in digests)
            or sha256(payload).hexdigest() != manifest["dataset_sha256"]):
        raise ValueError("invalid manifest fingerprint")
    for key, policy in execution.items():
        if (not isinstance(policy, dict) or set(policy) != {"runs", "required_passes", "deterministic", "l2_checks"}
                or type(policy["deterministic"]) is not bool or not isinstance(policy["l2_checks"], dict)
                or any(type(w) not in (int, float) or w < 0 or not math.isfinite(w)
                       for w in policy["l2_checks"].values())):
            raise ValueError(f"invalid execution policy: {key}")


def check_execution(data, rows):
    manifest = data.get("manifest")
    if manifest is None:
        return "unverified"
    validate_manifest(manifest, rows)
    execution = manifest["execution"]
    for case in data["cases"]:
        key = case["case"]
        row = rows[key]
        policy = execution[key]
        runs, required = policy["runs"], policy["required_passes"]
        attempts = row["attempts"]
        if (type(runs) is not int or type(required) is not int or not 1 <= required <= runs
                or len(attempts) != runs or max(attempts) != runs):
            raise ValueError(f"inconsistent attempt denominator: {key}")
        passed = sum(a["passed"] for a in attempts.values())
        if row["passed"] != (passed >= required):
            raise ValueError(f"inconsistent case verdict: {key}")
        if "pass_rate" in case and case["pass_rate"] != f"{passed}/{runs}":
            raise ValueError(f"inconsistent pass rate: {key}")
    return "matched"


def replay(scope, run_id, store):
    scope = scope.resolve(strict=True)
    if not run_id or Path(run_id).name != run_id or run_id in (".", ".."):
        raise ValueError("invalid run id")
    folder = (scope / run_id).resolve(strict=True)
    if folder != scope / run_id or store.resolve().is_relative_to(scope):
        raise ValueError("invalid scope or output directory")
    data, digest = read(folder, "run.json")
    if "run_id" not in data and "run" in data:
        data = foundry_cases(folder, data)
    if data["run_id"] != run_id or not data["cases"] or not data["target"]:
        raise ValueError("inconsistent run")
    rows = {}
    sessions = set()
    for case in data["cases"]:
        key = case["case"]
        if not key or key in rows or not case["attempts"] or type(case["passed"]) is not bool:
            raise ValueError("invalid case")
        attempts = {}
        for item in case["attempts"]:
            number = item["attempt"]
            if type(number) is not int or number < 1 or number in attempts:
                raise ValueError("invalid attempt")
            ref = item.get("trace_ref")
            if not isinstance(ref, str) or not ref.strip():
                raise ValueError(f"missing trace reference: case={key}, attempt={number}")
            try:
                trace, checksum = read(folder, ref)
            except FileNotFoundError as exc:
                raise ValueError(f"missing trace file: case={key}, attempt={number}") from exc
            if item.get("digest", checksum) != checksum:
                raise ValueError("trace changed")
            identity = dict(target=data["target"], case=key, attempt=number, session_id=item["session_id"])
            session = item["session_id"]
            if (not isinstance(session, str) or not session.strip() or type(trace["attempt"]) is not int
                    or any(trace[k] != v for k, v in identity.items())):
                raise ValueError("trace identity mismatch")
            if session in sessions:
                raise ValueError(f"reused session: case={key}, attempt={number}")
            sessions.add(session)
            if type(item["passed"]) is not bool:
                raise ValueError("invalid attempt verdict")
            attempts[number] = dict(passed=item["passed"], trace=checksum, turns=len(trace["turns"]))
        rows[key] = dict(passed=case["passed"], attempts=attempts)
    execution_check = check_execution(data, rows)
    summary = data.get("summary", {})
    if "pass_total" in summary and summary["pass_total"] != f"{sum(row['passed'] for row in rows.values())}/{len(rows)}":
        raise ValueError("inconsistent pass total")
    domain = sha256(os.fsencode(scope)).hexdigest()
    record = dict(scope=domain, run=run_id, original=digest, target=data["target"],
                  target_version=data.get("target_version") or None,
                  gauge_version=data.get("agentgauge_version") or None, cases=rows)
    store.mkdir(mode=0o700, parents=True, exist_ok=True)
    index = store / sha256(json.dumps([domain, run_id]).encode()).hexdigest()
    encoded = json.dumps(record, sort_keys=True).encode()
    with NamedTemporaryFile(dir=store) as temp:
        temp.write(encoded)
        temp.flush()
        try:
            os.link(temp.name, index)
            state = "indexed"
        except FileExistsError:
            if index.read_bytes() != encoded:
                raise ValueError("different evidence for the same scoped run")
            state = "unchanged"
    return dict(state=state, run=run_id, cases=len(rows), index=str(index), execution_check=execution_check,
                adapter_digest=data.get("adapter_digest"),
                target_version=record["target_version"], gauge_version=record["gauge_version"],
                failed=sum(not row["passed"] for row in rows.values()))
