from datetime import UTC, datetime, timedelta

import pytest
from agentgauge.storage.retention import RetainedObject, RetentionPolicy, retention_plan


def test_retained_runs_pin_authoritative_job_commits_and_evidence():
    now = datetime.now(UTC)
    policy = RetentionPolicy(id="pilot", terminal_job_days=30, evidence_days=90)
    objects = tuple(RetainedObject(key=key, scope="project/world", kind=kind,
                                   retained_from=now - timedelta(days=days), references=refs)
                    for key, kind, days, refs in [
                        ("run/seal.json", "run", 60, ("job/commit.json", "evidence/trace.json")),
                        ("job/commit.json", "job", 60, ()),
                        ("evidence/trace.json", "evidence", 120, ()),
                        ("job/expired.json", "job", 31, ()),
                    ])
    result = retention_plan(objects, policy, scope="project/world", now=now)
    assert result["dry_run"] and not result["physical_delete_enabled"]
    assert [item["status"] for item in result["items"]] == ["retained"] * 3 + ["expired"]
    with pytest.raises(ValueError, match="SCOPE"):
        retention_plan(objects, policy, scope="other/world", now=now)
    with pytest.raises(ValueError):
        RetentionPolicy(id="short", terminal_job_days=29, evidence_days=90)
