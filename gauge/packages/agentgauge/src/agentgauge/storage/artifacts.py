"""评测运行产物与金标快照的对象存储同步。"""

from __future__ import annotations

import json
import mimetypes
from pathlib import Path

from .object_store import ObjectStore


def validate_run_evidence(run_dir: Path, *, scope: str, run_id: str) -> tuple[str, ...]:
    """Validate the W1 local evidence graph; ownership and W3 sealing remain separate."""
    from agentgauge.core.assessment import AssessmentPlan, AttemptAssessment, validate_assessment
    from agentgauge.core.collection import read_artifact, verify_evidence_index
    from agentgauge.core.evidence import ArtifactRef, AttemptReceipt, EvidenceIndex
    from agentgauge.core.experiment import ExperimentManifest

    try:
        run = json.loads((run_dir / "run.json").read_bytes())
        if not run.get("evidence_index_ref"):
            return ("EVIDENCE_INDEX_UNOBSERVED",)
        index_ref = ArtifactRef.model_validate(run["evidence_index_ref"])
        if index_ref.path != "evidence-index.json":
            raise ValueError("index path differs")
        index = EvidenceIndex.model_validate_json(read_artifact(run_dir, index_ref))
        manifest = ExperimentManifest.model_validate(run["manifest"])
        if (run["run_id"], manifest.scope, index.target) != (run_id, scope, run["target"]):
            raise ValueError("run identity differs")
        failures = verify_evidence_index(run_dir, index, scope=scope, run_id=run_id)
        if failures:
            return failures
        items = {item.ref.path: item for item in index.items}
        plan_item = items["assessment-plan.json"]
        if plan_item.kind != "plan":
            raise ValueError("plan kind differs")
        plan = AssessmentPlan.model_validate_json(read_artifact(run_dir, plan_item.ref))
        if (
            plan.scope != scope
            or {key: value.case_sha256 for key, value in plan.cases.items()} != manifest.cases
        ):
            raise ValueError("plan differs from manifest")
        results = {case["case"]: case for case in run["cases"]}
        if len(results) != len(run["cases"]) or set(results) != set(manifest.cases):
            raise ValueError("case coverage differs")
        for case_id, policy in manifest.execution.items():
            attempts = results[case_id]["attempts"]
            if sorted(attempt["attempt"] for attempt in attempts) != list(
                range(1, policy.runs + 1)
            ):
                raise ValueError("attempt coverage differs")
            for attempt in attempts:
                if attempt.get("committed") is not True:
                    raise ValueError("attempt submission unconfirmed")
                receipt_item = items[attempt["receipt_ref"]]
                if receipt_item.kind != "receipt":
                    raise ValueError("receipt kind differs")
                receipt = AttemptReceipt.model_validate_json(
                    read_artifact(run_dir, receipt_item.ref)
                )
                if (
                    receipt.run_id,
                    receipt.scope,
                    receipt.case,
                    receipt.attempt,
                    receipt.session_id,
                ) != (
                    run_id,
                    scope,
                    case_id,
                    attempt["attempt"],
                    attempt["session_id"],
                ):
                    raise ValueError("receipt differs from attempt")
                assessment_ref = receipt.assessment_ref
                if assessment_ref is None or assessment_ref.path != attempt["assessment_ref"]:
                    raise ValueError("assessment reference differs")
                if receipt.trace_ref is not None and receipt.trace_ref.path != attempt["trace_ref"]:
                    raise ValueError("trace reference differs")
                assessment = AttemptAssessment.model_validate_json(
                    read_artifact(run_dir, assessment_ref)
                )
                validate_assessment(plan.cases[case_id], assessment)
        return ()
    except (OSError, ValueError, TypeError, KeyError):
        return ("RUN_EVIDENCE_INVALID",)


def upload_tree(
    store: ObjectStore,
    source: Path,
    object_prefix: str,
    *,
    immutable: bool,
) -> int:
    """上传目录中的普通文件；金标快照用 ``immutable=True`` 禁止覆盖。"""
    if not source.is_dir():
        raise FileNotFoundError(source)
    count = 0
    for path in sorted(item for item in source.rglob("*") if item.is_file()):
        relative = path.relative_to(source).as_posix()
        key = "/".join(part.strip("/") for part in (object_prefix, relative) if part)
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        store.put_bytes(
            key,
            path.read_bytes(),
            content_type=content_type,
            if_absent=immutable,
        )
        count += 1
    return count


def upload_run(
    store: ObjectStore,
    run_dir: Path,
    *,
    runs_prefix: str,
    scope: str,
) -> int:
    if not scope.strip("/"):
        raise ValueError("上传评测运行必须提供 project/world scope")
    prefix = f"{runs_prefix.strip('/')}/scopes/{scope.strip('/')}/{run_dir.name}"
    return upload_tree(store, run_dir, prefix, immutable=False)


def publish_gold_snapshot(
    store: ObjectStore,
    cases_dir: Path,
    *,
    gold_prefix: str,
    version: str,
    scope: str,
) -> int:
    if not version or "/" in version or version in {".", ".."}:
        raise ValueError("金标版本必须是不可变的 Git commit/tag，且不能含 /")
    if not scope.strip("/"):
        raise ValueError("发布金标必须提供 project/world scope")
    prefix = f"{gold_prefix.strip('/')}/{version}/scopes/{scope.strip('/')}"
    return upload_tree(store, cases_dir, prefix, immutable=True)
