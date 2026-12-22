"""Local pytest receipts. Only execute suites explicitly selected by the operator."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import socket
import time

from .test_inventory import affected, project_env, reconcile, source_files, test_scope


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def markdown_text(path):
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    text = re.sub(r"(?ms)^ {0,3}(`{3,}|~{3,})[^\n]*\n.*?(?:^ {0,3}\1[ \t]*$|\Z)", "", text)
    return re.sub(r"<!--.*?-->|(`+)[^`\n]*\1", "", text, flags=re.S)


def reference_gaps(root, references, *, include_new=False):
    """Check pinned local inline Markdown references without accessing the network."""
    if not isinstance(references, dict) or not references:
        raise ValueError("references must map documents to local paths")
    gaps = []
    for document, paths in references.items():
        source = (root / document).resolve()
        if Path(document).is_absolute() or not source.is_relative_to(root.resolve()):
            raise ValueError("invalid reference source")
        if not isinstance(paths, list) or not paths:
            raise ValueError("expected required local references")
        links = set(re.findall(r"\[[^\]\n]+\]\(([^)\n]+)\)", markdown_text(source)))
        targets = set(paths)
        if include_new:
            targets.update(link for link in links if not re.match(r"[a-zA-Z][\w+.-]*:|//", link))
        for path in sorted(targets):
            if not isinstance(path, str) or not path or Path(path).is_absolute():
                raise ValueError("invalid local reference")
            name, sep, anchor = path.partition("#")
            target = (source.parent / name).resolve() if name else source
            if not target.is_relative_to(root.resolve()):
                raise ValueError("reference outside project")
            present = target.is_dir() if name.endswith("/") else target.is_file()
            if present and sep:
                headings = re.findall(r"^ {0,3}#{1,6}[ \t]+(.+)$", markdown_text(target), re.M)
                present = bool(anchor) and anchor in {h.strip().lower().replace(" ", "-") for h in headings}
            if path not in links or not present:
                gaps.append(f"{document} -> {path}")
    return gaps


def source_digest(root):
    if root.is_file():
        return digest(root)
    version = sha256()
    for parent, dirs, files in os.walk(root, onerror=raise_error):
        directory = Path(parent)
        relative = directory.relative_to(root)
        dirs[:] = sorted(d for d in dirs if d not in {
            ".git", ".runs", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"
        })
        for name in sorted(files):
            if name.endswith((".pyc", ".pyo")):
                continue
            path = directory / name
            if not path.is_file() or path.is_symlink():
                raise ValueError("unsupported input: " + str(path))
            version.update(json.dumps([str(relative / name), digest(path)]).encode())
        if any((directory / d).is_symlink() for d in dirs):
            raise ValueError("unsupported directory link in " + str(parent))
    return version.hexdigest()


def snapshot(root, python, baseline, inputs, keys):
    env = project_env(root)
    probe = """from hashlib import sha256
from importlib.metadata import distributions
import json, sys
def fingerprint(dist):
    # Hash the full metadata once instead of parsing it separately for name and version.
    metadata = dist.read_text("METADATA") or dist.read_text("PKG-INFO") or dist.read_text("")
    record = dist.read_text("RECORD")
    if not metadata:
        raise ValueError("missing distribution metadata")
    return sha256(metadata.encode()).hexdigest(), sha256(record.encode()).hexdigest() if record else ""
print(json.dumps([sys.version, sorted(map(fingerprint, distributions()))]))
"""
    # Overlap the isolated package probe with the file scan. Never reuse a previous snapshot.
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(subprocess.check_output, [python, "-B", "-c", probe], cwd=root, env=env)
        source = source_digest(root)
        additional = {str(p.resolve()): source_digest(p.resolve(strict=True)) for p in inputs}
        packages = pending.result()
    options = {k: v for k, v in env.items() if k.startswith(("PYTEST_", "PYTHON")) or k in keys}
    # pytest sets this only inside a running session. Its version is in the package snapshot.
    options.pop("PYTEST_VERSION", None)
    # Nested pytest inherits the parent test name and clears it during teardown.
    options.pop("PYTEST_CURRENT_TEST", None)
    return dict(project=str(root), source=source, baseline=digest(baseline),
                dependencies=sha256(packages).hexdigest(),
                options=sha256(json.dumps(options, sort_keys=True).encode()).hexdigest(),
                additional=additional,
                interpreter=os.path.abspath(python), executable=digest(python),
                policy=[digest(Path(__file__).with_name(f)) for f in
                        ("quality_run.py", "pytest_discovery.py", "test_inventory.py", "pytest_plugin.py", "privacy.py")])


def raise_error(error):
    raise error


def save(path, data):
    temporary = path.with_suffix(".tmp")
    with temporary.open("x") as stream:
        json.dump(data, stream, indent=2)
    temporary.replace(path)


def profile_path(root):
    if "FOUNDRY_PYTEST_PROFILE" in os.environ:
        path = Path(os.environ["FOUNDRY_PYTEST_PROFILE"])
        if not path.is_absolute():
            raise ValueError("FOUNDRY_PYTEST_PROFILE must be absolute")
        return path
    directory = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    if not directory.is_absolute():
        directory = Path.home() / ".config"
    name = sha256(os.fsencode(root.resolve())).hexdigest()
    return directory / "agent-foundry" / "pytest" / (name + ".json")


def profile_enabled(root):
    return "FOUNDRY_PYTEST_PROFILE" in os.environ or profile_path(root).exists()


def profile(root):
    """Use one operator-selected configuration for pytest and handoff."""
    from argparse import Namespace

    path = profile_path(root)
    data = json.loads(path.read_bytes())
    required = {"project", "suite", "baseline", "sha256", "store"}
    if not required <= data.keys() or data.keys() - required - {"input", "env_key", "also_check"}:
        raise ValueError("invalid pytest profile fields")
    if not Path(data["project"]).is_absolute() or Path(data["project"]).resolve() != root:
        raise ValueError("pytest profile project mismatch")
    for key in ("input", "env_key"):
        values = data.get(key, [])
        if not isinstance(values, list) or not all(isinstance(v, str) and v for v in values):
            raise ValueError("invalid pytest profile " + key)

    def scope(item):
        if not re.fullmatch("[a-f0-9]{64}", item["sha256"]):
            raise ValueError("invalid baseline digest")
        return Namespace(action="status", suite=test_scope(root, item["suite"]), python=Path(sys.executable),
                         baseline=(root / item["baseline"]).resolve(), baseline_sha256=item["sha256"],
                         store=(root / item["store"]).resolve(), env_key=data.get("env_key", []),
                         input=[(root / p).resolve() for p in data.get("input", [])])

    primary = scope(data)
    extra = data.get("also_check", [])
    if not isinstance(extra, list) or any(not isinstance(item, dict) or set(item) != required - {"project"}
                                          for item in extra):
        raise ValueError("invalid also_check scopes")
    primary.also_check = [scope(item) for item in extra]
    return primary


def registered_status(root):
    primary = profile(root)
    if not primary.also_check:
        return latest_status(root, primary)
    results = []
    for args in [primary, *primary.also_check]:
        try:
            results.append(latest_status(root, args))
        except (ValueError, OSError, KeyError, TypeError, AttributeError, subprocess.CalledProcessError) as exc:
            results.append(dict(scope=args.suite, store=str(args.store), state="invalid", error=str(exc)))
    state = next((r["state"] for r in results if r["state"] != "passed"), "passed")
    return dict(state=state, level="local-pytest", scopes=results)


def acquire_suite(root, scope):
    """Hold an advisory lock for the local suite, across receipt stores."""
    directory = Path.home() / ".cache" / "agent-foundry" / "locks"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    key = json.dumps([str(root.resolve()), scope]).encode()
    lock = (directory / sha256(key).hexdigest()).open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        lock.close()
        if isinstance(exc, (BlockingIOError, PermissionError)):
            raise BlockingIOError(f"Foundry suite already running: {scope}") from exc
        raise
    return lock


def execution_lock(folder):
    """Tie liveness to this receipt, not to a later retry of the same suite."""
    if os.name != "posix":
        return None
    import fcntl
    handle = (folder / "execution.lock").open("xb")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        raise
    return handle


def activity(folder, metadata):
    if os.name != "posix" or metadata.get("host") != socket.gethostname():
        return "unknown"
    import fcntl
    try:
        with (folder / "execution.lock").open("rb") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return "running"
    except OSError:
        return "unknown"
    return "interrupted"


def latest_status(root, args):
    """Inspect a dedicated store without falling back to an older passing run."""
    from argparse import Namespace

    store = args.store.resolve()
    scope = test_scope(root, args.suite)
    info = dict(store=str(store), scope=scope, level="local-pytest")
    if store.is_relative_to(root) and not store.is_relative_to(root / ".runs"):
        raise ValueError("store receipts outside the project or under .runs")
    plans = []
    for folder in store.iterdir() if store.exists() else ():
        plan = folder / "plan.json"
        try:
            if folder.is_symlink() or plan.is_symlink() or not plan.is_file():
                raise ValueError("missing or linked receipt plan")
            raw = plan.read_bytes()
            data = json.loads(raw)
            started = data["started"]
            if type(started) not in (float, int) or not math.isfinite(started):
                raise ValueError("invalid start time")
            end = folder / "result.json"
            if end.exists():
                outcome = json.loads(end.read_bytes())
                if "plan" not in outcome:
                    raise ValueError("unverified receipt without plan digest")
                if outcome["plan"] != sha256(raw).hexdigest():
                    raise ValueError("changed plan")
            if data["scope"] == scope and data["inputs"]["project"] == str(root):
                plans.append((started, folder))
        except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
            return dict(info, state="invalid", evidence=str(folder), error=str(exc))
    info["history_count"] = len(plans)
    if not plans:
        return dict(info, state="missing")
    plans.sort(reverse=True)
    started, folder = plans[0]
    if len(plans) > 1 and plans[1][0] == started:
        return dict(info, state="invalid", error="ambiguous latest start time")
    selected = Namespace(**(vars(args) | {"receipt": folder}))
    result = dict(info, started=started) | check(root, selected)
    if len(plans) > 1 and "seconds" in result:
        prior_start, prior = plans[1]
        if len(plans) == 2 or plans[2][0] != prior_start:
            result["comparison"] = compare_runs(folder, prior, prior_start)
    return result


def compare_runs(folder, prior, started):
    """Compare recorded inputs only. Never promote a historical result to a verdict."""
    try:
        current = json.loads((folder / "plan.json").read_bytes())
        old = json.loads((prior / "plan.json").read_bytes())
        end = json.loads((prior / "result.json").read_bytes())
        if (end.get("state") != "finished" or not end.get("stable")
                or any(digest(prior / (key + ".json")) != end[key]
                       for key in ("plan", "discovery", "report"))):
            return None
        seconds = end["seconds"]
        if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
            return None
        fields = ("scope", "inputs", "pinned", "keys", "selection")
        same = all(current.get(k) == old.get(k) for k in fields)
        return dict(started=started, seconds=seconds, exit=end["exit"], same_inputs=same)
    except (ValueError, OSError, AttributeError, KeyError, TypeError, OverflowError):
        return None


def check(root, args, *, final_snapshot=None):
    scope = test_scope(root, args.suite)
    if args.action == "run":
        try:
            lock = acquire_suite(root, scope)
        except BlockingIOError as exc:
            return dict(scope=scope, state="blocked", level="local-pytest", error=str(exc))
        with lock:
            return _check(root, args, scope, final_snapshot, lock)
    return _check(root, args, scope, final_snapshot)


def _check(root, args, scope, final_snapshot, lock=None):
    inputs = getattr(args, "input", [])
    keys = sorted(set(getattr(args, "env_key", [])))
    expected = getattr(args, "baseline_sha256", None)
    python = (args.python or root / ".venv/bin/python").absolute()
    folder = args.receipt.resolve()
    if folder.is_relative_to(root) and not folder.is_relative_to(root / ".runs"):
        raise ValueError("store receipts outside the project or under .runs")
    plan = folder / "plan.json"
    end = folder / "result.json"
    discovery = folder / "discovery.json"
    report = folder / "report.json"
    info = dict(scope=scope, evidence=str(folder), level="local-pytest")
    if any(k not in os.environ for k in keys):
        return dict(info, state="blocked", error="missing declared configuration")
    if expected and expected != digest(args.baseline):
        return dict(info, state="invalid", error="baseline digest mismatch")
    if args.action == "run":
        start = time.monotonic()
        initial = snapshot(root, python, args.baseline, inputs, keys)
        folder.mkdir(parents=True, exist_ok=False, mode=0o700)
        cmd = [python, "-B", Path(__file__).with_name("pytest_discovery.py"), scope]
        env = project_env(root)
        from contextlib import ExitStack
        with ExitStack() as stack:
            owner = execution_lock(folder)
            if owner:
                stack.callback(owner.close)
            save(plan, dict(scope=scope, inputs=initial, reason=args.reason, started=time.time(),
                            pinned=expected, keys=keys, host=socket.gethostname()))
            plan_digest = digest(plan)
            log = stack.enter_context((folder / "pytest.log").open("x"))
            # Keep the POSIX lock alive if the parent is killed before pytest exits.
            inherited = {"pass_fds": (lock.fileno(), owner.fileno())} if owner else {}
            proc = subprocess.run([*cmd, report, "run", discovery], cwd=root, env=env, **inherited,
                                  stdout=log, stderr=subprocess.STDOUT)
            if not discovery.exists() or not report.exists():
                save(end, dict(state="blocked", exit=proc.returncode, stage="pytest", plan=plan_digest))
            else:
                final_snapshot = snapshot(root, python, args.baseline, inputs, keys)
                save(end, dict(state="finished", plan=plan_digest, discovery=digest(discovery),
                               report=digest(report), exit=proc.returncode,
                               seconds=round(time.monotonic()-start, 3),
                               stable=initial == final_snapshot))
    if not plan.exists():
        return dict(info, state="missing")
    metadata = json.loads(plan.read_bytes())
    info.update(reason=metadata["reason"], version=metadata["inputs"]["source"])
    if not end.exists():
        live = activity(folder, metadata)
        if not end.exists():
            return dict(info, state="unfinished", activity=live)
    outcome = json.loads(end.read_bytes())
    if not isinstance(outcome, dict):
        return dict(info, state="invalid")
    if outcome.get("state") == "blocked":
        if outcome.get("plan") != digest(plan):
            return dict(info, state="invalid", error="missing or changed blocked plan digest")
        return dict(info, state="blocked", stage=outcome["stage"], exit=outcome["exit"])
    seconds = outcome.get("seconds")
    if (outcome.get("state") != "finished" or type(outcome.get("stable")) is not bool
            or type(outcome.get("exit")) is not int or type(seconds) not in (int, float)
            or seconds < 0 or (type(seconds) is float and not math.isfinite(seconds))):
        return dict(info, state="invalid", error="invalid receipt outcome")
    if any(not p.exists() or digest(p) != outcome[p.stem] for p in (plan, discovery, report)):
        return dict(info, state="invalid")
    info.update(seconds=outcome["seconds"])
    current = final_snapshot or snapshot(root, python, args.baseline, inputs, keys)
    changed = sorted(k for k in current.keys() | metadata["inputs"].keys()
                     if current.get(k) != metadata["inputs"].get(k))
    if metadata["scope"] != scope or metadata.get("pinned") != expected or metadata.get("keys") != keys:
        changed.append("plan")
    if not outcome["stable"]:
        changed.append("during_run")
    if "baseline" in changed or metadata["scope"] != scope:
        return dict(info, state="stale", changed=changed)
    baseline = json.loads(args.baseline.read_bytes())
    selection = metadata.get("selection")
    if not changed and selection and selection != affected(root, scope, baseline, current["additional"]):
        changed.append("impact")
    actual = json.loads(report.read_bytes())
    skipped = {node: actual.get("skip_reasons", {}).get(node, "未记录原因")
               for node, status in actual["nodes"].items()
               if status == "skipped" and node.startswith((scope + "/", scope + "::"))}
    discovered = json.loads(discovery.read_bytes())
    if changed:
        # Historical counts exclude today's filesystem and today's selection policy.
        previous = reconcile(scope, discovered, baseline, actual,
                             exempt=selection["exempt"] if selection else ())
        gaps = previous["gaps"]
        return dict(info, state="stale", changed=changed, previous=dict(
            skip_reasons=skipped,
            recorded=previous["recorded"], expected=previous["expected"], exit=outcome["exit"],
            counts={k: len(v) for k, v in gaps.items() if k != "uncollected_files"},
            first={k: v[0] for k, v in gaps.items() if v}))
    if selection:
        info["selection"] = selection
    diff = reconcile(scope, discovered, baseline, actual,
                     source_files(root, scope, actual.get("python_files", [])),
                     selection["exempt"] if selection else (),
                     reviewed_source=current["source"] if expected else None,
                     review_root=args.baseline.resolve().parent)
    diff.pop("absent_in_both")
    gaps = diff.pop("gaps")
    if "references" in baseline:
        gaps["references"] = reference_gaps(root, baseline["references"])
    passed = diff["aligned"] and not gaps.get("references") and outcome["exit"] == 0
    state = "failed" if not passed else ("passed" if expected else "unverified")
    return dict(info, **diff, state=state, baseline_digest=metadata["inputs"]["baseline"],
                skip_reasons=skipped,
                counts={k: len(v) for k, v in gaps.items()},
                first={k: v[0] for k, v in gaps.items() if v})
