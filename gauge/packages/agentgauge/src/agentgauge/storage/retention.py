"""Conservative retention planning only; this module cannot delete remote objects."""

from datetime import timedelta
from typing import Literal

from pydantic import AwareDatetime, Field, field_validator

from agentgauge.core.evidence import ContractModel, Identifier, relative_path, scope_path


class RetentionPolicy(ContractModel):
    schema_version: Literal[1] = 1
    id: Identifier
    terminal_job_days: int = Field(ge=30, strict=True)
    evidence_days: int = Field(ge=90, strict=True)


class RetainedObject(ContractModel):
    key: str
    scope: str
    kind: Literal["job", "run", "evidence", "workflow"]
    retained_from: AwareDatetime
    active: bool = Field(default=False, strict=True)
    pinned: bool = Field(default=False, strict=True)
    references: tuple[str, ...] = ()

    _key = field_validator("key")(relative_path)
    _scope = field_validator("scope")(scope_path)


def retention_plan(objects: tuple[RetainedObject, ...], policy: RetentionPolicy, *,
                   scope: str, now: AwareDatetime) -> dict:
    scope_path(scope)
    if any(obj.scope != scope for obj in objects):
        raise ValueError("RETENTION_SCOPE_MISMATCH")
    by_key = {obj.key: obj for obj in objects}
    if len(by_key) != len(objects):
        raise ValueError("RETENTION_DUPLICATE_OBJECT")
    expires = {obj.key: obj.retained_from + timedelta(
        days=policy.terminal_job_days if obj.kind == "job" else policy.evidence_days)
        for obj in objects}
    retained = {obj.key for obj in objects if obj.active or obj.pinned or expires[obj.key] > now}
    # A live dependent pins its entire proof chain, including authoritative job commits.
    pending = list(retained)
    missing = set()
    while pending:
        for ref in by_key[pending.pop()].references:
            if ref not in by_key:
                missing.add(ref)
            elif ref not in retained:
                retained.add(ref)
                pending.append(ref)
    return {"dry_run": True, "physical_delete_enabled": False,
            "items": [{"key": obj.key, "status": "retained" if obj.key in retained else "expired",
                       "earliest_expiry": expires[obj.key].isoformat()}
                      for obj in objects],
            "unresolved_references": sorted(missing)}
