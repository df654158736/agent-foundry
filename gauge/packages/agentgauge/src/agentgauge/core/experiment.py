"""Evaluation contract fingerprints, independent of any tracking service."""

from __future__ import annotations

import hashlib
import inspect
import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from agentgauge.core.case import Case
from agentgauge.core.config import current_scope
from agentgauge.core.tiers.assertions import ASSERTIONS, run_l2
from agentgauge.core.tiers.invariants import L1_CHECKS, run_l1

Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Weight = Annotated[float, Field(ge=0, allow_inf_nan=False)]


def fingerprint(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False,
                         separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class ExecutionPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    runs: int = Field(ge=1)
    required_passes: int = Field(ge=1)
    deterministic: StrictBool
    l2_checks: dict[str, Weight]

    @model_validator(mode="after")
    def possible_threshold(self) -> ExecutionPolicy:
        if self.required_passes > self.runs:
            raise ValueError("required_passes cannot exceed runs")
        return self


class ExperimentManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[2] = 2
    scope: str
    dataset_sha256: Digest
    cases: dict[str, Digest] = Field(min_length=1)
    execution: dict[str, ExecutionPolicy]
    concurrency: int = Field(ge=1)
    evaluator_sha256: Digest | None

    @model_validator(mode="after")
    def consistent_cases(self) -> ExperimentManifest:
        if self.cases.keys() != self.execution.keys():
            raise ValueError("case fingerprints and execution policies must cover the same cases")
        if self.dataset_sha256 != fingerprint(self.cases):
            raise ValueError("dataset fingerprint does not match case fingerprints")
        return self


class _CaseIdentity(BaseModel):
    case: str = Field(min_length=1)


class _RunContract(BaseModel):
    run_id: str = Field(min_length=1)
    target: str = Field(min_length=1)
    manifest: ExperimentManifest
    cases: list[_CaseIdentity] = Field(min_length=1)


def execution_policy(
    case: Case, runs_override: int | None, pass_if_override: str | None,
) -> ExecutionPolicy:
    runs = case.run.runs if runs_override is None else runs_override
    if pass_if_override:
        required = int(pass_if_override.removeprefix(">=").strip())
    elif runs_override and runs_override > 1 and case.run.pass_if == ">=1":
        required = runs // 2 + 1
    else:
        required = case.run.required_passes()
    weights = case.expect.L2.get("weights") or {}
    if not isinstance(weights, dict):
        raise ValueError("L2 weights must be a mapping")
    return ExecutionPolicy(
        runs=runs, required_passes=required, deterministic=case.run.deterministic,
        l2_checks={name: weights.get(name, 1.0) for name in case.expect.L2 if name != "weights"},
    )


def _evaluator_fingerprint(cases: list[Case]) -> str | None:
    from agentgauge import __version__

    selected = {"L1.runner": run_l1, "L2.runner": run_l2}
    for case in cases:
        selected.update({f"L1.{name}": L1_CHECKS.get(name)
                         for name, enabled in case.expect.L1.items() if enabled is not False})
        selected.update({f"L2.{name}": ASSERTIONS.get(name)
                         for name in case.expect.L2 if name != "weights"})
    sources = {}
    for name, fn in sorted(selected.items()):
        if fn is None:
            return None
        try:
            module = inspect.getmodule(fn)
            sources[name] = {
                "function": inspect.getsource(fn),
                "module": inspect.getsource(module) if module else "",
            }
        except (OSError, TypeError):
            return None
    return fingerprint({"agentgauge_version": __version__, "sources": sources})


def build_manifest(
    cases: list[Case], *, concurrency: int,
    runs_override: int | None = None, pass_if_override: str | None = None,
) -> ExperimentManifest:
    definitions = {case.case: fingerprint(case.model_dump(mode="json")) for case in cases}
    if len(definitions) != len(cases):
        raise ValueError("duplicate case IDs cannot identify independent experiment items")
    return ExperimentManifest(
        scope=current_scope(), dataset_sha256=fingerprint(definitions), cases=definitions,
        execution={case.case: execution_policy(case, runs_override, pass_if_override)
                   for case in cases},
        concurrency=max(1, concurrency), evaluator_sha256=_evaluator_fingerprint(cases),
    )


def compare_contracts(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """Legacy or incomplete metadata cannot establish an equivalent evaluation contract."""
    reasons = []
    contracts = []
    for label, run in (("baseline", a), ("candidate", b)):
        try:
            contract = _RunContract.model_validate(run)
        except ValueError:
            reasons.append(f"{label}: missing or invalid experiment contract")
            continue
        contracts.append(contract)
        manifest = contract.manifest
        if manifest.evaluator_sha256 is None:
            reasons.append(f"{label}: evaluator source fingerprint is unavailable")
        ids = [case.case for case in contract.cases]
        if len(ids) != len(set(ids)) or set(ids) != set(manifest.cases):
            reasons.append(f"{label}: results do not cover the manifest case IDs exactly once")
    if len(contracts) == 2:
        ca, cb = contracts
        if ca.target != cb.target:
            reasons.append("target differs")
        ma, mb = ca.manifest, cb.manifest
        for field in ("scope", "dataset_sha256", "execution", "concurrency", "evaluator_sha256"):
            if getattr(ma, field) != getattr(mb, field):
                reasons.append(f"{field} differs")
    return {"comparable": not reasons, "reasons": reasons,
            "level": "evaluation_contract"}
