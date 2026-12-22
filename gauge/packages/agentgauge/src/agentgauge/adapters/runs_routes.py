"""评测结果只读路由（可选依赖 fastapi）：给前端「评测」页读 runs 目录。

通用：不认识任何接入方；挂在哪个服务、runs 指向哪由接入方决定（与 recorder 的
/raw-llm 同一档位——只读观测，不参与任何执行）。
"""

import json
import re
from pathlib import Path

from agentgauge.core.case import load_suite, load_suite_documents
from agentgauge.core.history import (
    by_tag_summary,
    case_series,
    get_baseline,
    iter_runs,
    unstable_cases,
)
from agentgauge.storage.object_store import ObjectStore

_SCOPE_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def build_runs_router(
    runs_dir: Path,
    cases_dir: Path | None = None,
    *,
    scope_headers: tuple[str, ...] = (),
    object_store: ObjectStore | None = None,
    runs_prefix: str = "agentgauge/runs",
    gold_prefix: str = "agentgauge/gold",
    gold_version: str = "",
):
    from fastapi import APIRouter, HTTPException, Request

    router = APIRouter(prefix="/agentgauge", tags=["agentgauge"])

    def request_scope(request: Request) -> tuple[list[str], Path, Path | None]:
        if not scope_headers:
            return [], runs_dir, cases_dir
        segments: list[str] = []
        for header in scope_headers:
            value = request.headers.get(header, "").strip()
            if not value:
                raise HTTPException(status_code=400, detail=f"missing required header: {header}")
            if not _SCOPE_SEGMENT.fullmatch(value):
                raise HTTPException(status_code=400, detail=f"invalid scope header: {header}")
            segments.append(value)
        scoped_runs = runs_dir.joinpath("scopes", *segments)
        scoped_cases = cases_dir.joinpath("scopes", *segments) if cases_dir is not None else None
        return segments, scoped_runs, scoped_cases

    def remote_runs(segments: list[str], target: str = "") -> list[dict]:
        prefix = "/".join((runs_prefix.strip("/"), "scopes", *segments)) + "/"
        runs: list[dict] = []
        for key in object_store.list_keys(prefix):  # type: ignore[union-attr]
            if not key.endswith("/run.json"):
                continue
            # Fenced publications require the owner's authoritative PG reference.
            if len(key.removeprefix(prefix).split("/")) != 2:
                continue
            try:
                run = json.loads(object_store.get_bytes(key))  # type: ignore[union-attr]
            except (FileNotFoundError, UnicodeDecodeError, json.JSONDecodeError):
                continue
            if target and run.get("target") != target:
                continue
            runs.append(run)
        runs.sort(key=lambda row: (
            float(row.get("started_at") or 0), str(row.get("run_id") or "")
        ))
        return runs

    def remote_baseline(segments: list[str]) -> str | None:
        key = "/".join((runs_prefix.strip("/"), "scopes", *segments, "BASELINE"))
        try:
            return object_store.get_bytes(key).decode().strip() or None  # type: ignore[union-attr]
        except FileNotFoundError:
            return None

    @router.get("/cases")
    def list_cases(request: Request, target: str = "") -> dict:
        """测试集库（按 Target 分组）。编辑走 YAML + ag validate + Git，页面只读。"""
        segments, _, scoped_cases_dir = request_scope(request)
        if object_store is not None and gold_version:
            prefix = "/".join((
                gold_prefix.strip("/"), gold_version, "scopes", *segments,
            )) + "/"
            documents = []
            for key in object_store.list_keys(prefix):
                if key.endswith((".yaml", ".yml")):
                    documents.append((key, object_store.get_bytes(key).decode("utf-8")))
            cases = load_suite_documents(documents, target=target)
            location = f"s3://{prefix}"
        else:
            if scoped_cases_dir is None or not scoped_cases_dir.exists():
                return {"targets": {}, "cases_dir": ""}
            cases = load_suite(scoped_cases_dir, target=target)
            location = str(scoped_cases_dir)

        grouped: dict[str, list[dict]] = {}
        for case in cases:
            grouped.setdefault(case.target, []).append({
                "case": case.case,
                "name": case.name,
                "tags": list(case.tags),
                "runs": case.run.runs,
                "pass_if": case.run.pass_if,
                "max_wall_seconds": case.budget.max_wall_seconds,
                "l1": sorted(k for k, v in case.expect.L1.items() if v is not False),
                "l2": sorted(k for k in case.expect.L2 if k != "weights"),
                "source_session": case.provenance.source_session,
                "notes": case.provenance.notes,
                "prompt": (case.script.turns[-1].prompt if case.script.turns
                           else case.script.prompt),
            })
        return {"targets": grouped, "cases_dir": location}

    @router.get("/runs")
    def list_runs(request: Request, target: str = "", limit: int = 50) -> dict:
        segments, scoped_runs_dir, _ = request_scope(request)
        if object_store is None:
            runs = iter_runs(scoped_runs_dir, target)
            baseline = get_baseline(scoped_runs_dir)
        else:
            runs = remote_runs(segments, target)
            baseline = remote_baseline(segments)
        items = [
            {
                "run_id": r["run_id"],
                "target": r.get("target", ""),
                "target_version": r.get("target_version", ""),
                "started_at": r.get("started_at", 0),
                "summary": r.get("summary", {}),
                "by_tag": by_tag_summary(r),
                "is_baseline": r["run_id"] == baseline,
            }
            for r in reversed(runs[-limit:])
        ]
        return {"runs": items, "baseline": baseline}

    @router.get("/runs/{run_id}")
    def get_run(run_id: str, request: Request) -> dict:
        if not _SCOPE_SEGMENT.fullmatch(run_id):
            raise HTTPException(status_code=400, detail="invalid run_id")
        segments, scoped_runs_dir, _ = request_scope(request)
        if object_store is None:
            f = scoped_runs_dir / run_id / "run.json"
            if not f.exists():
                return {"error": "not_found", "run_id": run_id}
            return json.loads(f.read_text(encoding="utf-8"))
        key = "/".join((runs_prefix.strip("/"), "scopes", *segments, run_id, "run.json"))
        try:
            return json.loads(object_store.get_bytes(key))
        except FileNotFoundError:
            return {"error": "not_found", "run_id": run_id}

    @router.get("/history")
    def history(request: Request, target: str = "", window: int = 8) -> dict:
        segments, scoped_runs_dir, _ = request_scope(request)
        runs = (
            iter_runs(scoped_runs_dir, target)
            if object_store is None
            else remote_runs(segments, target)
        )
        series = case_series(runs)
        return {
            "cases": {
                case: points[-window:] for case, points in sorted(series.items())
            },
            "unstable": unstable_cases(series, window=min(window, 5)),
        }

    return router
