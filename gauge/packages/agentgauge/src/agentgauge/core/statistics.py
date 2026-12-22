"""Assessment counts retain the planned denominator and verified execution provenance."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from agentgauge.core.assessment import AttemptAssessment
from agentgauge.core.evidence import ExecutionOrigin

OriginVerifier = Callable[[ExecutionOrigin], bool]


def assessment_statistics(
    planned: Mapping[str, int], assessments: Sequence[AttemptAssessment], *,
    mode: str | None = None, origin_verifier: OriginVerifier | None = None,
) -> dict[str, Any]:
    if any(type(n) is not int or n < 1 for n in planned.values()):
        raise ValueError("invalid planned execution count")
    records: dict[str, dict[int, AttemptAssessment]] = {case: {} for case in planned}
    for raw in assessments:
        record = AttemptAssessment.model_validate(raw.model_dump(mode="json"))
        if (record.case not in planned or record.attempt > planned[record.case]
                or record.attempt in records[record.case]):
            raise ValueError("assessment does not identify a unique planned slot")
        records[record.case][record.attempt] = record
    origins: dict[tuple[str, str], str] = {}
    cases = {}
    for case, count in planned.items():
        values = tuple(records[case].values())
        counts = {
            "planned": count,
            **{status: sum(a.execution_status == status for a in values)
               for status in ("complete", "blocked", "error", "partial")},
        }
        counts["partial"] += count - len(values)
        for axis, attribute in (("business", "business_acceptance"),
                                ("harness", "harness_correctness")):
            for status in ("passed", "failed", "blocked", "unassessed"):
                counts[f"{axis}_{status}"] = sum(getattr(a, attribute) == status for a in values)
            counts[f"{axis}_unassessed"] += count - len(values)
        independent, unknown = 0, count - len(values)
        for record in values:
            origin = record.execution_origin
            verified = False
            if (mode == "live" and origin.system and origin.execution_id
                    and origin.receipt_ref is not None and origin_verifier is not None):
                try:
                    verified = origin_verifier(origin.model_copy(deep=True)) is True
                except Exception:  # noqa: BLE001 - provenance failures cannot inflate the count
                    pass
            if not verified:
                unknown += 1
                continue
            key = (origin.system, origin.execution_id)
            if key not in origins:
                origins[key] = case
                independent += 1
        valid = counts["business_passed"] + counts["business_failed"]
        counts.update(
            independent_executions=independent,
            independence_status="unknown" if unknown else "verified",
            planned_pass_rate=counts["business_passed"] / count,
            valid_pass_rate=counts["business_passed"] / valid if valid else None,
            stability="unmeasured",
        )
        if independent == count and count >= 2 and valid == count:
            counts["stability"] = (
                "stable_pass" if counts["business_passed"] == count
                else "stable_fail" if counts["business_failed"] == count else "flaky"
            )
        cases[case] = counts
    additive = ("planned", "complete", "blocked", "error", "partial",
                "business_passed", "business_failed", "business_blocked", "business_unassessed",
                "harness_passed", "harness_failed", "harness_blocked", "harness_unassessed",
                "independent_executions")
    total = {key: sum(value[key] for value in cases.values()) for key in additive}
    valid = total["business_passed"] + total["business_failed"]
    total["planned_pass_rate"] = total["business_passed"] / total["planned"] \
        if total["planned"] else None
    total["valid_pass_rate"] = total["business_passed"] / valid if valid else None
    return {"cases": cases, "total": total,
            "limitations": ["Distinct executions do not establish statistical independence."]}
