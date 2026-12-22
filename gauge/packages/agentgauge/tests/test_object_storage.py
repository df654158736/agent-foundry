"""MinIO/S3 适配器契约测试：全程内存，不访问网络。"""

from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path

import pytest
from agentgauge.storage.artifacts import publish_gold_snapshot, upload_run
from agentgauge.storage.object_store import S3Config, S3ObjectStore
from agentgauge.storage.raw_logs import BufferedS3RawLogStorage


class MemoryStore:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def put_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
        if_absent: bool = False,
    ) -> None:
        del content_type
        if if_absent and key in self.objects:
            raise FileExistsError(key)
        self.objects[key] = data

    def get_bytes(self, key: str) -> bytes:
        try:
            return self.objects[key]
        except KeyError as error:
            raise FileNotFoundError(key) from error

    def exists(self, key: str) -> bool:
        return key in self.objects

    def list_keys(self, prefix: str) -> list[str]:
        return sorted(key for key in self.objects if key.startswith(prefix))


class FakeResponse:
    def __init__(self, body: bytes = b"") -> None:
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self) -> bytes:
        return self.body


def _gold_yaml() -> bytes:
    return b"""\
case: CASE-1
name: demo
target: deep_analysis
provenance:
  notes: reviewed
script:
  prompt: hello
expect: {}
"""


def test_upload_run_and_immutable_gold_snapshot(tmp_path: Path) -> None:
    store = MemoryStore()
    run = tmp_path / "run-1"
    run.mkdir()
    (run / "run.json").write_text('{"run_id":"run-1"}', encoding="utf-8")
    cases = tmp_path / "cases"
    cases.mkdir()
    (cases / "case.yaml").write_bytes(_gold_yaml())

    assert upload_run(
        store, run, runs_prefix="agentgauge/runs", scope="project-a/world-a"
    ) == 1
    assert publish_gold_snapshot(
        store,
        cases,
        gold_prefix="agentgauge/gold",
        version="abc123",
        scope="project-a/world-a",
    ) == 1
    assert "agentgauge/runs/scopes/project-a/world-a/run-1/run.json" in store.objects
    gold_key = "agentgauge/gold/abc123/scopes/project-a/world-a/case.yaml"
    assert store.objects[gold_key] == _gold_yaml()
    with pytest.raises(FileExistsError):
        publish_gold_snapshot(
            store,
            cases,
            gold_prefix="agentgauge/gold",
            version="abc123",
            scope="project-a/world-a",
        )


def test_read_routes_use_scoped_object_prefixes() -> None:
    pytest.importorskip("fastapi")
    from agentgauge.adapters.runs_routes import build_runs_router
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    store = MemoryStore()
    store.objects["agentgauge/runs/scopes/project-a/world-a/run-a/run.json"] = json.dumps({
        "run_id": "run-a",
        "target": "deep_analysis",
        "started_at": 1,
        "summary": {"pass_total": "1/1"},
        "cases": [],
    }).encode()
    store.objects["agentgauge/gold/abc123/scopes/project-a/world-a/case.yaml"] = _gold_yaml()
    # 相邻 World 的数据不得被当前作用域列出。
    store.objects["agentgauge/runs/scopes/project-a/world-b/run-b/run.json"] = json.dumps({
        "run_id": "run-b", "target": "deep_analysis", "started_at": 2, "cases": [],
    }).encode()

    app = FastAPI()
    app.include_router(build_runs_router(
        Path("unused-runs"),
        Path("unused-cases"),
        scope_headers=("X-Project-Id", "X-World-Id"),
        object_store=store,
        gold_version="abc123",
    ))
    client = TestClient(app)
    headers = {"X-Project-Id": "project-a", "X-World-Id": "world-a"}

    assert [row["run_id"] for row in client.get(
        "/agentgauge/runs", headers=headers
    ).json()["runs"]] == ["run-a"]
    assert client.get(
        "/agentgauge/runs/run-a", headers=headers
    ).json()["run_id"] == "run-a"
    targets = client.get("/agentgauge/cases", headers=headers).json()["targets"]
    assert [case["case"] for case in targets["deep_analysis"]] == ["CASE-1"]


def test_remote_runs_can_use_local_scoped_cases_without_a_gold_snapshot(tmp_path) -> None:
    from agentgauge.adapters.runs_routes import build_runs_router
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    store = MemoryStore()
    store.objects["agentgauge/gold/scopes/p/w/unversioned.yaml"] = b"invalid yaml"
    cases = tmp_path / "cases"
    scoped = cases / "scopes/p/w"
    scoped.mkdir(parents=True)
    (scoped / "case.yaml").write_bytes(_gold_yaml())
    app = FastAPI()
    app.include_router(build_runs_router(
        tmp_path / "runs", cases, object_store=store,
        scope_headers=("X-Project-Id", "X-World-Id"),
    ))
    client = TestClient(app)
    result = client.get("/agentgauge/cases", headers={"X-Project-Id": "p", "X-World-Id": "w"})
    assert result.status_code == 200
    assert result.json()["cases_dir"] == str(scoped)
    assert result.json()["targets"]["deep_analysis"][0]["case"] == "CASE-1"
    assert client.get(
        "/agentgauge/cases", headers={"X-Project-Id": "p", "X-World-Id": "other"},
    ).json()["targets"] == {}


def test_raw_log_storage_uploads_one_gzip_object_per_turn_and_isolates_scope() -> None:
    store = MemoryStore()
    remote = BufferedS3RawLogStorage(store)
    common = {
        "projectId": "project-a",
        "worldId": "world-a",
        "sessionId": "session-a",
        "turnId": "turn-a",
        "ts": time.time(),
    }
    remote.write({**common, "recordId": "1", "type": "turn_start", "seq": 1})
    remote.write({**common, "recordId": "2", "type": "llm_call", "seq": 2})
    remote.write({**common, "recordId": "3", "type": "turn_end", "seq": 3})
    remote.flush()

    keys = store.list_keys("ai-assistant/raw-llm/project-a/world-a/")
    assert len(keys) == 1 and keys[0].endswith("/session-a/turn-a.jsonl.gz")
    assert [row["recordId"] for row in remote.iter_records(
        1, project_id="project-a", world_id="world-a"
    )] == ["1", "2", "3"]
    assert remote.iter_records(1, project_id="project-a", world_id="world-b") == []
    remote.close()


def test_s3_client_signs_path_style_requests_without_sdk(monkeypatch) -> None:
    requests = []
    list_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">
  <IsTruncated>false</IsTruncated>
  <Contents><Key>prefix/a.json</Key></Contents>
</ListBucketResult>"""

    def fake_urlopen(request: urllib.request.Request, timeout: float):
        requests.append((request, timeout))
        return FakeResponse(list_xml if request.method == "GET" else b"")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    store = S3ObjectStore(S3Config(
        endpoint="https://minio.example.test:9000",
        bucket="agent-artifacts",
        access_key="access",
        secret_key="secret",
    ))
    store.put_bytes("prefix/a.json", b"{}", content_type="application/json", if_absent=True)
    assert store.list_keys("prefix/") == ["prefix/a.json"]

    put_request = requests[0][0]
    assert put_request.full_url == (
        "https://minio.example.test:9000/agent-artifacts/prefix/a.json"
    )
    assert put_request.get_header("Authorization").startswith("AWS4-HMAC-SHA256 Credential=access/")
    assert put_request.get_header("If-none-match") == "*"
