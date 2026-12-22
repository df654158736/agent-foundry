"""Append-only review facts; the owner supplies authority and verifies business evidence."""

from __future__ import annotations

from typing import Literal, Protocol

from pydantic import AwareDatetime, Field, field_validator, model_validator

from agentgauge.core.evidence import ArtifactRef, ContractModel, Identifier, Nonempty, SourceRef
from agentgauge.core.evidence import scope_path as validate_scope
from agentgauge.core.experiment import Digest, fingerprint

ObjectType = Literal["candidate", "finding", "optimization", "run"]
Action = Literal[
    "create", "submit", "approve", "request_revision", "reject", "revise", "record_publication",
    "acknowledge", "resolve", "verify", "dispute", "reopen", "accept", "mark_inconclusive",
    "comment", "propose_attribution", "confirm_attribution", "resolve_conflict",
]


class Candidate(ContractModel):
    schema_version: Literal[1] = 1
    id: Identifier
    scope: str
    source_refs: tuple[SourceRef, ...] = Field(min_length=1)
    case_draft_ref: ArtifactRef
    contract_ref: SourceRef
    oracle_ref: SourceRef
    redaction_status: Literal["pending", "verified", "rejected"]
    readiness_refs: dict[Literal["scope", "capability", "legal_paths", "oracle", "owner_review"],
                         SourceRef] = Field(default_factory=dict)
    revision: Digest

    _scope = field_validator("scope")(validate_scope)

    @model_validator(mode="after")
    def frozen_content(self) -> Candidate:
        if self.revision != fingerprint(self.model_dump(mode="json", exclude={"revision"})):
            raise ValueError("candidate revision differs from its content")
        return self

    def ready(self) -> bool:
        return (self.redaction_status == "verified"
                and set(self.readiness_refs) == {"scope", "capability", "legal_paths",
                                                 "oracle", "owner_review"}
                and all(ref.revision and ref.evidence_ref for ref in self.readiness_refs.values())
                and self.contract_ref.revision is not None
                and self.oracle_ref.revision is not None)


class OptimizationRecord(ContractModel):
    schema_version: Literal[1] = 1
    id: Identifier
    scope: str
    finding_refs: tuple[ArtifactRef, ...] = Field(min_length=1)
    contract_ref: SourceRef
    hypothesis: Nonempty
    change_layer: Nonempty
    change_revision: SourceRef | None = None
    baseline_run: SourceRef | None = None
    candidate_run: SourceRef | None = None
    policy_ref: ArtifactRef | None = None
    gate_ref: ArtifactRef | None = None
    review_ref: SourceRef | None = None
    release_ref: SourceRef | None = None
    post_release_refs: tuple[ArtifactRef, ...] = ()
    revision: Digest

    _scope = field_validator("scope")(validate_scope)

    @model_validator(mode="after")
    def frozen_content(self) -> OptimizationRecord:
        if self.revision != fingerprint(self.model_dump(mode="json", exclude={"revision"})):
            raise ValueError("optimization revision differs from its content")
        return self

    def ready(self) -> bool:
        return all((self.change_revision, self.baseline_run, self.candidate_run,
                    self.policy_ref, self.gate_ref, self.review_ref))


class ReviewEvent(ContractModel):
    schema_version: Literal[1] = 1
    event_id: Identifier
    scope: str
    object_type: ObjectType
    object_id: Identifier
    object_revision: Digest
    parent_event_sha256: Digest | None
    actor_ref: SourceRef
    occurred_at: AwareDatetime
    action: Action
    reason: Nonempty
    evidence_refs: tuple[ArtifactRef, ...] = ()
    resolves_event_sha256: tuple[Digest, ...] = ()
    published_revision: Nonempty | None = None
    published_case_sha256: Digest | None = None

    _scope = field_validator("scope")(validate_scope)

    @model_validator(mode="after")
    def action_facts(self) -> ReviewEvent:
        if len(set(self.resolves_event_sha256)) != len(self.resolves_event_sha256):
            raise ValueError("duplicate conflict heads")
        if self.action == "resolve_conflict":
            if len(self.resolves_event_sha256) < 2:
                raise ValueError("conflict resolution needs all branch heads")
        elif self.resolves_event_sha256:
            raise ValueError("only conflict resolution can name branch heads")
        if self.action == "record_publication" and not (
            self.published_revision and self.published_case_sha256 and self.evidence_refs
        ):
            raise ValueError("publication needs an actual owner revision and case evidence")
        if self.action in {"verify", "reopen"} and not self.evidence_refs:
            raise ValueError("verification or reopening requires new evidence")
        return self


class ReviewAuthority(Protocol):
    def verify(self, actor_ref: SourceRef, scope: str, action: str,
               object_revision: str) -> Literal["verified", "unknown", "denied"]: ...


TRANSITIONS = {
    "candidate": {None: {"create": "draft"}, "draft": {"submit": "in_review", "revise": "draft"},
                  "in_review": {"approve": "approved", "request_revision": "needs_revision",
                                "reject": "rejected"},
                  "needs_revision": {"revise": "draft"},
                  "approved": {"record_publication": "published"}},
    "finding": {None: {"create": "open"}, "open": {"acknowledge": "acknowledged",
                "resolve": "resolved", "dispute": "disputed"},
                "acknowledged": {"resolve": "resolved", "dispute": "disputed"},
                "resolved": {"verify": "verified", "dispute": "disputed"},
                "disputed": {"resolve": "resolved", "dispute": "disputed"},
                "verified": {"reopen": "open"}},
    "optimization": {None: {"create": "proposed"},
                     "proposed": {"accept": "accepted", "reject": "rejected",
                                  "mark_inconclusive": "inconclusive", "revise": "proposed"},
                     "accepted": {"revise": "proposed"},
                     "rejected": {"revise": "proposed"},
                     "inconclusive": {"revise": "proposed"}},
    "run": {None: {"comment": "feedback", "propose_attribution": "feedback",
                   "confirm_attribution": "feedback"},
            "feedback": {"comment": "feedback", "propose_attribution": "feedback",
                         "confirm_attribution": "feedback"}},
}


def transition(state: str | None, event: ReviewEvent) -> str:
    if state is not None and event.action in {"comment", "propose_attribution"}:
        return state
    try:
        return TRANSITIONS[event.object_type][state][event.action]
    except KeyError:
        raise ValueError("WORKFLOW_TRANSITION_FORBIDDEN") from None


def require_authority(event: ReviewEvent, authority: ReviewAuthority | None) -> None:
    if event.action in {"create", "comment", "propose_attribution", "revise"}:
        return
    try:
        if authority is not None and authority.verify(
            event.actor_ref, event.scope, event.action, event.object_revision,
        ) == "verified":
            return
    except Exception:  # noqa: BLE001 - authority failures must fail closed
        pass
    raise ValueError("REVIEW_AUTHORITY_UNVERIFIED")
