"""历史与趋势（SPEC §9）：逐题通过率曲线、待稳定清单、"连红且归因为金标"清单。

数据源就是 runs/<id>/run.json（Sink 落什么读什么），不建独立存储。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

BASELINE_MARKER = "BASELINE"


def iter_runs(runs_dir: Path, target: str = "") -> list[dict[str, Any]]:
    """按时间序（run_id 前缀即时间戳）读全部 run.json。"""
    if not runs_dir.exists():
        return []
    out = []
    for p in runs_dir.iterdir():
        f = p / "run.json"
        if not f.exists():
            continue
        try:
            run = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if target and run.get("target") != target:
            continue
        out.append(run)
    # 目录名的时间戳只有秒级，同秒两轮会按 uuid 乱序（真机单测撞到过）——按 started_at 排
    out.sort(key=lambda r: (float(r.get("started_at") or 0), str(r.get("run_id") or "")))
    return out


def case_series(runs: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """case → [{run_id, passed, score, verdict}]（按时间序）。"""
    series: dict[str, list[dict[str, Any]]] = {}
    for run in runs:
        for c in run.get("cases") or []:
            series.setdefault(c["case"], []).append({
                "run_id": run["run_id"],
                "passed": bool(c.get("passed")),
                "score": c.get("mean_score"),
                "verdict": (c.get("verdict") or {}).get("kind") or "",
            })
    return series


def unstable_cases(series: dict[str, list[dict[str, Any]]], window: int = 5) -> list[str]:
    """最近 window 次里时红时绿的题（通过率在开区间 (0,1)）——待稳定清单。"""
    out = []
    for case, points in series.items():
        recent = points[-window:]
        if len(recent) >= 2:
            rate = sum(p["passed"] for p in recent) / len(recent)
            if 0 < rate < 1:
                out.append(case)
    return sorted(out)


def gold_suspect_cases(series: dict[str, list[dict[str, Any]]], streak: int = 2) -> list[str]:
    """连红 ≥streak 次且最近一次归因为 gold 的题——金标待复盘清单（ag validate 提示）。"""
    out = []
    for case, points in series.items():
        tail = points[-streak:]
        if len(tail) >= streak and all(not p["passed"] for p in tail) and (
            tail[-1]["verdict"] == "gold"
        ):
            out.append(case)
    return sorted(out)


def by_tag_summary(run: dict[str, Any]) -> dict[str, str]:
    """按 tag 聚合 pass/total（tags 由 runner 落进 run.json）。"""
    agg: dict[str, list[int]] = {}
    for c in run.get("cases") or []:
        for tag in c.get("tags") or []:
            agg.setdefault(tag, [0, 0])
            agg[tag][1] += 1
            agg[tag][0] += bool(c.get("passed"))
    return {tag: f"{p}/{t}" for tag, (p, t) in sorted(agg.items())}


def get_baseline(runs_dir: Path) -> str | None:
    marker = runs_dir / BASELINE_MARKER
    return marker.read_text(encoding="utf-8").strip() if marker.exists() else None


def set_baseline(runs_dir: Path, run_id: str) -> None:
    if not (runs_dir / run_id / "run.json").exists():
        raise FileNotFoundError(f"runs/{run_id}/run.json 不存在")
    (runs_dir / BASELINE_MARKER).write_text(run_id, encoding="utf-8")
