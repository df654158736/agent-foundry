"""报告与对比（SPEC §6.5/§9）：终端表、run.json 读取、baseline diff。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.table import Table

from agentgauge.core.experiment import compare_contracts

_STABILITY_LABELS = {
    "stable_pass": "[green]稳绿[/green]",
    "flaky": "[yellow]抖动[/yellow]",
    "stable_fail": "[red]稳红[/red]",
}


def load_run(runs_dir: Path, run_id: str) -> dict[str, Any]:
    return json.loads((runs_dir / run_id / "run.json").read_text(encoding="utf-8"))


def latest_run_id(runs_dir: Path) -> str | None:
    if not runs_dir.exists():
        return None
    runs = sorted(p.name for p in runs_dir.iterdir() if (p / "run.json").exists())
    return runs[-1] if runs else None


def print_run(run: dict[str, Any], console: Console | None = None) -> None:
    console = console or Console()
    t = Table(title=f"{run['target']} · {run['run_id']} · {run['summary']['pass_total']}")
    for col in ("case", "结果", "均分", "说明", "k/n", "稳定性"):
        t.add_column(col)
    for c in run["cases"]:
        mark = "[green]PASS[/green]" if c["passed"] else "[red]FAIL[/red]"
        notes = []
        for a in c["attempts"]:
            if a.get("error"):
                notes.append(a["error"][:60])
            notes.extend(d[:60] for d in a.get("l1_defects", []))
            notes.extend(f"{r['name']}: {r['detail']}"[:60]
                         for r in a.get("l2_results", []) if not r["passed"])
            notes.extend(a.get("budget_alarms", []))
        v = c.get("verdict")
        if v:
            notes.append(f"verdict={v['kind']}")
        stability = _STABILITY_LABELS.get(str(c.get("stability") or ""), "")
        t.add_row(c["case"], mark, str(c["mean_score"]), "; ".join(dict.fromkeys(notes))[:120],
                  str(c.get("pass_rate") or ""), stability)
    console.print(t)
    if assessment := run.get("summary", {}).get("assessment"):
        counts = assessment["total"]
        console.print(
            f"Business: passed={counts['business_passed']} failed={counts['business_failed']} "
            f"blocked={counts['business_blocked']} unassessed={counts['business_unassessed']} "
            f"planned={counts['planned']}; verified executions={counts['independent_executions']}"
        )


def compare_runs(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """b 相对 a 的 diff：新红 / 新绿 / 分数变化。"""
    by_a = {c["case"]: c for c in a["cases"]}
    by_b = {c["case"]: c for c in b["cases"]}
    new_red, new_green, score_delta = [], [], {}
    for case_id in sorted(set(by_a) | set(by_b)):
        ca, cb = by_a.get(case_id), by_b.get(case_id)
        if ca and cb:
            if ca["passed"] and not cb["passed"]:
                new_red.append(case_id)
            if not ca["passed"] and cb["passed"]:
                new_green.append(case_id)
            d = round(cb["mean_score"] - ca["mean_score"], 1)
            if d:
                score_delta[case_id] = d
    return {"baseline": a["run_id"], "candidate": b["run_id"],
            "new_red": new_red, "new_green": new_green, "score_delta": score_delta,
            "comparison": compare_contracts(a, b)}
