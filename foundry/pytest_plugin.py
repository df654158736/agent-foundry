"""Opt-in pytest entry point for a project with a frozen node inventory."""
import json
import socket
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from .pytest_discovery import Discovery
from .quality_run import acquire_suite, check, digest, execution_lock, profile, profile_enabled, save, snapshot
from .test_inventory import affected, test_scope


def pytest_addoption(parser):
    group = parser.getgroup("foundry")
    group.addoption("--foundry-suite")
    group.addoption("--foundry-baseline", type=Path)
    group.addoption("--foundry-sha256")
    group.addoption("--foundry-store", type=Path)
    group.addoption("--foundry-input", type=Path, action="append", default=[])
    group.addoption("--foundry-env-key", action="append", default=[])


def pytest_configure(config):
    opts = config.option
    configured = profile_enabled(config.rootpath.resolve())
    if configured:
        if any((opts.foundry_suite, opts.foundry_baseline, opts.foundry_sha256, opts.foundry_store,
                opts.foundry_input, opts.foundry_env_key)):
            raise pytest.UsageError("Do not override the configured Foundry profile")
        try:
            settings = profile(config.rootpath.resolve())
        except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
            raise pytest.UsageError(str(exc)) from exc
        opts.foundry_suite = settings.suite
        opts.foundry_baseline = settings.baseline
        opts.foundry_sha256 = settings.baseline_sha256
        opts.foundry_store = settings.store
        opts.foundry_input = settings.input
        opts.foundry_env_key = settings.env_key
    if not all((opts.foundry_suite, opts.foundry_baseline, opts.foundry_sha256)):
        raise pytest.UsageError("Foundry requires --foundry-suite, --foundry-baseline and --foundry-sha256")
    if config.getoption("collectonly") or getattr(opts, "numprocesses", None):
        raise pytest.UsageError("Foundry requires an executing, single-process session")
    root = config.rootpath.resolve()
    suite = (root / opts.foundry_suite).resolve()
    requested = any("::" not in arg and (Path(arg).resolve() == suite or
                    suite.is_relative_to(Path(arg).resolve()) and Path(arg).resolve().is_relative_to(root))
                    for arg in config.args)
    if not requested and not configured:
        raise pytest.UsageError("Foundry requires collection of the complete declared suite")
    store = (opts.foundry_store or root / ".runs").resolve()
    if store.is_relative_to(root) and not store.is_relative_to(root / ".runs"):
        raise pytest.UsageError("Store receipts outside the project or under .runs")
    if digest(opts.foundry_baseline) != opts.foundry_sha256:
        raise pytest.UsageError("Foundry baseline digest mismatch")
    args = SimpleNamespace(
        action="status", suite=test_scope(root, opts.foundry_suite), python=Path(sys.executable),
        receipt=store / uuid4().hex, baseline=opts.foundry_baseline.resolve(),
        baseline_sha256=opts.foundry_sha256, input=[p.resolve() for p in opts.foundry_input],
        env_key=sorted(set(opts.foundry_env_key)))
    try:
        lock = acquire_suite(root, args.suite)
    except (OSError, ValueError) as exc:
        raise pytest.UsageError(str(exc)) from exc
    config.add_cleanup(lock.close)
    receipt = Receipt(root, args, config)
    if not requested:
        save(args.receipt / "result.json", dict(state="blocked", stage="scope_omitted", exit=4,
                                                plan=receipt.plan_digest))
        raise pytest.UsageError(f"Foundry requires collection of the complete declared suite: {args.suite}")
    config.pluginmanager.register(receipt)


class Receipt(Discovery):
    def __init__(self, root, args, config):
        self.root, self.args = root, args
        self.start = time.monotonic()
        folder = args.receipt
        folder.mkdir(mode=0o700, parents=True, exist_ok=False)
        owner = execution_lock(folder)
        if owner:
            config.add_cleanup(owner.close)
        super().__init__(folder / "discovery.json", args.suite)
        self.initial = snapshot(root, args.python, args.baseline, args.input, args.env_key)
        self.baseline = json.loads(args.baseline.read_bytes())
        self.selection = affected(root, args.suite, self.baseline, self.initial["additional"])
        save(folder / "plan.json", dict(scope=args.suite, inputs=self.initial, reason="pytest",
             host=socket.gethostname(), started=time.time(), pinned=args.baseline_sha256,
             keys=args.env_key, selection=self.selection))
        self.plan_digest = digest(folder / "plan.json")

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, config, items):
        if not self.selection:
            return
        exempt = set(self.selection["exempt"])
        for record in self.baseline.get("retirements", {}).values():
            if isinstance(record, dict) and isinstance(record.get("replacements"), list):
                exempt.difference_update(n.partition("::")[0] for n in record["replacements"]
                                         if isinstance(n, str))
        selected, other = [], []
        for item in items:
            optional = item.nodeid in self.baseline["nodes"] and item.nodeid.partition("::")[0] in exempt
            (other if optional else selected).append(item)
        if other:
            items[:] = selected
            config.hook.pytest_deselected(items=other)

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session, exitstatus):
        args = self.args
        folder = args.receipt
        save(folder / "report.json", self.report(session.exitstatus))
        final_snapshot = None
        if self.discovery.exists():
            final_snapshot = snapshot(self.root, args.python, args.baseline, args.input, args.env_key)
            save(folder / "result.json", dict(
                state="finished", plan=self.plan_digest, discovery=digest(self.discovery),
                report=digest(folder / "report.json"), exit=int(session.exitstatus),
                seconds=round(time.monotonic()-self.start, 3),
                stable=self.initial == final_snapshot))
        try:
            result = check(self.root, args, final_snapshot=final_snapshot)
        except (ValueError, OSError, TypeError, KeyError) as exc:
            result = dict(state="blocked", error=str(exc), evidence=str(folder))
        save(folder / "summary.json", result)
        terminal = session.config.pluginmanager.getplugin("terminalreporter")
        if terminal:
            terminal.write_line("Foundry " + json.dumps(result, ensure_ascii=False))
        if result["state"] != "passed" and session.exitstatus == 0:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
