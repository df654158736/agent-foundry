"""Publish immutable evidence first and its seal last; a seal is not a signature."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, Field, field_validator, model_validator

from agentgauge.core.collection import json_bytes, read_artifact
from agentgauge.core.evidence import (
    ArtifactRef,
    ContractModel,
    EvidenceIndex,
    Identifier,
    scope_path,
)
from agentgauge.core.experiment import Digest
from agentgauge.storage.artifacts import validate_run_evidence
from agentgauge.storage.object_store import ObjectStore


class RunSeal(ContractModel):
    schema_version: Literal[1] = 1
    scope: str
    run_id: Identifier
    run_sha256: Digest
    evidence_index_sha256: Digest
    sealed_at: AwareDatetime
    job_id: Identifier | None = None
    fence: int | None = Field(default=None, ge=1, strict=True)
    source_refs: tuple[ArtifactRef, ...] = ()

    _scope = field_validator("scope")(scope_path)

    @model_validator(mode="after")
    def source_identity(self) -> RunSeal:
        if (self.job_id is None) != (self.fence is None):
            raise ValueError("online seals require both job and fence")
        if self.job_id is not None and not self.source_refs:
            raise ValueError("online seals require committed source references")
        if self.sealed_at.utcoffset() != datetime.now(UTC).utcoffset():
            raise ValueError("seal timestamp must use UTC")
        return self


PublicationVerifier = Callable[[RunSeal], bool]


def put_immutable(store: ObjectStore, key: str, data: bytes, *, media_type: str) -> None:
    try:
        store.put_bytes(key, data, content_type=media_type, if_absent=True)
    except FileExistsError:
        if store.get_bytes(key) != data:
            raise ValueError("SEALED_CONTENT_CONFLICT") from None
    if store.get_bytes(key) != data:
        raise ValueError("SEALED_CONTENT_READBACK_MISMATCH")


def verify_sealed_run(
    root: Path, *, scope: str, run_id: str,
    publication_verifier: PublicationVerifier | None = None,
) -> tuple[str, ...]:
    try:
        seal = RunSeal.model_validate_json((root / "seal.json").read_bytes())
        if (seal.scope, seal.run_id) != (scope, run_id):
            return ("SEAL_IDENTITY_MISMATCH",)
        read_artifact(root, ArtifactRef(path="run.json", sha256=seal.run_sha256))
        read_artifact(root, ArtifactRef(path="evidence-index.json",
                                        sha256=seal.evidence_index_sha256))
        failures = validate_run_evidence(root, scope=scope, run_id=run_id)
        if failures:
            return failures
        if seal.job_id is not None:
            if publication_verifier is None or publication_verifier(seal) is not True:
                return ("ONLINE_PUBLICATION_UNVERIFIED",)
        return ()
    except (OSError, ValueError, TypeError, KeyError):
        return ("SEALED_RUN_INVALID",)


def seal_run(
    root: Path, *, scope: str, run_id: str, job_id: str | None = None,
    fence: int | None = None, source_refs: tuple[ArtifactRef, ...] = (),
) -> RunSeal:
    failures = validate_run_evidence(root, scope=scope, run_id=run_id)
    if failures:
        raise ValueError("RUN_EVIDENCE_INVALID")
    run_data = (root / "run.json").read_bytes()
    index_data = (root / "evidence-index.json").read_bytes()
    existing = root / "seal.json"
    seal = RunSeal(
        scope=scope, run_id=run_id, run_sha256=hashlib.sha256(run_data).hexdigest(),
        evidence_index_sha256=hashlib.sha256(index_data).hexdigest(),
        sealed_at=datetime.now(UTC), job_id=job_id, fence=fence, source_refs=source_refs,
    )
    if existing.exists():
        old = RunSeal.model_validate_json(existing.read_bytes())
        if old.model_dump(exclude={"sealed_at"}) != seal.model_dump(exclude={"sealed_at"}):
            raise ValueError("SEALED_CONTENT_CONFLICT")
        return old
    try:
        with existing.open("xb") as stream:
            stream.write(json_bytes(seal.model_dump(mode="json")))
    except FileExistsError:
        return seal_run(root, scope=scope, run_id=run_id, job_id=job_id,
                        fence=fence, source_refs=source_refs)
    return seal


def publish_sealed_run(
    store: ObjectStore, root: Path, *, runs_prefix: str, scope: str, run_id: str,
    ensure_current: Callable[[], None] | None = None,
) -> ArtifactRef:
    """The owner must still commit the returned reference with its authoritative fence."""
    if not scope:
        raise ValueError("publishing requires an explicit scope")
    scope_path(scope)
    scope_path(runs_prefix)
    seal = RunSeal.model_validate_json((root / "seal.json").read_bytes())
    failures = verify_sealed_run(root, scope=scope, run_id=run_id,
                                 publication_verifier=lambda _: True)
    if failures:
        raise ValueError("SEALED_RUN_INVALID")
    prefix = f"{runs_prefix}/scopes/{scope}/{run_id}"
    if seal.job_id is not None:
        prefix += f"/publications/fence-{seal.fence}"
    index_data = read_artifact(root, ArtifactRef(path="evidence-index.json",
                                                sha256=seal.evidence_index_sha256))
    index = EvidenceIndex.model_validate_json(index_data)
    files = [(item.ref.path, read_artifact(root, item.ref), item.ref.media_type)
             for item in index.items]
    files.extend([
        ("evidence-index.json", index_data, "application/json"),
        ("run.json", read_artifact(root, ArtifactRef(path="run.json", sha256=seal.run_sha256)),
         "application/json"),
        ("seal.json", json_bytes(seal.model_dump(mode="json")), "application/json"),
    ])
    for path, data, media_type in files:
        if ensure_current is not None:
            ensure_current()
        put_immutable(store, f"{prefix}/{path}", data, media_type=media_type)
    if ensure_current is not None:
        ensure_current()
    # Bind the exact published bytes, including the original timestamp on retries.
    data = json_bytes(seal.model_dump(mode="json"))
    published = store.get_bytes(f"{prefix}/seal.json")
    if json.loads(published) != json.loads(data):
        raise ValueError("SEALED_CONTENT_READBACK_MISMATCH")
    return ArtifactRef(path=f"{prefix}/seal.json", sha256=hashlib.sha256(published).hexdigest())
