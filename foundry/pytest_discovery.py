"""Executed with the trusted project's Python, independently of its test plan."""
import json
from pathlib import Path
import sys

import pytest

if __package__:
    from .privacy import scrub
else:
    from privacy import scrub


class Discovery:
    def __init__(self, discovery=None, scope=None):
        self.discovery = discovery
        self.scope = scope
        self.results = {}
        self.skip_reasons = {}
        self.deselected = []
        self.nodes = []
        self.collected = []
        self.patterns = []
        self.overrides = []

    def pytest_itemcollected(self, item):
        self.collected.append(item.nodeid)

    def pytest_deselected(self, items):
        self.deselected.extend(item.nodeid for item in items)

    def pytest_runtest_logreport(self, report):
        if report.failed or report.skipped or report.when == "call":
            previous = self.results.get(report.nodeid)
            if previous is None or report.failed or (report.skipped and previous == "passed"):
                self.results[report.nodeid] = report.outcome
                if report.skipped:
                    reason = getattr(report, "wasxfail", None)
                    if reason is not None:
                        reason = f"xfail: {reason}"
                    elif isinstance(report.longrepr, tuple) and len(report.longrepr) == 3:
                        reason = str(report.longrepr[2])
                    self.skip_reasons[report.nodeid] = " ".join(scrub(reason or "未提供原因").split())[:240]
                else:
                    self.skip_reasons.pop(report.nodeid, None)

    def pytest_collection_finish(self, session):
        self.patterns = session.config.getini("python_files")
        keys = {item.partition("=")[0].strip() for item in session.config.getoption("override_ini") or []}
        self.overrides = sorted(keys & {"python_files", "python_classes", "python_functions", "norecursedirs"})
        self.nodes = [item.nodeid for item in session.items]
        # Some project filters remove items without notifying pytest_deselected.
        reported = set(self.nodes + self.deselected)
        self.deselected.extend(node for node in self.collected if node not in reported)
        if self.discovery:
            nodes = self.nodes + self.deselected
            if self.scope:
                nodes = [n for n in nodes if n.startswith((self.scope + "/", self.scope + "::"))]
            self.discovery.write_text(json.dumps(nodes), encoding="utf8")

    def report(self, status):
        return dict(status=int(status), nodes=self.results, python_files=self.patterns,
                    deselected=self.deselected,
                    skip_reasons=self.skip_reasons,
                    collection_overrides=self.overrides,
                    files=sorted({n.partition("::")[0] for n in self.nodes}))


if __name__ == "__main__":
    suite, output, *mode = sys.argv[1:]
    plugin = Discovery(Path(mode[1]) if mode else None)
    options = ["-q", "--rootdir", str(Path.cwd()), "-p", "no:cacheprovider",
               "-p", "no:foundry.pytest_plugin", suite]
    if mode:
        status = pytest.main(options, plugins=[plugin])
        Path(output).write_text(json.dumps(plugin.report(status)), encoding="utf8")
        raise SystemExit(status)
    status = pytest.main(["--collect-only", *options], plugins=[plugin])
    if status:
        raise SystemExit(status)
    Path(output).write_text(json.dumps(dict(nodes=plugin.nodes + plugin.deselected,
                                            python_files=plugin.patterns,
                                            collection_overrides=plugin.overrides)), encoding="utf8")
