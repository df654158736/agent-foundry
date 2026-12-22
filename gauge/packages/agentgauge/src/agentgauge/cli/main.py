"""ag CLI（SPEC §11）。"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import typer
from rich.console import Console

from agentgauge.core.assessment import AssessmentPlan
from agentgauge.core.case import load_suite, validate_against_vocab
from agentgauge.core.config import current_scope, load_config, runner_settings, scoped_path
from agentgauge.core.gate import evaluate_gate
from agentgauge.core.history import (
    by_tag_summary,
    case_series,
    get_baseline,
    gold_suspect_cases,
    iter_runs,
    set_baseline,
    unstable_cases,
)
from agentgauge.core.policy import GatePolicy, evaluate_policy_gate
from agentgauge.core.report import compare_runs, latest_run_id, load_run, print_run
from agentgauge.core.reviews import Candidate, OptimizationRecord, ReviewEvent
from agentgauge.core.runner import EnvironmentNotReady, run_suite
from agentgauge.core.tiers import ASSERTIONS
from agentgauge.registry import get_target, list_targets
from agentgauge.storage.artifacts import publish_gold_snapshot, upload_run
from agentgauge.storage.object_store import ObjectStore, object_store_from_env
from agentgauge.storage.sealing import seal_run
from agentgauge.storage.workflow import WorkflowStore

app = typer.Typer(help="AgentGauge：面向场景的智能体系统回归与归因评测")
console = Console()


def _workflow_action(input_path: Path, kind: str | None, authority_target: str | None) -> None:
    try:
        value = json.loads(input_path.read_bytes())
        event = ReviewEvent.model_validate(value["event"])
        if kind is not None and event.object_type != kind:
            raise ValueError("workflow object type differs")
        remote = _remote_store()
        store = WorkflowStore(object_store=remote) if remote is not None else WorkflowStore(
            root=Path(load_config().get("workflow_dir", "workflow")))
        authority = None
        if authority_target:
            factory = getattr(get_target(authority_target), "review_authority", None)
            authority = factory() if factory is not None else None
        if kind is not None:
            model = Candidate if kind == "candidate" else OptimizationRecord
            record = model.model_validate(value["record"])
            if (record.id, record.scope, record.revision) != (
                event.object_id, event.scope, event.object_revision
            ):
                raise ValueError("workflow record differs from event")
            store.write_record(record)
        console.print_json(json.dumps(store.append(event, authority=authority)))
    except (OSError, ValueError, TypeError, KeyError):
        console.print("[red]Workflow input, authority or parent revision is invalid[/red]")
        raise typer.Exit(2) from None


@app.command()
def candidate(input: Path = typer.Option(..., "--input"),
              authority_target: str | None = typer.Option(None, "--authority-target")) -> None:
    """Append a candidate revision/review; never modify or publish the owner's gold files."""
    _workflow_action(input, "candidate", authority_target)


@app.command()
def review(input: Path = typer.Option(..., "--input"),
           authority_target: str | None = typer.Option(None, "--authority-target")) -> None:
    """Append feedback or a review event; approval requires a trusted owner authority."""
    _workflow_action(input, None, authority_target)


@app.command()
def optimization(input: Path = typer.Option(..., "--input"),
                 authority_target: str | None = typer.Option(None, "--authority-target")) -> None:
    """Record a hypothesis and experiment outcome without changing agent configuration."""
    _workflow_action(input, "optimization", authority_target)


@app.command()
def seal(run_id: str) -> None:
    """Seal an existing complete local evidence graph without executing an agent."""
    try:
        _, runs_dir = runner_settings(load_config())
        seal_run(runs_dir / run_id, scope=current_scope(), run_id=run_id)
    except (OSError, ValueError, TypeError, KeyError):
        console.print("[red]Cannot seal incomplete or conflicting evidence[/red]")
        raise typer.Exit(2) from None


def _cases_dir(cfg: dict) -> Path:
    return scoped_path(Path(cfg.get("cases_dir", "cases")))


def _remote_store() -> ObjectStore | None:
    return object_store_from_env()


def _runs_prefix() -> str:
    return os.getenv("AGENTGAUGE_S3_RUNS_PREFIX", "agentgauge/runs").strip("/")


def _gold_prefix() -> str:
    return os.getenv("AGENTGAUGE_S3_GOLD_PREFIX", "agentgauge/gold").strip("/")


@app.command()
def run(
    target: str = typer.Option(..., "--target", "-t"),
    case: list[str] = typer.Option(None, "--case", "-c"),
    runs: int = typer.Option(None, "--runs", min=1),
    pass_if: str = typer.Option(
        None, "--pass-if", help="通过门槛，如 \">=2\"；只给 --runs 时默认多数决"
    ),
    baseline: str = typer.Option(None, "--baseline"),
    concurrency: int = typer.Option(None, "--concurrency", "-k", min=1),
    project: str = typer.Option(
        None, "--project", "-p", help="只跑 context.project 等于该值的用例（金标按项目隔离）"
    ),
    assessment_plan: Path | None = typer.Option(None, "--assessment-plan"),
    execution_mode: str | None = typer.Option(None, "--execution-mode"),
    evidence_level: str | None = typer.Option(None, "--evidence-level"),
) -> None:
    """跑一轮评测；产出 runs/<id>/run.json + 终端表；--baseline 附 diff。"""
    cfg = load_config()
    conc, runs_dir = runner_settings(cfg)
    tgt = get_target(target)
    cases = load_suite(_cases_dir(cfg), target=target)
    if case:
        cases = [c for c in cases if c.case in set(case)]
    if project:
        cases = [c for c in cases if str(c.context.get("project") or "") == project]
    if not cases:
        console.print("[red]没有匹配的用例[/red]")
        raise typer.Exit(2)
    target_cfg = (cfg.get("targets") or {}).get(target, {})
    try:
        plan = (AssessmentPlan.model_validate_json(assessment_plan.read_bytes())
                if assessment_plan else None)
        result = asyncio.run(run_suite(
            tgt, cases, runs_dir=runs_dir,
            concurrency=concurrency or conc,
            target_config=target_cfg, runs_override=runs, pass_if_override=pass_if,
            assessment_plan=plan, execution_mode=execution_mode, evidence_level=evidence_level,
        ))
    except EnvironmentNotReady as e:
        console.print(f"[yellow]环境未就绪，整轮跳过（不判负）：{e}[/yellow]")
        raise typer.Exit(3) from None
    except (OSError, ValueError):
        console.print("[red]Invalid evaluation contract or run configuration[/red]")
        raise typer.Exit(2) from None
    run_data = load_run(runs_dir, result.run_id)
    store = _remote_store()
    if store is not None:
        uploaded = upload_run(
            store,
            runs_dir / result.run_id,
            runs_prefix=_runs_prefix(),
            scope=current_scope(),
        )
        console.print(f"[green]已同步 {uploaded} 个运行产物到对象存储[/green]")
    print_run(run_data, console)
    tags = by_tag_summary(run_data)
    if tags:
        console.print("按标签: " + "  ".join(f"{k}={v}" for k, v in tags.items()))
    base_id = baseline or get_baseline(runs_dir)
    if base_id and base_id != result.run_id:
        diff = compare_runs(load_run(runs_dir, base_id), run_data)
        console.print_json(json.dumps(diff, ensure_ascii=False))
    if not all(c.passed for c in result.cases):
        raise typer.Exit(1)


@app.command()
def validate(target: str = typer.Option(None, "--target", "-t")) -> None:
    """加载期校验：词汇、断言名、provenance。写错一个字在这里红，不在运行时恒判过。"""
    cfg = load_config()
    problems_total = 0
    for c in load_suite(_cases_dir(cfg), target=target or ""):
        vocab = get_target(c.target).vocab()
        problems = validate_against_vocab(c, vocab, set(ASSERTIONS))
        for p in problems:
            console.print(f"[red]{c.case}[/red]: {p}")
        problems_total += len(problems)
    if problems_total:
        raise typer.Exit(1)
    console.print("[green]用例校验通过[/green]")
    # 金标是待验证假设：连红且人工归因为 gold 的题列出来提醒复盘（提示不判负）
    _, runs_dir = runner_settings(cfg)
    suspects = gold_suspect_cases(case_series(iter_runs(runs_dir, target or "")))
    if suspects:
        console.print(f"[yellow]金标待复盘（连红且 verdict=gold）：{'、'.join(suspects)}[/yellow]")


@app.command()
def compare(
    run_a: str, run_b: str,
    by_tag: bool = typer.Option(False, "--by-tag"),
) -> None:
    """两轮 diff：新红 / 新绿 / 分数变化；--by-tag 附按标签聚合。"""
    cfg = load_config()
    _, runs_dir = runner_settings(cfg)
    a, b = load_run(runs_dir, run_a), load_run(runs_dir, run_b)
    diff: dict = compare_runs(a, b)
    if by_tag:
        diff["by_tag"] = {"baseline": by_tag_summary(a), "candidate": by_tag_summary(b)}
    console.print_json(json.dumps(diff, ensure_ascii=False))


@app.command()
def gate(
    run_a: str,
    run_b: str,
    score_tolerance: float = typer.Option(0, "--score-tolerance", min=0),
    output: Path | None = typer.Option(None, "--output", "-o"),
    policy: Path | None = typer.Option(None, "--policy"),
) -> None:
    """Compare complete, equivalent evaluations; exit 0=pass, 1=regression, 2=inconclusive."""
    _, runs_dir = runner_settings(load_config())
    try:
        if policy is None:
            result = evaluate_gate(load_run(runs_dir, run_a), load_run(runs_dir, run_b),
                                   score_tolerance=score_tolerance)
        else:
            target = get_target(load_run(runs_dir, run_b)["target"])
            result = evaluate_policy_gate(
                runs_dir / run_a, runs_dir / run_b,
                GatePolicy.model_validate_json(policy.read_bytes()),
                observation_verifier=getattr(target, "verify_observation", None),
                origin_verifier=getattr(target, "verify_execution_origin", None),
                publication_verifier=getattr(target, "verify_publication", None),
            )
    except (OSError, ValueError, TypeError, KeyError):
        console.print("[red]Cannot evaluate gate: missing or invalid run data[/red]")
        raise typer.Exit(2) from None
    encoded = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(encoded + "\n", encoding="utf-8")
    console.print_json(encoded)
    raise typer.Exit({"passed": 0, "failed": 1, "inconclusive": 2}[result["status"]])


@app.command()
def baseline(run_id: str = typer.Argument(None)) -> None:
    """查看/设置基线 Run（ag run 无 --baseline 时自动对它 diff）。"""
    cfg = load_config()
    _, runs_dir = runner_settings(cfg)
    if run_id:
        set_baseline(runs_dir, run_id)
        store = _remote_store()
        if store is not None:
            scope = current_scope()
            if not scope:
                raise ValueError("同步评测基线必须设置 AG_SCOPE=project/world")
            key = f"{_runs_prefix()}/scopes/{scope}/BASELINE"
            store.put_bytes(key, run_id.encode(), content_type="text/plain; charset=utf-8")
        console.print(f"[green]基线 = {run_id}[/green]")
    else:
        console.print(get_baseline(runs_dir) or "（未设置）")


@app.command("sync-runs")
def sync_runs() -> None:
    """把当前 ``AG_SCOPE`` 的既有运行产物同步到配置的 S3/MinIO。"""
    cfg = load_config()
    _, runs_dir = runner_settings(cfg)
    store = _remote_store()
    if store is None:
        console.print("[red]AGENTGAUGE_STORAGE_BACKEND 未设为 s3[/red]")
        raise typer.Exit(2)
    count = 0
    run_count = 0
    for run_dir in (sorted(runs_dir.iterdir()) if runs_dir.exists() else ()):
        if not run_dir.is_dir() or not (run_dir / "run.json").exists():
            continue
        count += upload_run(
            store,
            run_dir,
            runs_prefix=_runs_prefix(),
            scope=current_scope(),
        )
        run_count += 1
    console.print(f"[green]已同步 {run_count} 轮、{count} 个对象[/green]")


@app.command("publish-gold")
def publish_gold(
    version: str = typer.Option("", "--version", help="不可变 Git commit/tag"),
) -> None:
    """把当前作用域金标按 Git 版本发布为不可覆盖的 MinIO/S3 快照。"""
    cfg = load_config()
    store = _remote_store()
    if store is None:
        console.print("[red]AGENTGAUGE_STORAGE_BACKEND 未设为 s3[/red]")
        raise typer.Exit(2)
    resolved_version = version or os.getenv("AGENTGAUGE_GOLD_VERSION", "").strip()
    count = publish_gold_snapshot(
        store,
        _cases_dir(cfg),
        gold_prefix=_gold_prefix(),
        version=resolved_version,
        scope=current_scope(),
    )
    console.print(f"[green]已发布金标 {resolved_version}：{count} 个对象[/green]")


@app.command()
def history(
    target: str = typer.Option("", "--target", "-t"),
    case: str = typer.Option("", "--case", "-c"),
    window: int = typer.Option(5, "--window"),
) -> None:
    """逐题通过轨迹与待稳定清单（数据源 = runs/*/run.json）。"""
    cfg = load_config()
    _, runs_dir = runner_settings(cfg)
    series = case_series(iter_runs(runs_dir, target))
    if case:
        for p in series.get(case, []):
            mark = "✓" if p["passed"] else "✗"
            v = f" verdict={p['verdict']}" if p["verdict"] else ""
            console.print(f"{p['run_id']}  {mark}  {p['score']}{v}")
        return
    for cid, points in sorted(series.items()):
        recent = "".join("✓" if p["passed"] else "✗" for p in points[-window:])
        console.print(f"{cid:<12} {recent}")
    unstable = unstable_cases(series, window)
    if unstable:
        console.print(f"[yellow]待稳定（近 {window} 次时红时绿）：{'、'.join(unstable)}[/yellow]")


@app.command()
def chain(case: str, run_id: str = typer.Option(None, "--run")) -> None:
    """拉该题最近一次（或指定 Run）的服务端全链（Target 需实现 fetch_chain）。"""
    cfg = load_config()
    _, runs_dir = runner_settings(cfg)
    rid = run_id or latest_run_id(runs_dir)
    if not rid:
        console.print("[red]没有历史 Run[/red]")
        raise typer.Exit(2)
    run_data = load_run(runs_dir, rid)
    cr = next((c for c in run_data["cases"] if c["case"] == case), None)
    if cr is None:
        console.print(f"[red]{rid} 里没有用例 {case}[/red]")
        raise typer.Exit(2)
    session_id = cr["attempts"][-1]["session_id"]
    tgt = get_target(run_data["target"])
    fn = getattr(tgt, "fetch_chain", None)
    if fn is None:
        console.print(
            f"[yellow]Target {tgt.name} 未实现 fetch_chain；session_id={session_id}[/yellow]"
        )
        raise typer.Exit(3)
    result = fn(session_id)
    if hasattr(result, "__await__"):
        result = asyncio.run(_await(result))
    console.print_json(result.model_dump_json() if result else "null")


async def _await(x):
    return await x


@app.command()
def report(run_id: str) -> None:
    """重新打印一轮报告。"""
    cfg = load_config()
    _, runs_dir = runner_settings(cfg)
    print_run(load_run(runs_dir, run_id), console)


@app.command()
def verdict(
    case: str,
    run_id: str = typer.Option(..., "--run"),
    set_: str = typer.Option(..., "--set", help="env|gold|capability|flaky"),
    note: str = typer.Option("", "--note"),
    reason_class: str = typer.Option("", "--reason-class", help="wording|extra_hop|decision"),
) -> None:
    """人工回填失败归因（写回 run.json；历史统计与 ag validate 读它）。"""
    cfg = load_config()
    _, runs_dir = runner_settings(cfg)
    path = runs_dir / run_id / "run.json"
    run_data = json.loads(path.read_text(encoding="utf-8"))
    cr = next((c for c in run_data["cases"] if c["case"] == case), None)
    if cr is None:
        console.print(f"[red]{run_id} 里没有用例 {case}[/red]")
        raise typer.Exit(2)
    cr["verdict"] = {"kind": set_, "reason_class": reason_class,
                     "note": note, "decided_by": "human"}
    path.write_text(json.dumps(run_data, ensure_ascii=False, indent=1), encoding="utf-8")
    console.print(f"[green]{case} verdict={set_}[/green]")


@app.command("new-case")
def new_case(
    target: str = typer.Option(..., "--target", "-t"),
    from_session: str = typer.Option(..., "--from-session"),
    out: str = typer.Option("", "--out"),
) -> None:
    """从一场真机会话反推 Case 骨架（prompt / 终态预填；金标留 TODO 由人补）。"""
    import yaml

    tgt = get_target(target)
    fn = getattr(tgt, "fetch_chain", None)
    chain = None
    if fn is not None:
        result = fn(from_session)
        chain = asyncio.run(_await(result)) if hasattr(result, "__await__") else result
    prompt = ""
    if chain and chain.llm_calls:
        first = chain.llm_calls[0]
        for m in (first.get("input") or {}).get("messages") or []:
            if str(m.get("type") or m.get("role")) in ("human", "user"):
                prompt = str(m.get("content") or "")[:200]
                break
    skeleton = {
        "case": f"NEW-{from_session[-8:]}",
        "name": "TODO 一句话场景名",
        "target": target,
        "provenance": {"source_session": from_session,
                       "notes": "TODO 为什么这样断（金标是待验证假设）"},
        "script": {"prompt": prompt or "TODO 开场语", "answers": {}},
        "expect": {"L1": {}, "L2": {}, "L3": {}},
        "budget": {"max_wall_seconds": 300, "max_silence_seconds": 60},
    }
    text = yaml.safe_dump(skeleton, allow_unicode=True, sort_keys=False)
    if out:
        Path(out).write_text(text, encoding="utf-8")
        console.print(f"[green]已写 {out}[/green]")
    else:
        console.print(text)


@app.command()
def targets() -> None:
    """列出已注册 Target。"""
    for name in list_targets():
        console.print(name)


if __name__ == "__main__":
    app()
