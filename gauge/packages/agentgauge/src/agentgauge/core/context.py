"""Observed execution conditions and conservative verification of control variables."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from pydantic import Field, field_validator

from agentgauge.core.evidence import ArtifactRef, ContractModel, Nonempty

SNAPSHOT_KEYS = {
    "conditions": frozenset({
        "environment", "entrypoint", "scope", "data_snapshot", "oracle", "principal", "permissions",
    }),
    "subject": frozenset({"code", "config", "model", "prompt", "tools", "skills"}),
    "evaluator": frozenset({"dependency_lock", "plugins", "assessment_plan"}),
}


class ObservedRef(ContractModel):
    value: Nonempty | None = None
    evidence_ref: ArtifactRef | None = None


class RuntimeSnapshot(ContractModel):
    conditions: dict[str, ObservedRef] = Field(default_factory=dict)
    subject: dict[str, ObservedRef] = Field(default_factory=dict)
    evaluator: dict[str, ObservedRef] = Field(default_factory=dict)

    @field_validator("conditions", "subject", "evaluator")
    @classmethod
    def known_keys(cls, value: dict[str, ObservedRef], info) -> dict[str, ObservedRef]:
        if value.keys() - SNAPSHOT_KEYS[info.field_name]:
            raise ValueError("unknown runtime snapshot keys")
        return value


class ContextProvider(ContractModel):
    name: Nonempty
    version: Nonempty


class EvaluationContext(ContractModel):
    schema_version: Literal[1] = 1
    mode: Literal["live", "replay", "synthetic"] | None = None
    evidence_level: Literal[
        "mock", "fixture", "contract", "integration", "real_entry", "production_shadow"
    ] | None = None
    before: RuntimeSnapshot | None = None
    after: RuntimeSnapshot | None = None
    provider: ContextProvider | None = None
    verification: Literal["verified", "unknown", "drifted", "invalid"] = "unknown"


@dataclass(frozen=True)
class ContextVerification:
    status: Literal["verified", "unknown", "drifted", "invalid"]
    reasons: tuple[str, ...]


# The owner checks both the observed value and its authoritative source, not just a file hash.
ObservationVerifier = Callable[[str, ObservedRef], bool | None]


def verify_context(
    context: EvaluationContext, verifier: ObservationVerifier | None = None,
) -> ContextVerification:
    """Recompute verification; a persisted or self-reported label is never authority."""
    missing: list[str] = []
    invalid: list[str] = []
    drift: list[str] = []
    if context.mode is None or context.evidence_level is None or context.provider is None:
        missing.append("CONTEXT_PROVENANCE_UNKNOWN")
    if context.evidence_level in {"real_entry", "production_shadow"} and context.mode != "live":
        invalid.append("REAL_EVIDENCE_REQUIRES_LIVE_EXECUTION")
    for phase in ("before", "after"):
        snapshot = getattr(context, phase)
        if snapshot is None:
            missing.append(f"{phase}:SNAPSHOT_UNOBSERVED")
            continue
        for group, keys in SNAPSHOT_KEYS.items():
            values = getattr(snapshot, group)
            for key in sorted(keys):
                observation = values.get(key)
                label = f"{phase}.{group}.{key}"
                if (observation is None or observation.value is None
                        or observation.evidence_ref is None):
                    missing.append(f"{label}:OBSERVATION_UNVERIFIED")
                    continue
                if verifier is None:
                    missing.append(f"{label}:SOURCE_VERIFIER_UNAVAILABLE")
                    continue
                try:
                    verified = verifier(label, observation)
                except Exception:  # noqa: BLE001 - no source payload or credentials in reasons
                    verified = None
                if verified is None:
                    missing.append(f"{label}:SOURCE_VERIFIER_UNAVAILABLE")
                elif verified is not True:
                    invalid.append(f"{label}:SOURCE_VERIFICATION_FAILED")
    if context.before is not None and context.after is not None:
        for group, keys in SNAPSHOT_KEYS.items():
            before, after = getattr(context.before, group), getattr(context.after, group)
            for key in sorted(keys):
                a, b = before.get(key), after.get(key)
                if a is not None and b is not None and a.value != b.value:
                    drift.append(f"{group}.{key}:CHANGED_DURING_RUN")
    status = "invalid" if invalid else "drifted" if drift else "unknown" if missing else "verified"
    return ContextVerification(status, tuple(invalid + drift + missing))


def compare_contexts(
    baseline: EvaluationContext, candidate: EvaluationContext, *,
    intended_changes: frozenset[str] = frozenset(),
    verifier: ObservationVerifier | None = None,
) -> ContextVerification:
    """Compare values after verifying each run; evidence object IDs may differ."""
    if intended_changes - SNAPSHOT_KEYS["subject"]:
        raise ValueError("intended changes must name subject keys")
    for context in (baseline, candidate):
        result = verify_context(context, verifier)
        if result.status != "verified":
            return result
    reasons = []
    for key in ("mode", "evidence_level", "provider"):
        if getattr(baseline, key) != getattr(candidate, key):
            reasons.append(f"{key}:COMPARISON_PROVENANCE_CHANGED")
    for group, keys in SNAPSHOT_KEYS.items():
        for key in sorted(keys):
            if group == "subject" and key in intended_changes:
                continue
            a = getattr(baseline.before, group)[key]
            b = getattr(candidate.before, group)[key]
            if a.value != b.value:
                reasons.append(f"{group}.{key}:COMPARISON_CONDITION_CHANGED")
    return ContextVerification("drifted" if reasons else "verified", tuple(reasons))
