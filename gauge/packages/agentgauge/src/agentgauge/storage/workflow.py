"""Immutable workflow revisions and parent-linked events; conflicts remain visible."""

from __future__ import annotations

import fcntl
import hashlib
from contextlib import contextmanager
from pathlib import Path

from agentgauge.core.collection import json_bytes
from agentgauge.core.evidence import ArtifactRef, relative_path, scope_path
from agentgauge.core.reviews import (
    Candidate,
    OptimizationRecord,
    ReviewAuthority,
    ReviewEvent,
    require_authority,
    transition,
)
from agentgauge.storage.object_store import ObjectStore
from agentgauge.storage.sealing import put_immutable


class WorkflowConflict(ValueError):
    pass


class WorkflowStore:
    def __init__(self, *, root: Path | None = None, object_store: ObjectStore | None = None,
                 prefix: str = "agentgauge/workflow"):
        if (root is None) == (object_store is None):
            raise ValueError("select exactly one workflow storage")
        self.root = root.resolve() if root is not None else None
        self.store, self.prefix = object_store, relative_path(prefix)

    def _key(self, scope, kind, object_id, suffix):
        scope_path(scope)
        if kind not in {"candidate", "finding", "optimization", "run"}:
            raise ValueError("unsupported workflow object")
        relative_path(object_id)
        if "/" in object_id:
            raise ValueError("invalid object identifier")
        return f"{self.prefix}/scopes/{scope or '_unscoped'}/{kind}/{object_id}/{suffix}"

    def _read(self, key):
        if self.store is not None:
            return self.store.get_bytes(key)
        path = self.root / key
        if not path.resolve().is_relative_to(self.root):
            raise ValueError("workflow path escapes root")
        return path.read_bytes()

    def _put(self, key, data):
        if self.store is not None:
            put_immutable(self.store, key, data, media_type="application/json")
            return
        path = self.root / key
        if not path.resolve().is_relative_to(self.root):
            raise ValueError("workflow path escapes root")
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("xb") as stream:
                stream.write(data)
        except FileExistsError:
            if path.read_bytes() != data:
                raise WorkflowConflict("WORKFLOW_IMMUTABLE_CONFLICT") from None

    @contextmanager
    def _lock(self):
        if self.root is None:
            yield
            return
        self.root.mkdir(parents=True, exist_ok=True)
        with (self.root / ".workflow.lock").open("a") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    def write_record(self, record: Candidate | OptimizationRecord) -> ArtifactRef:
        model = Candidate if isinstance(record, Candidate) else OptimizationRecord
        record = model.model_validate(record.model_dump(mode="json"))
        kind = "candidate" if model is Candidate else "optimization"
        data = json_bytes(record.model_dump(mode="json"))
        key = self._key(record.scope, kind, record.id, f"revisions/{record.revision}.json")
        self._put(key, data)
        return ArtifactRef(path=key, sha256=hashlib.sha256(data).hexdigest())

    def events(self, scope: str, kind: str, object_id: str) -> tuple[ReviewEvent, ...]:
        prefix = self._key(scope, kind, object_id, "events/")
        if self.store is not None:
            page = getattr(self.store, "list_page", None)
            if page is None:
                paths = self.store.list_keys(prefix)
            else:
                paths, after, more = [], "", True
                while more and len(paths) <= 512:
                    keys, more = page(prefix, after=after, limit=min(100, 513 - len(paths)))
                    paths.extend(keys)
                    if more and (not keys or keys[-1] <= after):
                        raise WorkflowConflict("WORKFLOW_INVALID_STORAGE_PAGE")
                    if keys:
                        after = keys[-1]
        else:
            directory = self.root / prefix
            if not directory.resolve().is_relative_to(self.root):
                raise ValueError("workflow path escapes root")
            paths = [p.relative_to(self.root).as_posix() for p in directory.glob("*.json")]
        if len(paths) > 512:
            raise WorkflowConflict("WORKFLOW_HISTORY_LIMIT")
        values, size = [], 0
        for path in sorted(paths):
            raw = self._read(path)
            size += len(raw)
            if size > 2 * 1024 * 1024:
                raise WorkflowConflict("WORKFLOW_HISTORY_LIMIT")
            event = ReviewEvent.model_validate_json(raw)
            if (event.scope, event.object_type, event.object_id) != (scope, kind, object_id):
                raise WorkflowConflict("WORKFLOW_SCOPE_MISMATCH")
            if path != prefix + event.event_id + ".json":
                raise WorkflowConflict("WORKFLOW_EVENT_ID_MISMATCH")
            values.append(event)
        return tuple(values)

    @staticmethod
    def project(events: tuple[ReviewEvent, ...]) -> dict:
        by_hash = {hashlib.sha256(json_bytes(e.model_dump(mode="json"))).hexdigest(): e
                   for e in events}
        if not events:
            return {"status": None, "revision": None, "heads": [], "conflict": False}
        identities = {(e.scope, e.object_type, e.object_id) for e in events}
        if len(identities) != 1 or len({e.event_id for e in events}) != len(events):
            raise WorkflowConflict("WORKFLOW_IDENTITY_CONFLICT")
        referenced = {p for e in events for p in
                      ((e.parent_event_sha256,) + e.resolves_event_sha256) if p is not None}
        heads = sorted(set(by_hash) - referenced)
        invalid = referenced - by_hash.keys()
        if invalid or len(heads) != 1:
            return {"status": "conflict", "revision": None, "heads": heads, "conflict": True}
        states = {}
        pending = dict(by_hash)
        while pending:
            progressed = False
            for digest, event in tuple(pending.items()):
                parents = set(event.resolves_event_sha256) | (
                    {event.parent_event_sha256} if event.parent_event_sha256 else set())
                if parents - states.keys():
                    continue
                if event.action == "resolve_conflict":
                    resolved = {"candidate": "in_review", "finding": "disputed",
                                "optimization": "proposed", "run": "feedback"}
                    states[digest] = resolved[event.object_type]
                else:
                    parent = by_hash.get(event.parent_event_sha256)
                    if event.action == "revise" and parent is not None \
                            and event.object_revision == parent.object_revision:
                        raise WorkflowConflict("WORKFLOW_REVISION_UNCHANGED")
                    if parent is not None and event.object_revision != parent.object_revision \
                            and event.action != "revise":
                        raise WorkflowConflict("WORKFLOW_REVISION_MISMATCH")
                    states[digest] = transition(states.get(event.parent_event_sha256), event)
                del pending[digest]
                progressed = True
            if not progressed:
                return {"status": "conflict", "revision": None, "heads": heads, "conflict": True}
        head = heads[0]
        return {"status": states[head], "revision": by_hash[head].object_revision,
                "heads": heads, "conflict": False}

    def append(self, event: ReviewEvent, *, authority: ReviewAuthority | None = None) -> dict:
        event = ReviewEvent.model_validate(event.model_dump(mode="json"))
        with self._lock():
            events = self.events(event.scope, event.object_type, event.object_id)
            same = next((e for e in events if e.event_id == event.event_id), None)
            if same is not None:
                if same != event:
                    raise WorkflowConflict("WORKFLOW_IDEMPOTENCY_CONFLICT")
                return self.project(events)
            history_size = sum(
                len(json_bytes(e.model_dump(mode="json"))) for e in (*events, event)
            )
            if len(events) >= 512 or history_size > 2 * 1024 * 1024:
                raise WorkflowConflict("WORKFLOW_HISTORY_LIMIT")
            projection = self.project(events)
            if event.action == "resolve_conflict":
                if (not projection["conflict"] or event.parent_event_sha256 is not None
                        or set(event.resolves_event_sha256) != set(projection["heads"])):
                    raise WorkflowConflict("WORKFLOW_CONFLICT_HEADS_MISMATCH")
            elif projection["conflict"] or projection["heads"] != (
                [event.parent_event_sha256] if event.parent_event_sha256 else []
            ):
                raise WorkflowConflict("WORKFLOW_PARENT_CONFLICT")
            require_authority(event, authority)
            if event.object_type in {"candidate", "optimization"}:
                model = Candidate if event.object_type == "candidate" else OptimizationRecord
                record = model.model_validate_json(self._read(self._key(
                    event.scope, event.object_type, event.object_id,
                    f"revisions/{event.object_revision}.json")))
                if (record.scope, record.id, record.revision) != (
                    event.scope, event.object_id, event.object_revision
                ):
                    raise WorkflowConflict("WORKFLOW_RECORD_MISMATCH")
                if event.action in {"approve", "accept"} and not record.ready():
                    raise ValueError("WORKFLOW_PREREQUISITES_UNVERIFIED")
            result = self.project(events + (event,))
            if result["conflict"]:
                raise WorkflowConflict("WORKFLOW_INVALID_EVENT")
            self._put(self._key(event.scope, event.object_type, event.object_id,
                                f"events/{event.event_id}.json"),
                      json_bytes(event.model_dump(mode="json")))
            # Remote writers may have appended another child concurrently.
            return self.project(self.events(event.scope, event.object_type, event.object_id))
