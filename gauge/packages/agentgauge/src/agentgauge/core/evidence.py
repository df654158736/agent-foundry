"""Versioned evidence references; ownership and storage remain with the caller."""

from __future__ import annotations

from datetime import timedelta
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Annotated, Literal, Protocol

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    TypeAdapter,
    field_validator,
    model_validator,
)

from agentgauge.core.experiment import Digest

if TYPE_CHECKING:
    from agentgauge.core.assessment import CaseAssessmentPlan, StageRecord
    from agentgauge.core.trace import Chain, Trace

Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")]
Nonempty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def relative_path(value: str) -> str:
    """Accept canonical relative object paths, never URLs or encoded traversal."""
    if (not value or any(char in value for char in ("\\", ":", "%"))
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ValueError("evidence path must be a relative object path")
    parts = value.split("/")
    if any(part in {"", ".", ".."} or part.strip() != part for part in parts):
        raise ValueError("evidence path contains an unsafe segment")
    if PurePosixPath(value).is_absolute():
        raise ValueError("absolute evidence paths are forbidden")
    return value


def scope_path(value: str) -> str:
    if value:
        relative_path(value)
        validator = TypeAdapter(Identifier)
        for part in value.split("/"):
            validator.validate_python(part)
    return value


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    @field_validator("schema_version", mode="before", check_fields=False)
    @classmethod
    def schema_is_integer(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("schema_version must be an integer")
        return value


class ArtifactRef(ContractModel):
    path: str
    sha256: Digest
    media_type: Nonempty = "application/json"

    _path = field_validator("path")(relative_path)


class SourceRef(ContractModel):
    kind: Nonempty
    id: Nonempty
    revision: Nonempty | None = None
    evidence_ref: ArtifactRef | None = None


class ExecutionOrigin(ContractModel):
    system: Nonempty | None = None
    execution_id: Nonempty | None = None
    source_run_id: Identifier | None = None
    source_session_id: Identifier | None = None
    receipt_ref: ArtifactRef | None = None


class AttemptReceipt(ContractModel):
    schema_version: Literal[1] = 1
    job_id: Identifier | None = None
    run_id: Identifier
    scope: str
    case: Identifier
    attempt: int = Field(ge=1, strict=True)
    try_id: Identifier
    fence: int = Field(ge=0, strict=True)
    session_id: Identifier
    execution_origin: ExecutionOrigin
    state: Literal[
        "RUNNING", "COMMITTED", "BLOCKED", "ERROR", "INTERRUPTED", "CANCELLED", "TIMED_OUT"
    ]
    started_at: AwareDatetime
    ended_at: AwareDatetime | None = None
    trace_ref: ArtifactRef | None = None
    assessment_ref: ArtifactRef | None = None
    artifact_refs: tuple[ArtifactRef, ...] = ()
    reason_code: Nonempty | None = None

    _scope = field_validator("scope")(scope_path)

    @model_validator(mode="after")
    def receipt_facts(self) -> AttemptReceipt:
        dates = (self.started_at, self.ended_at)
        if any(value and value.utcoffset() != timedelta(0) for value in dates):
            raise ValueError("receipt timestamps must use UTC")
        if self.state == "RUNNING":
            if self.ended_at is not None:
                raise ValueError("a running try cannot have an end timestamp")
        elif self.ended_at is None or self.ended_at < self.started_at:
            raise ValueError("a terminal try requires an ordered end timestamp")
        if self.state == "COMMITTED" and (self.trace_ref is None or self.assessment_ref is None):
            raise ValueError("committed tries require trace and assessment evidence")
        return self


class AttemptCommitter(Protocol):
    async def commit(self, receipt: AttemptReceipt) -> None:
        """Confirm only after the owner has durably accepted the current fenced try."""
        ...


class StageAssessor(Protocol):
    def assess(
        self, trace: Trace, chain: Chain | None, plan: CaseAssessmentPlan,
    ) -> list[StageRecord]: ...


class EvidenceBinding(ContractModel):
    case: Identifier | None = None
    attempt: int | None = Field(default=None, ge=1, strict=True)
    session_id: Identifier | None = None
    try_id: Identifier | None = None

    @model_validator(mode="after")
    def complete_attempt_identity(self) -> EvidenceBinding:
        values = (self.case, self.attempt, self.session_id, self.try_id)
        if any(value is not None for value in values) and any(value is None for value in values):
            raise ValueError("attempt evidence requires a complete binding")
        return self


class EvidenceItem(ContractModel):
    ref: ArtifactRef
    kind: Literal["context", "plan", "trace", "chain", "assessment", "receipt", "finding", "report"]
    binding: EvidenceBinding = Field(default_factory=EvidenceBinding)


class EvidenceIndex(ContractModel):
    schema_version: Literal[1] = 1
    scope: str
    run_id: Identifier
    target: Nonempty
    items: tuple[EvidenceItem, ...] = ()

    _scope = field_validator("scope")(scope_path)

    @model_validator(mode="after")
    def unique_paths(self) -> EvidenceIndex:
        paths = [item.ref.path for item in self.items]
        if len(paths) != len(set(paths)):
            raise ValueError("duplicate evidence paths")
        if set(paths) & {"run.json", "evidence-index.json", "seal.json"}:
            raise ValueError("index cannot include run, index or seal")
        for item in self.items:
            if item.kind not in {"context", "plan"} and item.binding.case is None:
                raise ValueError("attempt artifacts require a complete identity")
        return self
