"""项目/World 作用域：金标和运行记录不得跨作用域泄漏。"""

from __future__ import annotations

import json

import pytest
from agentgauge.core.config import runner_settings, scoped_path


def test_config_scope_applies_to_cases_and_runs(tmp_path, monkeypatch):
    monkeypatch.setenv("AG_SCOPE", "project-a/world-a")
    assert scoped_path(tmp_path / "cases") == tmp_path / "cases/scopes/project-a/world-a"
    _, runs_dir = runner_settings({"runner": {"runs_dir": str(tmp_path / "runs")}})
    assert runs_dir == tmp_path / "runs/scopes/project-a/world-a"


def test_config_scope_rejects_path_traversal(tmp_path, monkeypatch):
    monkeypatch.setenv("AG_SCOPE", "project-a/../world-a")
    with pytest.raises(ValueError, match="AG_SCOPE"):
        scoped_path(tmp_path / "cases")


def test_read_routes_require_and_isolate_scope(tmp_path):
    pytest.importorskip("fastapi")
    from agentgauge.adapters.runs_routes import build_runs_router
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    runs_root = tmp_path / "runs"
    cases_root = tmp_path / "cases"
    run_dir = runs_root / "scopes/project-a/world-a/run-a"
    run_dir.mkdir(parents=True)
    (run_dir / "run.json").write_text(json.dumps({
        "run_id": "run-a",
        "target": "deep_analysis",
        "started_at": 1,
        "summary": {"pass_total": "1/1"},
        "cases": [],
    }), encoding="utf-8")
    # 旧的全局记录即使存在，也不能在任一项目作用域中被读到。
    legacy_dir = runs_root / "legacy-run"
    legacy_dir.mkdir(parents=True)
    (legacy_dir / "run.json").write_text(json.dumps({
        "run_id": "legacy-run", "target": "deep_analysis", "started_at": 2,
        "summary": {"pass_total": "1/1"}, "cases": [],
    }), encoding="utf-8")

    app = FastAPI()
    app.include_router(build_runs_router(
        runs_root,
        cases_root,
        scope_headers=("X-Project-Id", "X-World-Id"),
    ))
    client = TestClient(app)

    assert client.get("/agentgauge/runs").status_code == 400
    a = client.get("/agentgauge/runs", headers={
        "X-Project-Id": "project-a", "X-World-Id": "world-a",
    })
    assert [row["run_id"] for row in a.json()["runs"]] == ["run-a"]
    b = client.get("/agentgauge/runs", headers={
        "X-Project-Id": "project-b", "X-World-Id": "world-b",
    })
    assert b.json()["runs"] == []
    assert client.get("/agentgauge/runs/legacy-run", headers={
        "X-Project-Id": "project-a", "X-World-Id": "world-a",
    }).json()["error"] == "not_found"
    assert client.get("/agentgauge/runs/%2E%2E%2Fworld-b", headers={
        "X-Project-Id": "project-a", "X-World-Id": "world-a",
    }).status_code in {400, 404}
