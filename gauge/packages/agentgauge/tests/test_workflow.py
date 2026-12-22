"""Review decisions preserve machine facts and cannot bypass revision or authority checks."""

import hashlib
from datetime import UTC, datetime

import pytest
from agentgauge.core.collection import json_bytes
from agentgauge.core.evidence import SourceRef
from agentgauge.core.experiment import fingerprint
from agentgauge.core.reviews import Candidate, OptimizationRecord, ReviewEvent
from agentgauge.storage.workflow import WorkflowConflict, WorkflowStore

from .test_object_storage import MemoryStore


class Authority:
    def verify(self, actor, scope, action, revision):
        return "verified" if actor.id == "reviewed-owner" and scope == "project/world" else "denied"


def candidate(*, ready=False, text="one"):
    source = SourceRef(kind="fixture", id=text, revision="v1",
                       evidence_ref={"path": "evidence/source.json", "sha256": "a" * 64})
    data = {
        "schema_version": 1, "id": "candidate", "scope": "project/world",
        "source_refs": [source.model_dump(mode="json")],
        "case_draft_ref": {"path": "draft/case.json", "sha256": fingerprint(text),
                           "media_type": "application/json"},
        "contract_ref": source.model_dump(mode="json"),
        "oracle_ref": source.model_dump(mode="json"),
        "redaction_status": "verified" if ready else "pending",
        "readiness_refs": {key: source.model_dump(mode="json") for key in
                           ("scope", "capability", "legal_paths", "oracle", "owner_review")}
        if ready else {},
    }
    return Candidate.model_validate({**data, "revision": fingerprint(data)})


def event(action="create", *, kind="candidate", revision=None, parent=None, eid=None, **kwargs):
    return ReviewEvent(
        event_id=eid or action, scope="project/world", object_type=kind, object_id="candidate",
        object_revision=revision or candidate().revision, parent_event_sha256=parent,
        actor_ref={"kind": "reviewed_git", "id": "reviewed-owner", "revision": "v1"},
        occurred_at=datetime.now(UTC), action=action, reason="Contract fixture", **kwargs,
    )


def test_approval_requires_verified_authority_and_all_prerequisites(tmp_path):
    store = WorkflowStore(root=tmp_path)
    record = candidate()
    store.write_record(record)
    created = store.append(event())
    with pytest.raises(ValueError, match="AUTHORITY"):
        store.append(event("submit", parent=created["heads"][0]))
    submitted = store.append(event("submit", parent=created["heads"][0]), authority=Authority())
    with pytest.raises(ValueError, match="PREREQUISITES"):
        store.append(event("approve", parent=submitted["heads"][0]), authority=Authority())
    assert store.project(store.events("project/world", "candidate", "candidate"))["status"] \
        == "in_review"


def test_approved_revision_cannot_change_or_publish_without_owner_evidence(tmp_path):
    store = WorkflowStore(root=tmp_path)
    record = candidate(ready=True)
    store.write_record(record)
    parent = None
    for action in ("create", "submit", "approve"):
        result = store.append(event(action, revision=record.revision, parent=parent),
                              authority=Authority())
        parent = result["heads"][0]
    assert result["status"] == "approved"
    with pytest.raises(ValueError):
        event("record_publication", revision=record.revision, parent=parent)
    revised = candidate(ready=True, text="two")
    store.write_record(revised)
    with pytest.raises(ValueError, match="REVISION"):
        store.append(event("record_publication", revision=revised.revision, parent=parent,
                           published_revision="git-v2", published_case_sha256="b" * 64,
                           evidence_refs=({"path": "owner/published.json", "sha256": "c" * 64},)),
                     authority=Authority())
    assert len(store.events("project/world", "candidate", "candidate")) == 3


def test_idempotency_parent_conflicts_and_scope_isolation(tmp_path):
    store = WorkflowStore(root=tmp_path)
    first = event("comment", kind="run")
    projection = store.append(first)
    assert store.append(first) == projection
    with pytest.raises(WorkflowConflict, match="IDEMPOTENCY"):
        store.append(first.model_copy(update={"reason": "Different content"}))
    with pytest.raises(WorkflowConflict, match="PARENT"):
        store.append(event("comment", kind="run", eid="stale"))
    assert store.events("other/world", "run", "candidate") == ()
    assert len(store.events("project/world", "run", "candidate")) == 1


def test_remote_branch_conflict_is_visible_and_requires_explicit_owner_resolution():
    remote = MemoryStore()
    store = WorkflowStore(object_store=remote)
    first = event("create", kind="finding")
    head = store.append(first)["heads"][0]
    left = event("acknowledge", kind="finding", parent=head, eid="left")
    right = event("dispute", kind="finding", parent=head, eid="right")
    # Model two remote writers that both read the same parent before either conditional PUT.
    for child in (left, right):
        key = store._key(child.scope, "finding", "candidate", f"events/{child.event_id}.json")
        remote.put_bytes(key, json_bytes(child.model_dump(mode="json")), if_absent=True)
    result = store.project(store.events(first.scope, "finding", "candidate"))
    assert result["conflict"] and len(result["heads"]) == 2
    with pytest.raises(WorkflowConflict):
        store.append(event("resolve", kind="finding", parent=result["heads"][0]),
                     authority=Authority())
    merged = store.append(event("resolve_conflict", kind="finding", eid="merge",
                                resolves_event_sha256=tuple(result["heads"])),
                          authority=Authority())
    assert merged["status"] == "disputed" and not merged["conflict"]
    resolved = store.append(event("resolve", kind="finding", parent=merged["heads"][0]),
                            authority=Authority())
    with pytest.raises(ValueError):
        event("verify", kind="finding", parent=resolved["heads"][0])
    assert len(store.events(first.scope, "finding", "candidate")) == 5
    assert hashlib.sha256(json_bytes(first.model_dump(mode="json"))).hexdigest() == head


@pytest.mark.parametrize("kind,state", [("candidate", "in_review"), ("finding", "disputed"),
                                        ("optimization", "proposed"), ("run", "feedback")])
def test_conflict_projection_returns_a_state_that_can_continue_review(kind, state):
    first = event("comment" if kind == "run" else "create", kind=kind)
    def digest(value):
        return hashlib.sha256(json_bytes(value.model_dump(mode="json"))).hexdigest()
    left = event("comment", kind=kind, parent=digest(first), eid="left")
    right = event("propose_attribution", kind=kind, parent=digest(first), eid="right")
    merged = event("resolve_conflict", kind=kind, eid="merge",
                   resolves_event_sha256=(digest(left), digest(right)))
    result = WorkflowStore.project((first, left, right, merged))
    assert result["status"] == state and result["conflict"] is False


def test_candidate_revision_cannot_reuse_the_same_frozen_content(tmp_path):
    store = WorkflowStore(root=tmp_path)
    store.write_record(candidate())
    created = store.append(event())
    with pytest.raises(WorkflowConflict, match="REVISION_UNCHANGED"):
        store.append(event("revise", parent=created["heads"][0]))


def test_new_optimization_evidence_reopens_review_without_inheriting_acceptance(tmp_path):
    store = WorkflowStore(root=tmp_path)
    source = SourceRef(kind="fixture", id="run", revision="v1").model_dump(mode="json")
    ref = {"path": "evidence/fixture.json", "sha256": "a" * 64, "media_type": "application/json"}
    payload = {"schema_version": 1, "id": "candidate", "scope": "project/world",
               "finding_refs": [ref], "contract_ref": source, "hypothesis": "Evaluate a change",
               "change_layer": "harness", "change_revision": source, "baseline_run": source,
               "candidate_run": source, "policy_ref": ref, "gate_ref": ref, "review_ref": source,
               "release_ref": None, "post_release_refs": []}
    record = OptimizationRecord.model_validate({**payload, "revision": fingerprint(payload)})
    store.write_record(record)
    created = store.append(event(kind="optimization", revision=record.revision))
    accepted = store.append(event("accept", kind="optimization", revision=record.revision,
                                  parent=created["heads"][0]), authority=Authority())
    payload["change_revision"] = {**source, "revision": "v2"}
    revised = OptimizationRecord.model_validate({**payload, "revision": fingerprint(payload)})
    store.write_record(revised)
    projection = store.append(event("revise", kind="optimization", revision=revised.revision,
                                    parent=accepted["heads"][0]))
    assert projection["status"] == "proposed" and projection["revision"] == revised.revision
    assert len(store.events("project/world", "optimization", "candidate")) == 3


def test_remote_history_uses_bounded_pages_and_never_truncates_a_projection():
    class PagedStore(MemoryStore):
        def list_keys(self, prefix):
            raise AssertionError("unbounded listing is forbidden")

        def list_page(self, prefix, *, after, limit):
            keys = [prefix + f"{i:04d}.json" for i in range(600)]
            keys = [key for key in keys if key > after]
            return keys[:limit], len(keys) > limit

    with pytest.raises(WorkflowConflict, match="HISTORY_LIMIT"):
        WorkflowStore(object_store=PagedStore()).events("project/world", "run", "candidate")


def test_history_capacity_rejects_the_new_write_without_poisoning_existing_history():
    remote = MemoryStore()
    store = WorkflowStore(object_store=remote)
    parent = None
    for number in range(512):
        item = event("comment", kind="run", parent=parent, eid=f"comment-{number:04d}")
        raw = json_bytes(item.model_dump(mode="json"))
        key = store._key(item.scope, "run", item.object_id, f"events/{item.event_id}.json")
        remote.put_bytes(key, raw)
        parent = hashlib.sha256(raw).hexdigest()
    with pytest.raises(WorkflowConflict, match="HISTORY_LIMIT"):
        store.append(event("comment", kind="run", parent=parent, eid="too-many"))
    assert len(store.events("project/world", "run", "candidate")) == 512
