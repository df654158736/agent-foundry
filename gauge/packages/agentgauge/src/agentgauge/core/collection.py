"""Restricted local evidence capture and verification, independent of its producer."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from agentgauge.contracts.target import fetch_chain_if_supported
from agentgauge.core.evidence import (
    ArtifactRef,
    EvidenceBinding,
    EvidenceIndex,
    EvidenceItem,
    relative_path,
)
from agentgauge.core.trace import Chain, Trace


def json_bytes(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":")
    ).encode()


def json_ref(path: str, value: Any) -> ArtifactRef:
    return ArtifactRef(path=path, sha256=hashlib.sha256(json_bytes(value)).hexdigest())


def read_artifact(root: Path, ref: ArtifactRef) -> bytes:
    root = root.resolve()
    path = root / relative_path(ref.path)
    if not path.resolve().is_relative_to(root):
        raise ValueError("EVIDENCE_PATH_ESCAPES_ROOT")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != ref.sha256:
        raise ValueError("EVIDENCE_HASH_MISMATCH")
    return data


class EvidenceCollector:
    def __init__(self, root: Path, *, scope: str, run_id: str, target: str):
        self.root = root.resolve()
        self._index = EvidenceIndex(scope=scope, run_id=run_id, target=target)
        self._items: dict[str, EvidenceItem] = {}

    def check_identity(self, root: Path, *, scope: str, run_id: str, target: str) -> None:
        if (root.resolve(), scope, run_id, target) != (
            self.root,
            self._index.scope,
            self._index.run_id,
            self._index.target,
        ):
            raise ValueError("EVIDENCE_COLLECTOR_IDENTITY_MISMATCH")

    def put_json(
        self,
        path: str,
        value: Any,
        *,
        kind: str,
        binding: EvidenceBinding | None = None,
    ) -> ArtifactRef:
        return self._put(json_ref(path, value), json_bytes(value), kind=kind, binding=binding)

    def put_markdown(
        self,
        path: str,
        value: str,
        *,
        binding: EvidenceBinding,
    ) -> ArtifactRef:
        data = value.encode("utf-8")
        ref = ArtifactRef(
            path=path,
            sha256=hashlib.sha256(data).hexdigest(),
            media_type="text/markdown",
        )
        return self._put(ref, data, kind="report", binding=binding)

    def _put(
        self,
        ref: ArtifactRef,
        data: bytes,
        *,
        kind: str,
        binding: EvidenceBinding | None,
    ) -> ArtifactRef:
        path = ref.path
        item = EvidenceItem(ref=ref, kind=kind, binding=binding or EvidenceBinding())
        if path in {"run.json", "evidence-index.json", "seal.json"}:
            raise ValueError("EVIDENCE_RESERVED_PATH")
        destination = self.root / ref.path
        if not destination.resolve().is_relative_to(self.root):
            raise ValueError("EVIDENCE_PATH_ESCAPES_ROOT")
        old = self._items.get(path)
        if old is not None and old != item:
            raise ValueError("EVIDENCE_IMMUTABLE_CONFLICT")
        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            with destination.open("xb") as stream:
                stream.write(data)
        except FileExistsError:
            read_artifact(self.root, ref)
        self._items[path] = item
        return ref

    def validate_refs(self, refs: tuple[ArtifactRef, ...], binding: EvidenceBinding) -> None:
        for ref in refs:
            item = self._items.get(ref.path)
            if item is None or item.ref != ref:
                raise ValueError("EVIDENCE_NOT_INDEXED")
            if item.binding.case is not None and item.binding != binding:
                raise ValueError("EVIDENCE_ATTEMPT_MISMATCH")
            read_artifact(self.root, ref)

    def index(self) -> EvidenceIndex:
        return EvidenceIndex.model_validate(
            {
                **self._index.model_dump(),
                "items": tuple(self._items[path] for path in sorted(self._items)),
            }
        )

    def write_index(self) -> ArtifactRef:
        data = json_bytes(self.index().model_dump(mode="json"))
        path = self.root / "evidence-index.json"
        path.write_bytes(data)
        return ArtifactRef(path="evidence-index.json", sha256=hashlib.sha256(data).hexdigest())


@dataclass(frozen=True)
class EvidenceCapture:
    run_id: str
    scope: str
    phase: Literal["before", "after"]
    _collector: EvidenceCollector
    binding: EvidenceBinding | None = None

    def put_json(self, redacted_value: Any) -> ArtifactRef:
        data = json_bytes(redacted_value)
        digest = hashlib.sha256(data).hexdigest()
        return self._collector.put_json(
            f"context/{self.binding.try_id}/{self.phase}/{digest}.json"
            if self.binding is not None
            else f"context/{self.phase}/{digest}.json",
            redacted_value,
            kind="context",
            binding=self.binding,
        )


@dataclass(frozen=True)
class CollectedEvidence:
    trace_ref: ArtifactRef
    chain_ref: ArtifactRef | None
    chain: Chain | None
    gaps: tuple[str, ...]


async def collect_evidence(
    target: Any,
    trace: Trace,
    collector: EvidenceCollector,
    binding: EvidenceBinding,
) -> CollectedEvidence:
    expected = (binding.case, binding.attempt, binding.session_id, target.name)
    if (trace.case, trace.attempt, trace.session_id, trace.target) != expected:
        raise ValueError("TRACE_IDENTITY_MISMATCH")
    trace_ref = collector.put_json(
        f"traces/{trace.case}-{trace.attempt}.json",
        trace.model_dump(mode="json"),
        kind="trace",
        binding=binding,
    )
    try:
        chain = await fetch_chain_if_supported(target, trace.session_id)
        if chain is None:
            return CollectedEvidence(trace_ref, None, None, ("CHAIN_UNOBSERVED",))
        chain = Chain.model_validate(chain)
        if chain.session_id != trace.session_id:
            return CollectedEvidence(trace_ref, None, None, ("CHAIN_SESSION_MISMATCH",))
        chain_ref = collector.put_json(
            f"chains/{trace.session_id}.json",
            chain.model_dump(mode="json"),
            kind="chain",
            binding=binding,
        )
    except Exception:  # noqa: BLE001 - optional provider failure cannot fabricate chain coverage
        return CollectedEvidence(trace_ref, None, None, ("CHAIN_COLLECTION_ERROR",))
    gaps = tuple(
        f"CHAIN_COVERAGE_UNOBSERVED:{key}"
        for key, value in chain.coverage.model_dump().items()
        if not value
    )
    return CollectedEvidence(trace_ref, chain_ref, chain, gaps)


def verify_evidence_index(
    root: Path,
    index: EvidenceIndex,
    *,
    scope: str,
    run_id: str,
) -> tuple[str, ...]:
    """Verify hashes and content identities; this does not verify external authority."""
    from agentgauge.core.assessment import AttemptAssessment
    from agentgauge.core.evidence import AttemptReceipt
    from agentgauge.core.findings import Finding

    index = EvidenceIndex.model_validate(index.model_dump(mode="json"))
    if (index.scope, index.run_id) != (scope, run_id):
        return ("EVIDENCE_RUN_SCOPE_MISMATCH",)
    failures = []
    items = {item.ref.path: item for item in index.items}
    for item in index.items:
        try:
            data = read_artifact(root, item.ref)
            if item.kind == "report":
                if item.ref.media_type != "text/markdown":
                    raise ValueError("unsupported report media type")
                data.decode("utf-8")
                continue
            if item.ref.media_type != "application/json":
                raise ValueError("unsupported evidence media type")
            value = json.loads(data)
            binding = item.binding
            if item.kind in {"trace", "assessment", "receipt"}:
                if (value["case"], value["attempt"], value["session_id"]) != (
                    binding.case,
                    binding.attempt,
                    binding.session_id,
                ):
                    raise ValueError("attempt identity differs")
            if item.kind == "trace" and value["target"] != index.target:
                raise ValueError("target differs")
            if item.kind == "chain" and value["session_id"] != binding.session_id:
                raise ValueError("chain identity differs")
            if item.kind == "receipt" and (value["run_id"], value["scope"], value["try_id"]) != (
                run_id,
                scope,
                binding.try_id,
            ):
                raise ValueError("receipt identity differs")
            references: tuple[ArtifactRef, ...] = ()
            if item.kind == "context" and "evaluation_context" in value:
                from agentgauge.core.context import EvaluationContext

                context = EvaluationContext.model_validate(value["evaluation_context"])
                if (
                    value["scope"],
                    value["run_id"],
                    value["case"],
                    value["attempt"],
                    value["session_id"],
                ) != (
                    scope,
                    run_id,
                    binding.case,
                    binding.attempt,
                    binding.session_id,
                ):
                    raise ValueError("context identity differs")
                references = tuple(
                    observation.evidence_ref
                    for snapshot in (context.before, context.after)
                    if snapshot is not None
                    for group in (snapshot.conditions, snapshot.subject, snapshot.evaluator)
                    for observation in group.values()
                    if observation.evidence_ref is not None
                )
            if item.kind == "receipt":
                receipt = AttemptReceipt.model_validate(value)
                references = receipt.artifact_refs + tuple(
                    ref for ref in (receipt.trace_ref, receipt.assessment_ref) if ref is not None
                )
                if receipt.execution_origin.receipt_ref is not None:
                    references += (receipt.execution_origin.receipt_ref,)
            if item.kind == "assessment":
                assessment = AttemptAssessment.model_validate(value)
                references = tuple(
                    ref for check in assessment.checks for ref in check.evidence_refs
                )
                references += tuple(
                    ref
                    for stage in assessment.stages
                    for ref in stage.input_refs + stage.output_refs + stage.evidence_refs
                )
                if assessment.execution_origin.receipt_ref is not None:
                    references += (assessment.execution_origin.receipt_ref,)
                finding_items = {
                    Finding.model_validate_json(read_artifact(root, entry.ref)).finding_id: entry
                    for entry in index.items
                    if entry.kind == "finding" and entry.binding == binding
                }
                finding_count = sum(
                    entry.kind == "finding" and entry.binding == binding for entry in index.items
                )
                if len(finding_items) != finding_count:
                    raise ValueError("duplicate finding identity")
                if set(finding_items) != set(assessment.finding_ids):
                    raise ValueError("assessment findings differ from the indexed attempt")
                references += tuple(entry.ref for entry in finding_items.values())
            if item.kind == "finding":
                finding = Finding.model_validate(value)
                context_item = items.get(finding.context_ref.path)
                if context_item is None or context_item.kind != "context":
                    raise ValueError("finding context must reference a context observation")
                if (
                    finding.scope,
                    finding.run_id,
                    finding.case,
                    finding.attempt,
                    finding.reproduction.session_id,
                ) != (
                    scope,
                    run_id,
                    binding.case,
                    binding.attempt,
                    binding.session_id,
                ):
                    raise ValueError("finding identity differs")
                references = finding.references()
            for ref in references:
                referred = items.get(ref.path)
                if (
                    referred is None
                    or referred.ref != ref
                    or (referred.binding.case is not None and referred.binding != binding)
                ):
                    raise ValueError("artifact reference differs from the indexed attempt")
        except (OSError, ValueError, TypeError, KeyError):
            failures.append(f"{item.ref.path}:EVIDENCE_INVALID")
    return tuple(failures)
