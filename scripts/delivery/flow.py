"""Local delivery tools. All paths in project files are relative to the checkout."""

import argparse
import csv
import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

VERSION = "0.7"
HOME = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share") / "codex-delivery"
CONFIG = ".delivery/project.json"
IGNORE = "/.delivery/*\n!/.delivery/project.json\n"
BOARD = ".delivery/dashboard/index.html"
TAG = "<!-- delivery:"
ENTRY = """<!-- delivery:start -->
## 需求接续
正常开工、继续、切换和自检时，在项目根运行 `python3 "${XDG_DATA_HOME:-$HOME/.local/share}/codex-delivery/flow.py" status`，按输出的现行入口核实，并读取同目录 GUIDE.md。显式指定任务优先。重要决定、结果、失败、插单或交接时主动维护原清单与证据。用户要求对齐时重读有效范围。咨询只读。工具不可用时按本项目现行规则接续，标明协作状态未知，不抢占写入。历史归档默认不加载。
<!-- delivery:end -->"""
LEGACY_ENTRY = ENTRY.replace(
    '"${XDG_DATA_HOME:-$HOME/.local/share}/codex-delivery/flow.py"',
    "~/.local/share/codex-delivery/flow.py",
)
STATES = {
    "未启动",
    "进行中",
    "待验",
    "待复验",
    "失败",
    "阻塞",
    "暂停",
    "待核",
    "已验收",
    "待集成",
}


def now():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def read(path, default=None):
    if not path.exists() and default is not None:
        return default
    return json.loads(path.read_text())


def atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as out:
        tmp = Path(out.name)
        try:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
            if path.exists():
                tmp.chmod(path.stat().st_mode & 0o777)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def save(path, data):
    atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


@contextmanager
def lock(folder):
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (folder / "lock").open("a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        yield


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def local(root, name):
    require(name and not Path(name).is_absolute(), "需要项目相对路径")
    require(Path(name).parts[:1] != (".delivery",) or name == CONFIG,
            "本机资料不能作为共享来源")
    path = (root / name).resolve()
    require(
        root in path.parents
        and not {".git", "archive", "archives", "归档"}
        & set(path.relative_to(root).parts),
        "越界或归档路径",
    )
    require(
        not (root / name).is_symlink() and path == root / name,
        "路径不能使用链接或上级跳转",
    )
    return path


def git(root, *args):
    proc = subprocess.run(
        ["git", "--no-optional-locks", "-C", str(root), *args],
        check=False,
        text=True,
        capture_output=True,
    )
    return proc.stdout.strip() if proc.returncode == 0 else ""


def public(value, *, limit=380):
    value = str(value)
    if re.search(
        r"""(?ix)(?:["']?(?:[\w-]*(?:token|secret|password|passwd)|api[_-]?key|authorization|cookie|credential|密钥|口令|密码)["']?\s*[:=]|bearer\s|token\s*[:=]|password\s*[:=]|secret\s*[:=]|api[_-]?key\s*[:=]|私钥|密码|https?://|/home/|-----BEGIN)""",
        value,
    ):
        return "敏感内容已省略"
    return value[:limit]


def data_key(root):
    return digest(str(root).encode())[:20]


def private_dir(root, name):
    path = root / ".delivery" / name
    require(path.resolve() == path and not path.is_symlink(), "本机目录不可使用链接")
    return path


def ensure_ignored(root):
    path = local(root, ".gitignore")
    text = path.read_text() if path.exists() else ""
    if IGNORE not in text:
        atomic(path, text + ("\n" if text and not text.endswith("\n") else "") + IGNORE)
    check_layout(root)


def check_layout(root):
    """Reject private files in Git, unsafe paths and missing exclusions before use."""
    for part in ("state", "archives", "dashboard", "handoffs", "evidence", "tmp"):
        private_dir(root, part)
    for file in ("state/lock", "state/claims.json", "state/sources.json",
                 "dashboard/index.html", "dashboard/snapshot.json", "dashboard/lock"):
        require(not (root / ".delivery" / file).is_symlink(), "本机文件不可使用链接")
    if git(root, "rev-parse", "--show-toplevel") == str(root):
        tracked = git_paths(root, "ls-files", "-z", "--", ".delivery")
        require(not tracked - {CONFIG}, "本机资料已被 Git 跟踪，请先核对")
        probes = [".delivery/" + name + "/probe" for name in
                  ("state", "dashboard", "archives", "evidence", "handoffs", "tmp")]
        probes += [BOARD, ".delivery/state/local.json", ".delivery/evidence/index.json"]
        ignored = git(root, "check-ignore", "--no-index", *probes, CONFIG).splitlines()
        require(set(ignored) == set(probes), "请核对 .delivery 的 Git 忽略规则")


def state(root):
    return private_dir(root, "state")


def shared(root):
    return state(authority(root))


def source_files(c):
    return list(
        dict.fromkeys([*c["specs"], *c.get("catalogs", {}), *c.get("rules", [])])
    )


def proof_scope(item):
    # Display metadata and assignment changes do not change an acceptance result.
    presentation = {
        "thread",
        "owner",
        "next",
        "stop",
        "archiveCandidate",
        "resumeReady",
    }
    return digest(
        encode({k: v for k, v in item.items() if k not in presentation}).encode()
    )


def native_hash(root, c):
    text = local(root, c["checklist"]).read_text().splitlines()
    return {
        x["id"]: digest(encode([line for line in text if x["anchor"] in line]).encode())
        for x in c.get("focus", [])
    }


def anchors(root, c):
    result = {}
    for name in source_files(c):
        path = local(root, name)
        if path.is_file():
            result[name] = digest(path.read_bytes())
    return result


def private_context(root, c, alerts):
    """Never merge machine state into a writable binding or an acceptance decision."""
    path = state(root) / "local.json"
    if not path.exists():
        return {}
    try:
        data = read(local(state(root), "local.json"))
        require(isinstance(data, dict), "配置格式错误")
        require(
            data.get("target") == data_key(root)
            and data.get("project") == c["project"]
            and data.get("scope") == c["scope"],
            "本机记录与绑定不符",
        )
        for key in ("checks", "calls", "related"):
            rows = data.get(key, [])
            require(isinstance(rows, list) and all(isinstance(x, dict) for x in rows),
                    "记录格式错误")
        refs = data.get("receipts", [])
        require(isinstance(refs, list), "回执格式错误")
        for name in refs:
            require(isinstance(name, str) and name.startswith("@"), "需要本机回执")
            local(state(root), name[1:])
        require(isinstance(data.get("evidence", {}), dict), "证据索引格式错误")
        threads = data.get("threads", {})
        require(isinstance(threads, dict) and all(isinstance(v, dict) for v in threads.values()),
                "任务会话格式错误")
        return data
    except (OSError, ValueError, TypeError):
        alerts.append("本机记录不可读或项目范围不符，回执和会话待核")
        return {}


def project_entry(text):
    return CONFIG in text and re.search(r"""flow\.py["']?\s+status\b""", text) is not None


def bind(root, c):
    require(not set(c).intersection({"calls", "related", "checks", "localState", "localEvidence", "thread", "threads"})
            and all(not {"thread", "threads", "localEvidence", "related"}.intersection(item)
                    for item in c.get("focus", []))
            and not any(str(name).startswith("@") for name in c.get("receipts", [])),
            "请将个人会话、调用统计及本机回执放入 .delivery/state/local.json")
    require(
        c["specs"]
        and c["project"]
        and c["goal"]
        and c["scope"]
        and c["framework"]
        and isinstance(c["limits"], list),
        "缺少目标或现行规范",
    )
    for name in source_files(c) + [c["checklist"], "AGENTS.md"]:
        require(local(root, name).is_file(), "缺少 " + name)
    initial = {}
    if c.get("continueFrom") and not (state(root) / "sources.json").exists():
        checklist_text = local(root, c["checklist"]).read_text()
        continuation(checklist_text, c, c["continueFrom"], root)
        initial = {"quotes": c["continueFrom"]}
    require(not (root / ".codex/delivery.json").exists(), "旧绑定尚未迁移，先备份并核对")
    config = local(root, CONFIG)
    require(not config.exists() or read(config) == c, "入口已有不同配置，请先核对")
    ensure_ignored(root)
    path = local(root, "AGENTS.md")
    text = path.read_text()
    if ENTRY not in text and LEGACY_ENTRY not in text and not project_entry(text):
        require("<!-- delivery:start -->" not in text, "已存在其他接入版本")
        atomic(path, text + "\n" + ENTRY + "\n")
    if not config.exists():
        save(config, c)
    base = state(root) / "sources.json"
    if not base.exists():
        if initial:
            initial["scope"] = scope_key(root, checklist_text, c, anchors(root, c))
        save(
            base,
            {
                "files": anchors(root, c),
                "native": native_hash(root, c),
                "focusHash": digest(encode(c.get("focus", [])).encode()),
                "body": digest(
                    native_body(local(root, c["checklist"]).read_text()).encode()
                ),
                "lines": baseline(root, c),
                "clauses": clauses(root, c),
                **({"continuation": initial} if initial else {}),
                "source": "首次接入，仅用于识别后续差异",
            },
        )
    return {
        "project": c["project"],
        "entry": CONFIG,
        "coverage": "首次接入不能证明此前无遗漏",
    }


def tracked(text):
    items = {}
    for line in text.splitlines():
        if line.startswith(TAG):
            require(line.endswith(" -->"), "任务标记损坏")
            item = json.loads(line[len(TAG) : -4])
            require(item["id"] not in items, "重复任务 " + item["id"])
            items[item["id"]] = item
    return items


def render(item):
    return (
        TAG
        + encode(item)
        + " -->\n- ["
        + ("x" if item["status"] == "已验收" else " ")
        + "] "
        + item["id"]
        + " · "
        + item["title"]
        + " · "
        + item["status"]
        + " · "
        + item["next"]
        + "\n"
    )


def rows(root, c):
    for name, fmt in c.get("catalogs", {}).items():
        path = local(root, name)
        if not path.exists():
            continue
        with path.open(encoding="utf-8-sig") as fh:
            for n, row in enumerate(csv.reader(fh) if fmt == "behavior" else fh, 1):
                if fmt == "behavior":
                    if n == 1 or not row:
                        continue
                    ident, title, link = row[0], row[2], row[-1]
                    note = "缺少断言引用" if link.strip() in ("", "-") else "已关联，待核证据"
                else:
                    bits = [cell.strip() for cell in row.strip().strip("|").split("|")]
                    if len(bits) < 2 or not row.startswith("|"):
                        continue
                    ident = bits[0].split(" ")[0]
                    if not re.fullmatch(fmt, ident):
                        continue
                    title = bits[1] if not bits[1].isdigit() else " · ".join(bits[2:5])
                    note = "待核映射"
                yield {
                    "id": ident,
                    "baseline": digest(
                        encode(row[:-1] if fmt == "behavior" else bits).encode()
                    ),
                    "title": title[:90],
                    "source": f"{name}:{n}",
                    "next": note,
                    "status": "待核",
                }


def references(root, c):
    paths = [c["checklist"], *c.get("receipts", [])]
    result = {}
    for name in paths:
        path = (
            local(state(root), name[1:])
            if name.startswith("@") and name != c["checklist"]
            else local(root, name)
        )
        if path.is_file():
            result[name] = path.read_text()
    return result


def clauses(root, c):
    entries = {}
    for t in rows(root, c):
        entries.setdefault(t["source"].rsplit(":", 1)[0], {})[t["id"]] = t["baseline"]
    for name in c["specs"]:
        path = local(root, name)
        if not path.exists():
            continue
        for line in path.read_text().splitlines():
            if line.startswith("### [D-"):
                ident = line[5:].partition("] ")[0]
                entries.setdefault(name, {})[ident] = digest(line.encode())
    return entries


def working_copy(root, c):
    """Fingerprint changes without exporting diffs or receipt contents."""
    if not git(root, "rev-parse", "--show-toplevel"):
        return ""
    paths = git(
        root, "ls-files", "-z", "--modified", "--others", "--exclude-standard"
    ).split("\0")
    excluded = set(source_files(c) + [CONFIG, c["checklist"], *c.get("receipts", [])])
    bits = [
        git(
            root,
            "diff",
            "--cached",
            "--raw",
            "--no-abbrev",
            "--no-ext-diff",
            "--",
            ".",
            *[":(exclude)" + n for n in excluded],
        )
    ]
    for name in sorted(set(paths) - excluded - {""}):
        if name.startswith(".delivery/"):
            continue
        f = root / name
        bits.append(
            (
                name,
                digest(f.read_bytes())
                if f.is_file() and not f.is_symlink() and root in f.resolve().parents
                else None,
            )
        )
    return digest(encode(bits).encode())


def native_body(text):
    # Structured tasks have their own per-clause revision.
    return re.sub(r"(?m)^<!-- delivery:.* -->\n- \[.\] .*\n?", "", text).strip()


def line_index(text):
    return [
        digest(line.strip().encode())
        for line in text.splitlines()
        if line.strip() and not line.startswith("### [D-")
    ]


def baseline(root, c):
    return {n: line_index(local(root, n).read_text()) for n in c["specs"]}


def drift(root, c, base, text, alerts):
    from difflib import SequenceMatcher

    for name, old in base.get("lines", {}).items():
        if name not in c["specs"] or not local(root, name).is_file():
            continue
        lines = local(root, name).read_text().splitlines()
        indices = [
            i
            for i, line in enumerate(lines, 1)
            if line.strip() and not line.startswith("### [D-")
        ]
        for op, a, b, x, y in SequenceMatcher(
            None, old, line_index("\n".join(lines)), autojunk=False
        ).get_opcodes():
            if op != "equal":
                where = (
                    f"{indices[x]}–{indices[y - 1]}"
                    if y > x
                    else f"原第 {a + 1} 个条款起，删除不代表取消"
                )
                alerts.append(f"查漏 · {name} · {where}")
    if base.get("body") and digest(native_body(text).encode()) != base["body"]:
        alerts.append("清单原文或范围决定变化，先核当前停点")


def evidence_ok(root, c, t):
    if not all(
        t.get(k) for k in ("evidence", "version", "proof", "revision", "oracle")
    ):
        return False
    inputs = c.get("dependencies", {})
    if any(
        not local(root, n).is_file() for n in inputs.get(t["id"], inputs.get("*", []))
    ):
        return False
    try:
        path = local(root, t["evidence"])
        return (
            path.is_file()
            and path.stat().st_size > 0
            and digest(path.read_bytes()) == t["proof"]
            and revision(root, c, t["id"], t.get("inputs", [])) == t["revision"]
        )
    except (OSError, ValueError):
        return False


def native_entries(text, c):
    """Read native checkbox rows and mapped prose without treating a tick as acceptance."""
    section = ""
    for number, line in enumerate(text.splitlines(), 1):
        if line.startswith("#"):
            section = line.lstrip("# ").strip()
        match = re.match(r"^\s*[-*+]\s+\[([ xX])\]\s+(.+)", line)
        mapped = [
            x["id"]
            for x in c.get("focus", [])
            if x.get("anchor") and x["anchor"] in line
        ]
        if not match and not mapped:
            continue
        title = match[2] if match else line
        labeled = re.match(r"\*\*([\w.-]+)\s+(.+?)\*\*", title)
        numbered = re.match(r"(\d+)\s+", title) if match else None
        # Bare numbers can be dates or measurements. Only match a registered ID.
        label = labeled
        if numbered and any(x["id"] == numbered[1] for x in c.get("focus", [])):
            label = numbered
        ident = mapped[0] if len(mapped) == 1 else label[1] if label else ""
        yield {
            "id": ident,
            "source": f"{c['checklist']}:{number}",
            "section": section,
            "kind": ("已勾选，需核证" if match[1].lower() == "x" else "未勾选")
            if match
            else "原生段落",
            "text": line,
            "title": labeled[2] if labeled else title[:80],
        }


def continuation(text, c, selection, root=None):
    """Codex chooses the applicable source, never supplies a replacement result."""
    require(
        isinstance(selection, dict) and set(selection) == {"action", "basis", "stop"},
        "需要行动、范围与停止条件原文",
    )
    resolved = {}
    quotations = {}
    for key, value in selection.items():
        name = value["file"] if isinstance(value, dict) else c["checklist"]
        quote = value["quote"] if isinstance(value, dict) else value
        require(
            name == c["checklist"] or (root and name in source_files(c)), "非登记来源"
        )
        body = text if name == c["checklist"] else local(root, name).read_text()
        require(
            isinstance(quote, str)
            and quote.strip()
            and "\n" not in quote
            and public(quote) == quote
            and body.count(quote) == 1,
            "依据缺失、敏感或无法唯一定位 " + key,
        )
        quotations[key] = quote
        index = body[: body.index(quote)].count(chr(10))
        resolved[key] = f"{name}:{index + 1}"
        if key == "action":
            line = body.splitlines()[index]
            require(
                not line.lstrip().startswith(("#", "<!--", "```")) and TAG not in line,
                "需定位行动正文",
            )
            entry = next(
                native_entries(
                    line,
                    dict(
                        c,
                        checklist=name,
                        focus=c.get("focus", []) if name == c["checklist"] else [],
                    ),
                ),
                None,
            )
            require(
                not entry or not entry["kind"].startswith("已勾选"),
                "不能重开已勾选原项",
            )
            row = entry or {"id": "", "text": line, "title": quote}
            row["source"] = resolved[key]
    selection = quotations
    if not row["id"]:
        row["id"] = "原文-" + digest(row["text"].encode())[:12]
    return {
        "id": row["id"],
        "title": next(
            (x["title"] for x in c.get("focus", []) if x["id"] == row["id"]),
            row["title"],
        ),
        "source": row["source"],
        "next": selection["action"],
        "basis": selection["basis"],
        "stop": selection["stop"],
        "locations": resolved,
    }


def scope_key(root, text, c, files):
    # Structured criteria are checked individually. Retain the set of identifiers
    # and all context outside those criteria, including the complete rules.
    scope = dict(files)
    for name in set(c["specs"]) - set(c.get("rules", [])) - set(c.get("catalogs", {})):
        if name in files:
            body = local(root, name).read_text()
            normalized = re.sub(r"(?m)^(### \[D-[\w.-]+\]) .*$", r"\1", body)
            if body != normalized:
                scope[name] = digest(normalized.encode())
    return digest(encode([native_body(text), scope, c]).encode())


SCOPE_ALERTS = (
    "缺独立",
    "条款变更",
    "缺少现行",
    "清单原文",
    "缺少清单",
    "重复验收",
    "查漏",
    "绑定变化",
)


def affected_conflicts(c, task, conflicts):
    if not conflicts:
        return []
    deps = c.get("dependencies", {})
    paths = set(deps.get(task["id"], deps.get("*", []))).union(task.get("inputs", []))
    for part in task.get("assignment", []):
        paths.update(part.get("area", []))
        paths.update(part.get("overlap", []))
    if not paths:
        return conflicts
    paths.update(
        [CONFIG, "AGENTS.md", c["checklist"], *source_files(c), *c.get("receipts", [])]
    )
    if task.get("evidence"):
        paths.add(task["evidence"])
    return [
        name
        for name in conflicts
        if any(name == x or name.startswith(x + "/") for x in paths)
    ]


def resolve_tasks(root, c, items, focus, alerts):
    blocked = any(a.startswith(SCOPE_ALERTS) for a in alerts)
    for t in items:
        t.setdefault("owner", "未分工")
        if t.get("conflicts"):
            t["next"] = "先核实并解决本项集成冲突"
            t["gap"] = "集成冲突待核 " + "、".join(t["conflicts"])
            if t["status"] == "已验收":
                t["status"] = "待复验"
        if blocked or t.get("conflicts"):
            t.pop("resumeReady", None)
            t.pop("archiveCandidate", None)
        t.pop("ready", None)
        if t["status"] in ("待验", "待复验", "已验收"):
            t["ready"] = (
                not blocked
                and not t.get("conflicts")
                and evidence_ok(root, c, t)
                and not t.get("pendingRuns")
                and not t.get("unverifiedRuns")
            )
            if not t["ready"]:
                t["gap"] = (
                    t.get("gap") or "Codex 先核同范围、同版本依据和回执，暂不验收"
                )
                if t["status"] == "已验收" and not evidence_ok(root, c, t):
                    t["status"] = "待复验"
        if t.get("layerClosed"):
            t["gap"] = "本层已止步，保留未交付事实。只有新独立依据或另行授权才重开"
    candidates = [
        t
        for t in focus
        if t["status"] in ("未启动", "进行中", "待验", "待复验", "失败")
        and t.get("gap") != "原生验收缺同版证据"
        and not t.get("conflicts")
        and not t.get("layerClosed")
        and not t.get("hold")
        and not t.get("choice")
    ]
    if len(candidates) > 1:
        alerts.append("多项可继续，需从原文核实现行优先级")
        return None
    return None if blocked or not candidates else candidates[0]["id"]


def authority(root):
    common = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common and Path(common).name == ".git":
        main = Path(common).resolve().parent
        if main != root:
            return main
    return root


def git_paths(root, *args):
    proc = subprocess.run(
        ["git", "--no-optional-locks", "-C", str(root), *args],
        check=False,
        capture_output=True,
    )
    require(proc.returncode == 0, "工作树状态不可读")
    return {os.fsdecode(path) for path in proc.stdout.split(b"\0") if path}


def file_state(root, name):
    path = root / name
    require(
        root in path.resolve().parents and not path.is_symlink(), "工作树文件类型待核"
    )
    if not path.exists():
        return None
    require(path.is_file(), "非普通文件待核")
    return [digest(path.read_bytes()), bool(path.stat().st_mode & 0o111)]


def branch_progress(root, claims):
    """Only inspect registered worktrees with active claims. Do not persist code or paths to other trees."""
    foreign = {v["tree"] for v in claims.values() if v["tree"] != data_key(root)}
    if not foreign:
        return
    trees = {
        data_key(Path(line[9:])): Path(line[9:])
        for line in git_paths(root, "worktree", "list", "--porcelain", "-z")
        if line.startswith("worktree ")
    }
    unresolved = git_paths(root, "diff", "--name-only", "--diff-filter=U", "-z")
    changed = {}
    for key in foreign:
        branch = trees.get(key)
        try:
            require(
                branch and branch.is_dir() and authority(branch) == root, "工作树失联"
            )
            base = git(branch, "merge-base", "HEAD", git(root, "rev-parse", "HEAD"))
            require(base, "共同基线未知")
            names = git_paths(
                branch,
                "diff",
                "--no-ext-diff",
                "--no-renames",
                "--name-only",
                "-z",
                base,
                "--",
            ) | git_paths(branch, "ls-files", "--others", "--exclude-standard", "-z")
            changed[key] = {n: file_state(branch, n) for n in names}
        except (OSError, ValueError):
            continue
    for claim_data in claims.values():
        key = claim_data["tree"]
        if key not in foreign:
            continue
        if key not in changed:
            claim_data["integration"] = "工作树不可核，保留分工"
            continue
        edits = changed[key]
        owned = {
            n
            for n in edits
            if any(n == a or n.startswith(a + "/") for a in claim_data["area"])
        }
        overlaps = {
            n
            for n in edits
            if any(
                k != key and n in files and files[n] != edits[n]
                for k, files in changed.items()
            )
        }
        claim_data["branchHash"] = digest(encode(edits).encode())
        if overlaps:
            claim_data["overlap"] = sorted(overlaps)
        if owned:
            claim_data["pending"] = sorted(
                n for n in owned if file_state(root, n) != edits[n]
            )
            claim_data["integration"] = (
                "待集成" if claim_data["pending"] else "内容一致，待复验"
            )
        if overlaps:
            claim_data["integration"] = "共同文件内容分歧，先核证"
        if unresolved.intersection(edits):
            claim_data["overlap"] = sorted(unresolved.intersection(edits))
            claim_data["integration"] = "集成冲突未解决，保留分工"


def explicit_file(root, name):
    """Only a named proof or attachment may enter the local evidence directory."""
    if name.startswith(".delivery/evidence/"):
        relative = name.removeprefix(".delivery/evidence/")
        require(Path(relative) != Path("index.json"), "证据定位表不能作为附件")
        return local(private_dir(root, "evidence"), relative)
    return local(root, name)


def receipt_matches(root, name, sha):
    if not sha or not isinstance(name, str):
        return False
    try:
        path = (local(root.parent, name) if name.startswith("work/")
                else explicit_file(root, name))
        return path.is_file() and path.stat().st_size > 0 and digest(path.read_bytes()) == sha
    except (OSError, ValueError):
        return False


def check_summaries(root, c):
    """Display historical observations only while their registered files match."""
    for check in c.get("checks", []):
        row = dict(check)
        sha = row.pop("sha256", None)
        if not receipt_matches(root, row.get("evidence"), sha):
            row["result"] = "回执缺失、不可读或已变化，原结果待核" if sha else "未登记回执摘要，原结果待核"
        yield row


def call_breakdown(root, c, alerts):
    rows = []
    verified = {}
    for call in c.get("calls", []):
        key = (call.get("source"), call.get("sha256"))
        if key not in verified:
            verified[key] = receipt_matches(root, *key)
        if not verified[key]:
            alerts.append("调用拆分缺同版回执，整组待核")
            return []
        rows.append({k: call[k] for k in ("label", "source", "detail", "count")})
    return rows


def scan(root):
    owner = authority(root)
    check_layout(owner)
    if owner != root:
        snapshot = scan(owner)
        snapshot["authority"] = str(owner)
        snapshot["checkout"] = data_key(root)
        snapshot["checkoutChanges"] = working_copy(root, read(owner / CONFIG))
        snapshot["alerts"].append(
            "分支工作树仅供核对，主清单由权威工作树维护，集成前不计交付"
        )
        snapshot["stamp"] = digest(encode(snapshot).encode())[:16]
        return snapshot
    require(local(root, CONFIG).is_file(), "未启用项目接续，按项目原入口工作")
    c = read(local(root, CONFIG))
    base = read(state(root) / "sources.json", {})
    files = anchors(root, c)
    alerts = []
    if not base:
        alerts.append("缺独立基线，范围待核")
    registered = clauses(root, c)
    affected = set()
    for name in sorted(set(base.get("files", {})) | set(source_files(c))):
        if name not in files:
            alerts.append("缺少现行来源 " + name)
        elif files[name] != base.get("files", {}).get(name):
            old = base.get("clauses", {}).get(name, {})
            new = registered.get(name, {})
            if (
                name in c["specs"]
                and name not in c.get("rules", [])
                and name not in c.get("catalogs", {})
                and old.keys() == new.keys()
                and old != new
                and base.get("lines", {}).get(name)
                == line_index(local(root, name).read_text())
            ):
                affected.update(k for k in old if old[k] != new[k])
            else:
                alerts.append("条款变更待核 " + name)
    for name, old in base.get("clauses", {}).items():
        for key, val in old.items():
            if registered.get(name, {}).get(key) != val:
                alerts.append(
                    ("单项变更待核 " if key in affected else "条款变更待核 ")
                    + key
                    + " · "
                    + name
                )
    if base and "body" not in base:
        alerts.append("清单原文尚无范围基线，先核实最新决定及停点")
    private = private_context(root, c, alerts)
    receipts = list(dict.fromkeys([*c.get("receipts", []), *private.get("receipts", [])]))
    refs = references(root, dict(c, receipts=receipts))
    text = refs.get(c["checklist"], "")
    for name in [c["checklist"], *receipts]:
        if name not in refs:
            alerts.append("缺少清单或回执 " + name)
    drift(root, c, base, text, alerts)
    if base.get("focusHash") and base["focusHash"] != digest(
        encode(c.get("focus", [])).encode()
    ):
        alerts.append("绑定变化，先核原生定位与当前决定")
    tasks = tracked(text)
    removed = {
        k
        for k, v in base.get("decisions", {}).items()
        if isinstance(v, dict) and v.get("op") == "cancel"
    }
    for ident in removed.intersection(tasks):
        alerts.append("已撤项回流 " + ident)
        tasks.pop(ident)
    catalog = {}
    retired = c.get("retired", {})
    for key, decision in retired.items():
        require(
            isinstance(decision, str) and decision.strip(),
            "退出范围需要明确决定 " + key,
        )
    removed.update(retired)
    missing = 0
    for row in rows(root, c):
        ident = row["id"]
        if ident in removed:
            continue
        if ident in catalog:
            alerts.append("重复验收编号 " + ident)
        missing += row["next"] == "缺少断言引用"
        catalog[ident] = row
    for name in c["specs"]:
        if name not in files:
            continue
        for n, line in enumerate(local(root, name).read_text().splitlines(), 1):
            if line.startswith("### [D-"):
                ident, sep, title = line[5:].partition("] ")
                require(sep, "条款格式损坏")
                if ident in removed:
                    alerts.append("已撤项回流 " + ident)
                    continue
                if ident in catalog:
                    alerts.append("重复验收编号 " + ident)
                catalog[ident] = {
                    "id": ident,
                    "title": title,
                    "source": f"{name}:{n}",
                    "status": "待核",
                    "next": "缺承接任务",
                }
    for ident, task in tasks.items():
        if ident in removed:
            tasks[ident]["status"] = "已撤销"
            continue
        if not task.get("next") or not task.get("owner"):
            alerts.append(ident + " 责任或下一步缺失")
            task["status"] = "待核"
            task["next"] = "核对活动项责任与停点"
        if render(task) not in text:
            alerts.append("活动项外部修改 " + ident)
            task["status"] = "待核"
            task["next"] = "核对活动项原文和决定"
        if ident not in catalog:
            alerts.append("找不到对应条款 " + ident)
        if ident in catalog:
            task["source"] = catalog[ident]["source"]
        if task["status"] == "已验收":
            ev = local(root, task.get("evidence") or "missing-evidence")
            if (
                not ev.is_file()
                or digest(ev.read_bytes()) != task.get("proof")
                or task.get("revision")
                != revision(root, c, ident, task.get("inputs", []))
            ):
                task["status"] = "待复验"
                alerts.append(ident + " 验收依据或证据变化")
        catalog[ident] = task
    for ident, t in catalog.items():
        if ident not in tasks:
            if ident.startswith("D-"):
                alerts.append("缺承接任务 " + ident)
            elif t["next"] == "待核映射" and ident in text:
                t["next"] = "清单提及，待核结论"
    focus = []
    frozen = base.get("native", {})
    current = native_hash(root, c) if text else {}
    for item in c.get("focus", []):
        if item["id"] in removed:
            continue
        t = dict(item)
        t.pop("ready", None)
        t["status"] = {
            "已完成": "已验收",
            "开发中": "进行中",
            "待开发": "未启动",
            "待验收": "待验",
        }.get(t["status"], t["status"])
        if t["status"] not in STATES:
            alerts.append("未知原生状态 " + t["id"])
            t["status"] = "待核"
        name = t.pop("file", c["checklist"])
        hits = [
            n
            for n, line in enumerate(refs.get(name, "").splitlines(), 1)
            if t["anchor"] in line
        ]
        t.pop("anchor")
        if len(hits) != 1 or current.get(t["id"]) != frozen.get(t["id"]):
            alerts.append("停点需重定位 " + t["id"])
            t = {
                "id": t["id"],
                "title": "原定位变化",
                "status": "待核",
                "next": "先核对现行条款与停点",
            }
        if not t.get("next"):
            alerts.append(t["id"] + " 无下一步")
            t["next"] = "待明确下一步和责任"
        if t["id"] in tasks or any(x["id"] == t["id"] for x in focus):
            alerts.append("重复验收编号 " + t["id"])
            continue
        proof = base.get("proofs", {}).get(t["id"], {})
        t.pop("proof", None)
        t.pop("revision", None)
        if proof.get("binding") == proof_scope(item):
            t.update(proof["facts"])
        if t["status"] == "已验收" and not evidence_ok(root, c, t):
            alerts.append("原生验收缺同版证据 " + t["id"])
            t["status"] = "待复验"
            t["gap"] = "原生验收缺同版证据"
        t["source"] = name + (":" + str(hits[0]) if len(hits) == 1 else "")
        if t["id"] in catalog:
            t["criterion"] = catalog[t["id"]]["title"]
        catalog[t["id"]] = t
        focus.append(t)
    claims = read(shared(root) / "claims.json", {})
    branch_progress(root, claims)
    conflicts = (
        sorted(git_paths(root, "diff", "--name-only", "--diff-filter=U", "-z"))
        if git(root, "rev-parse", "--show-toplevel")
        else []
    )
    if conflicts:
        alerts.append("集成冲突待核 " + "、".join(conflicts))
    by_id = {**catalog, **{t["id"]: t for t in focus}}
    for name in receipts:
        version = (private if name in private.get("receipts", []) else c).get("receiptVersion")
        if name not in refs:
            continue
        try:
            receipt = json.loads(refs[name])
            group = receipt if isinstance(receipt, list) else [receipt]
            require(
                group
                and all(
                    isinstance(r, dict)
                    and all(
                        r.get(k) for k in ("scope", "project", "id", "result", "run")
                    )
                    for r in group
                ),
                "回执字段不全",
            )
        except ValueError:
            alerts.append("缺少清单或回执有效内容 " + name)
            continue
        for row in receipt if isinstance(receipt, list) else [receipt]:
            if row.get("scope") != c["scope"] or row.get("project") != c["project"]:
                continue
            ident = row["id"]
            task = by_id.get(ident)
            if row.get("result") != "failed" or ident in removed:
                continue
            environment = (task or {}).get("environment", c.get("environment"))
            if row.get("environment") != environment:
                if not environment or not row.get("environment"):
                    alerts.append(ident + " 回执环境待核 " + row["run"])
                    if task:
                        task.setdefault("unverifiedRuns", []).append(row["run"])
                continue
            if not task:
                alerts.append(ident + " 失败回执缺对应任务 " + row["run"])
                continue
            if not row.get("version") or row["version"] != task.get("version", version):
                alerts.append(ident + " 回执版本不符，请核对 " + row["run"])
                if not row.get("version") or not task.get("version", version):
                    task.setdefault("unverifiedRuns", []).append(row["run"])
                continue
            if row["run"] in task.get("reviewed", "").split(","):
                continue
            alerts.append(ident + " 有未核失败 " + row["run"])
            task.setdefault("pendingRuns", []).append(
                {
                    "run": row["run"],
                    "source": name,
                    "detail": row.get("detail", "核对失败回执"),
                    "owner": row.get("owner", "待核"),
                }
            )
            if task["status"] != "暂停":
                task["status"] = "失败"
            if task not in focus:
                focus.append(task)
    for task in catalog.values():
        if task.get("unverifiedRuns"):
            task["gap"] = "缺版本或环境，先核对失败回执，不沿用旧通过"
            if task["status"] == "已验收":
                task["status"] = "待复验"
            if task not in focus:
                focus.append(task)
    for task in tasks.values():
        if (
            task["id"] not in removed
            and task["status"] != "已验收"
            and task not in focus
        ):
            focus.append(task)
    if missing:
        alerts.append(f"{missing} 项缺少断言引用，需核实实际测试及断言语义")
    if not catalog:
        alerts.append("没有可核对的有效验收项")
    # A source-level alert alone cannot invalidate unrelated verified outcomes.
    for task in catalog.values():
        if task["status"] == "已验收" and (
            "找不到对应条款 " + task["id"] in alerts
            or "重复验收编号 " + task["id"] in alerts
        ):
            task["status"] = "待核"
            if task not in focus:
                focus.append(task)
    head = git(root, "rev-parse", "--short", "HEAD")
    dirty = bool(git(root, "status", "--porcelain"))
    if any(a.startswith("缺少清单或回执") for a in alerts):
        for task in catalog.values():
            if task["status"] == "已验收":
                task["status"] = "待复验"
    for t in catalog.values():
        t.pop("thread", None)
        t.pop("localEvidence", None)
        thread = private.get("threads", {}).get(t["id"])
        if (thread and thread.get("task") == t["id"] and thread.get("repo") == root.name
                and thread.get("verified") is True and not thread.get("invalid")
                and not thread.get("related") and t.get("title") != "原定位变化"):
            t["thread"] = thread
        if t["status"] == "已归档":
            t["status"] = "待核"
            alerts.append(t["id"] + " 归档须查外部回执")
    for t in catalog.values():
        areas = [v for v in claims.values() if v.get("task", v["id"]) == t["id"]]
        if areas:
            t["assignment"] = [
                {
                    k: v[k]
                    for k in (
                        "owner",
                        "area",
                        "checkpoint",
                        "integration",
                        "pending",
                        "overlap",
                    )
                    if k in v
                }
                for v in areas
            ]
            t["owner"] = " / ".join(dict.fromkeys(v["owner"] for v in areas))
            progress = [v["integration"] for v in areas if v.get("integration")]
            if progress:
                t["gap"] = "；".join(dict.fromkeys(progress))
                if t["status"] in {"未启动", "进行中", "待验", "已验收", "待复验"}:
                    t["status"] = "待集成"
                if t not in focus:
                    focus.append(t)
    selection = base.get("continuation")
    route = None
    if selection:
        try:
            require(
                selection["scope"] == scope_key(root, text, c, files),
                "原文或适用范围变化",
            )
            route = continuation(text, c, selection["quotes"], root)
            key = route["id"]
            prior = catalog.get(key)
            require(
                key not in removed
                and (not prior or prior.get("source") == route["source"]),
                "编号已撤或定位冲突",
            )
            require(
                not prior
                or (
                    prior["status"] not in {"暂停", "阻塞", "已验收"}
                    and not any(prior.get(k) for k in ("layerClosed", "hold", "choice"))
                ),
                "任务已停止或有前置",
            )
            if not prior:
                prior = {"status": "待核", "gap": "原文已定位，交付状态仍待核"}
                catalog[key] = prior
                focus.append(prior)
            prior.update(route)
        except ValueError as exc:
            alerts.append("清单原文接续待核 " + str(exc))
            route = None
    for item in catalog.values():
        item.pop("conflicts", None)
        relevant = affected_conflicts(c, item, conflicts)
        if relevant:
            item["conflicts"] = relevant
    main = resolve_tasks(root, c, list(catalog.values()), focus, alerts)
    for ident in affected.intersection(catalog):
        catalog[ident].update(ready=False, next="先核对本项变更与原验收依据")
        if main == ident:
            main = None
    for item in catalog.values():
        item.pop("resumeReady", None)
        dependency = catalog.get(item.get("resumeAfter"))
        if (
            item["status"] == "暂停"
            and item.get("restore")
            and dependency
            and dependency["status"] == "已验收"
            and dependency.get("ready")
            and item["id"] not in affected
            and not any(
                item.get(k)
                for k in (
                    "hold",
                    "choice",
                    "layerClosed",
                    "pendingRuns",
                    "unverifiedRuns",
                    "conflicts",
                    "recheck",
                    "assignment",
                )
            )
        ):
            item["resumeReady"] = True
            alerts.append(item["id"] + " 可考虑恢复，插单已验收 " + dependency["id"])
    if (
        route
        and route["id"] not in affected
        and not catalog[route["id"]].get("conflicts")
        and not any(a.startswith(SCOPE_ALERTS) for a in alerts)
    ):
        main = route["id"]
        alerts = [a for a in alerts if not a.startswith("多项可继续")]
    if not main and any(a.startswith(SCOPE_ALERTS) for a in alerts):
        for t in focus:
            t["next"] = "先核现行范围、停点与回执，不沿用旧建议"
            for field in ("thread", "basis", "locations", "stop"):
                t.pop(field, None)
    # Local evidence is a locator, never proof of acceptance or a replacement goal.
    for item in focus:
        evidence = private.get("evidence", {}).get(item["id"])
        if isinstance(evidence, str) and evidence and item.get("title") != "原定位变化":
            item["localEvidence"] = evidence
    snapshot = {
        "target": data_key(root),
        "localState": bool(private),
        "repo": root.name,
        "main": main,
        "workHash": working_copy(root, c),
        **({"unmerged": conflicts} if conflicts else {}),
        "corrections": c.get("corrections", []),
        "calls": call_breakdown(root, private if "calls" in private else c, alerts),
        "related": [
            t for t in private.get("related", c.get("related", []))
            if t.get("repo") == root.name and t.get("verified") is True
            and not t.get("task") and t.get("related") is True
        ],
        "project": c["project"],
        "framework": c["framework"],
        "goal": c["goal"],
        "scope": c["scope"],
        "checklist": c["checklist"],
        "specs": c["specs"],
        "rules": c.get("rules", []),
        "limits": c["limits"],
        "focus": focus,
        "alerts": alerts,
        "items": list(catalog.values()),
        "checks": list(check_summaries(root, private if "checks" in private else c)),
        "claims": list(claims.values()),
        "version": (head or "无提交基线") + (" + 本地变动" if dirty else ""),
        "coverage": c.get("coverage", "范围待核"),
        "sources": files,
        "configHash": digest(encode(c).encode()),
        "checklistHash": digest(text.encode()),
        "receipts": {
            k: digest(v.encode()) for k, v in refs.items() if k != c["checklist"]
        },
    }
    snapshot["stamp"] = digest(encode(snapshot).encode())[:16]
    return snapshot


def revision(root, c, ident, tested=()):
    # Human assessment of dependent scope remains necessary.
    inputs = c.get("dependencies", {})
    required = set(inputs.get(ident, inputs.get("*", []))).union(tested)
    hashes = {
        name: digest(local(root, name).read_bytes())
        if local(root, name).is_file()
        else None
        for name in required
    }
    return digest(
        encode(
            [
                c["scope"],
                hashes,
                [git(root, "rev-parse", "HEAD"), working_copy(root, c)]
                if not required
                else None,
                c.get("scopeVersion"),
            ]
            + [x["baseline"] for x in rows(root, c) if x["id"] == ident]
            + [
                line
                for name in c["specs"]
                if local(root, name).is_file()
                for line in local(root, name).read_text().splitlines()
                if line.startswith("### [" + ident + "] ")
            ]
        ).encode()
    )


def project_view(s):
    # Only fields intended for local display. Never embed raw files, logs or absolute paths.
    def clean(x):
        if isinstance(x, list):
            return [clean(v) for v in x]
        if isinstance(x, dict):
            return {
                k: clean(v)
                for k, v in x.items()
                if public(str(k) + "=", limit=None) == str(k) + "="
                and k
                not in {
                    "workHash",
                    "branchHash",
                    "revision",
                    "proof",
                    "token",
                    "tree",
                    "sources",
                    "receipts",
                    "checklistHash",
                    "configHash",
                    "baseline",
                }
            }
        return public(x) if isinstance(x, str) else x

    return clean(s)


def constitution(root, s):
    """Project only explicitly selected sections of registered, verified sources."""
    c = read(local(root, CONFIG))
    require(digest(encode(c).encode()) == s["configHash"], "配置已变化，请重新生成")
    sections = []
    for item in c.get("constitution", []):
        name, heading = item["file"], item["heading"]
        require(
            item.get("kind", "detail") in ("goal", "main", "detail"), "未知宪法分组"
        )
        require(name in s["rules"] + s["specs"], "宪法来源未登记")
        raw = local(root, name).read_bytes()
        require(digest(raw) == s["sources"][name], "宪法来源已变化，请重新生成")
        lines = raw.decode().splitlines()
        starts = [i for i, line in enumerate(lines) if line.strip() == "## " + heading]
        require(len(starts) == 1, "宪法章节缺失或重复 " + heading)
        rows = []
        for n, line in enumerate(lines[starts[0] + 1 :], starts[0] + 2):
            if re.match(r"^#{1,2} ", line):
                break
            if not line.strip() or re.fullmatch(r"\|[ :|-]+\|", line):
                continue
            if line.startswith("   - ") and rows:
                rows[-1]["text"] += "\n" + line.strip()
            else:
                rows.append({"line": n, "text": line.strip()})
        require(rows, "宪法章节为空 " + heading)
        for row in rows:
            row["text"] = public(row["text"], limit=None)
        sections.append(
            {
                "file": public(name),
                "heading": public(heading),
                "rows": rows,
                "kind": item.get("kind", "detail"),
            }
        )
    return sections


def board_data(roots):
    views = []
    for root in roots:
        root = authority(root)
        s = scan(root)
        require(
            s["checklistHash"] != digest(b"")
            and not any(
                x.startswith(
                    (
                        "缺少现行",
                        "缺少清单",
                        "重复验收",
                        "条款变更",
                        "缺独立",
                        "清单原文",
                        "查漏",
                        "绑定变化",
                        "停点需重定位",
                        "找不到对应",
                    )
                )
                for x in s["alerts"]
            ),
            s["project"] + " 缺源或尚未对齐，旧快照已过期。请核对 status",
        )
        import maintenance

        receipts = maintenance.review_archives(sys.modules[__name__], root)
        c = read(root / CONFIG)
        native = [
            {
                "id": public(r["id"]),
                "source": public(r["source"]),
                "kind": r["kind"],
                "excerpt": public(r["text"], limit=750),
            }
            for r in native_entries(local(root, c["checklist"]).read_text(), c)
            if TAG not in r["text"]
        ]
        views.append(
            {
                **project_view(s),
                "archives": receipts,
                "native": native,
                "constitution": constitution(root, s),
            }
        )
    require(len({v["project"] for v in views}) == len(views), "项目重复")
    return views


def board_html(views, at):
    template = Path(__file__).with_name("board.html").read_text()
    return template.replace(
        "__DATA__", encode({"at": at, "projects": views}).replace("<", "\\u003c")
    )


def project_board(roots, out):
    require(len(roots) == 1, "每个项目单独生成看板")
    root = roots[0].resolve()
    require(authority(root) == root and out.absolute() == root / BOARD,
            "仅允许本项目 .delivery/dashboard/index.html")
    check_layout(root)
    return root / BOARD


def publish(roots, out):
    out = project_board(roots, out)
    views = board_data(roots)
    record = out.with_name("snapshot.json")
    with lock(record.parent):
        prior = read(record, {})
        if out.exists():
            require(
                any(
                    marker in out.read_text()
                    for marker in ("delivery-board-v06", "delivery-board-v07")
                ),
                "不覆盖其他文件",
            )
        saved = {}
        for v in views:
            key = v["project"]
            ids = [t["id"] for t in v["items"]]
            passed = [t["id"] for t in v["items"] if t["status"] == "已验收"]
            old = prior.get("projects", {}).get(key)
            msg = "首次快照，范围变化未知"
            if old:
                msg = f"增加 {len(set(ids) - set(old['ids']))} 项 · 移出 {len(set(old['ids']) - set(ids))} 项 · 新增通过 {len(set(passed) - set(old['passed']))} 项"
            v["changes"] = msg
            saved[key] = {"ids": ids, "passed": passed, "changes": msg}
        at = now()
        html = board_html(views, at)
        previous = out.read_text() if out.exists() else None
        atomic(out, html)
        try:
            save(record, {"at": at, "projects": saved})
        except OSError:
            if previous is None:
                out.unlink(missing_ok=True)
            else:
                atomic(out, previous)
            raise
    return [v["stamp"] for v in views]


def verify(roots, out):
    out = project_board(roots, out)
    prior = read(out.with_name("snapshot.json"))
    views = board_data(roots)
    for v in views:
        v["changes"] = prior["projects"][v["project"]]["changes"]
    require(
        out.read_bytes() == board_html(views, prior["at"]).encode(),
        "快照内容或版本不一致",
    )
    return "matched"


def claim(root, cmd, d):
    folder = shared(root)
    path = folder / "claims.json"
    claims = read(path, {})
    key = d["id"]
    if d.get("part"):
        require("::" not in key and re.fullmatch(r"[\w.-]+", d["part"]), "子项标识无效")
        key += "::" + d["part"]
    old = claims.get(key)
    if cmd == "release":
        verify_owner(root, d, claims)
        require(old, "未认领")
        if root != authority(root):
            view = dict(old)
            branch_progress(authority(root), {key: view})
            require(not view.get("overlap"), "集成冲突未解决，保留分工")
            require(
                not view.get("pending")
                and not view.get("integration", "").startswith("工作树")
                or (d.get("decision") and d.get("checkpoint")),
                "尚未集成，保留分工或说明实际处置与停点",
            )
        del claims[key]
    else:
        require(
            d["owner"]
            and isinstance(d["area"], list)
            and d["area"]
            and all(
                isinstance(x, str)
                and x.strip() == x
                and x
                and x != "."
                and str(Path(x)) == x
                and not Path(x).is_absolute()
                and ".." not in Path(x).parts
                for x in d["area"]
            ),
            "需提供会话及写入范围",
        )
        if cmd == "takeover":
            require(
                old
                and d.get("previous") == old["token"]
                and d.get("decision")
                and d.get("checkpoint"),
                "需核实原持有人、现场停点和接管授权",
            )
        else:
            require(not old, "已有执行者，请先核实")
        for other in claims.values():
            require(
                other["id"] == key
                or not (
                    key.startswith(other["id"] + "::")
                    or other["id"].startswith(key + "::")
                ),
                "整项与子项认领冲突",
            )
            if other["id"] != key:
                require(
                    not any(
                        a == b or a.startswith(b + "/") or b.startswith(a + "/")
                        for a in d["area"]
                        for b in other["area"]
                    ),
                    "范围冲突 " + other["id"],
                )
        claims[key] = {
            "id": key,
            "task": d["id"],
            "owner": d["owner"],
            "area": d["area"],
            "tree": data_key(root),
            "at": now(),
            "token": os.urandom(12).hex(),
            "checkpoint": d.get("checkpoint", ""),
        }
    save(path, claims)
    return claims.get(key, {"released": key})


def verify_owner(root, d, claims):
    key = d["id"] + ("::" + d["part"] if d.get("part") else "")
    require(not any(k.startswith(key + "::") for k in claims), "先核实各子项集成状态")
    value = claims.get(key)
    if value or d.get("token"):
        require(
            value
            and value["tree"] == data_key(root)
            and value["token"] == d.get("token"),
            "认领不匹配，先核实",
        )


def change(root, d):
    c = read(root / CONFIG)
    check = local(root, c["checklist"])
    text = check.read_text()
    original = text
    existing = tracked(text)
    spec = local(root, c["specs"][0])
    body = spec.read_text()
    op = d["op"]
    require(
        op
        in {"new", "progress", "change", "cancel", "pause", "resume", "fail", "accept"},
        "未知操作",
    )
    d = dict(d)
    tested = d.pop("inputs", None)
    if tested is not None:
        require(
            (
                op == "accept"
                or (op == "progress" and d.get("status") == "待验" and d.get("oracle"))
            )
            and isinstance(tested, list)
            and tested
            and all(
                isinstance(n, str)
                and n.strip()
                and public(n) == n
                and not any(v in n for v in ("\n", "\r", "<!--", "-->"))
                and n != d.get("evidence")
                and local(root, n).is_file()
                for n in tested
            ),
            "需列出实际被测输入文件，不能以回执代替",
        )
    require(
        all(
            isinstance(v, str) and not any(x in v for x in ["\n", "\r", "<!--", "-->"])
            for v in d.values()
        ),
        "字段须为单行文字",
    )
    base = state(root) / "sources.json"
    decisions = read(base, {}).get("decisions", {})
    if op == "new":
        require(
            d.get("title") and d.get("criterion") and d.get("decision"),
            "缺少明确的目标、验收依据或决定",
        )
        key = "".join(d["title"].split()).casefold()
        if d.get("objective"):
            key += "\0" + d["objective"]
        ident = "D-" + digest(key.encode())[:10]
        if decisions.get(ident, {}).get("op") == "cancel":
            require(
                d.get("reopen") == ident and ident not in existing,
                "已撤项，核实重新提出的决定后用 reopen 指定 " + ident,
            )
        if ident in existing:
            require(
                existing[ident]["title"] == d["title"]
                and existing[ident]["criterion"] == d["criterion"],
                "同一需求，需核对变更",
            )
            return existing[ident]
        d["id"] = ident
    ident = d["id"]
    require(re.fullmatch(r"[\w.-]+", ident), "编号无效")
    require(not d.get("part"), "子项请在独立编号下记录，不能代替整项验收")
    verify_owner(root, d, read(shared(root) / "claims.json", {}))
    prev = existing.get(ident)
    current = scan(root)
    require(d.get("stamp") == current["stamp"], "现场已变化，请重读 status 后对齐")
    if op == "accept":
        require(
            not affected_conflicts(
                c,
                dict(
                    prev or {},
                    id=ident,
                    inputs=tested or (prev or {}).get("inputs", []),
                    evidence=d.get("evidence"),
                ),
                current.get("unmerged", []),
            ),
            "先解决集成冲突",
        )
        require(
            not any(
                a.startswith("单项变更待核 " + ident + " ·") for a in current["alerts"]
            ),
            "先核实本项依据差异",
        )
        require(
            not any(
                a.startswith(
                    (
                        "缺少现行",
                        "清单原文",
                        "条款变更",
                        "缺少清单",
                        "缺独立",
                        "查漏",
                    )
                )
                for a in current["alerts"]
            ),
            "先核实依据差异",
        )
        require(
            not any(
                t.get("pendingRuns") or t.get("unverifiedRuns")
                for t in current["items"]
                if t["id"] == ident
            ),
            "先核实失败回执",
        )
    require(ident not in c.get("retired", {}), "已撤项，请先核实现行范围")
    if prev and decisions.get(ident, {}).get("op") == "cancel":
        raise ValueError("已撤项回流，先核对决定")
    require(prev or op == "new", "原生条款请在项目原位置维护，不另建副本")
    item = dict(prev or {"id": ident, "status": "未启动"})
    if op in {"change", "cancel", "resume", "pause"}:
        require(d.get("decision"), "需要明确决定依据")
    if op == "change":
        item.pop("resumeAfter", None)
        item.pop("inputs", None)
        require(d.get("criterion"), "缺新验收要求")
        if item["status"] != "暂停":
            item["status"] = "待复验"
        else:
            item["recheck"] = "恢复后复验"
    if op == "pause":
        require(d.get("restore"), "缺恢复条件")
        item.pop("resumeAfter", None)
        if d.get("resumeAfter"):
            require(
                d["resumeAfter"] != ident
                and d["resumeAfter"] in existing
                and existing[d["resumeAfter"]]["status"] not in {"已验收", "暂停"}
                and d.get("reason"),
                "需要明确插单、打断原因与恢复条件",
            )
            item["resumeAfter"] = d["resumeAfter"]
        item["status"] = "暂停"
    if op == "resume":
        require(item["status"] == "暂停", "未暂停")
        item.pop("restore", None)
        item.pop("resumeAfter", None)
        item["status"] = "待复验" if item.pop("recheck", None) else "进行中"
    if op in {"progress", "fail", "accept"}:
        require(item["status"] != "暂停", "请先核实恢复条件")
        item["status"] = {"fail": "失败", "accept": "已验收"}.get(
            op, d.get("status", "进行中")
        )
        require(
            item["status"] in STATES
            and (op == "accept" or item["status"] not in {"已验收", "暂停"}),
            "状态无效",
        )
    if op in {"change", "fail", "pause", "resume"} or (
        op == "progress" and d.get("status") != "待验"
    ):
        for k in ("proof", "revision", "oracle"):
            item.pop(k, None)
    if op == "accept":
        inputs = c.get("dependencies", {})
        for name in inputs.get(ident, inputs.get("*", [])):
            require(local(root, name).is_file(), "受影响输入缺失 " + name)
    if op in {"accept", "fail"} or (
        op == "progress" and d.get("status") == "待验" and d.get("oracle")
    ):
        evidence = local(root, d["evidence"])
        require(
            evidence.is_file() and evidence.stat().st_size and d.get("version"),
            "缺少版本或有效证据",
        )
        if op == "accept":
            require(
                d.get("integrated") == "yes" and d.get("oracle"),
                "须核实集成版本与独立依据",
            )
        item["proof"] = digest(evidence.read_bytes())
        if tested:
            item["inputs"] = sorted(set(tested))
        for path in item.get("inputs", []) if op != "fail" else []:
            require(local(root, path).is_file(), "被测文件已缺失 " + path)
        item["revision"] = revision(root, c, ident, item.get("inputs", []))
    allowed = {"next", "owner", "reason", "reviewed", "stop", "result", "gap", "impact"}
    if op in {"change", "new"}:
        allowed.update({"criterion", "title", "objective"})
    if op in {"accept", "fail"} or (
        op == "progress" and d.get("status") == "待验" and d.get("oracle")
    ):
        allowed.update({"evidence", "version", "oracle"})
    if op == "pause":
        allowed.add("restore")
    if op in {"new", "change", "cancel", "resume", "pause"}:
        allowed.add("decision")
    if op == "fail":
        item["failures"] = [
            *item.get("failures", []),
            {
                "evidence": d["evidence"],
                "version": d["version"],
                "reason": d.get("reason", "待核"),
            },
        ]
    item.update({k: v for k, v in d.items() if k in allowed})
    if op == "fail":
        item.pop("oracle", None)
    require(item.get("next") and item.get("owner"), "缺少责任与下一步")
    if prev:
        require(render(prev) in text, "原任务已被外部编辑，请先核实")
        text = text.replace(render(prev), "" if op == "cancel" else render(item))
    else:
        text += "\n" + render(item)
    if op in {"new", "change", "cancel"}:
        before = body

        def clause(x):
            return "### [" + ident + "] " + x["title"] + " · " + x["criterion"] + "\n"

        if prev:
            require(clause(prev) in body, "原要求变化，请先对齐")
            body = body.replace(clause(prev), "" if op == "cancel" else clause(item))
        else:
            require("### [" + ident + "] " not in body, "条款已存在")
            body += "\n" + clause(item)
        frozen = read(base)
        require(
            frozen["files"].get(c["specs"][0]) == digest(spec.read_bytes()),
            "先复核既有条款差异",
        )
        require(spec.read_text() == before, "规范并发修改")
        atomic(spec, body)
    try:
        require(check.read_text() == original, "清单并发修改")
        atomic(check, text)
        if op in {"new", "change", "cancel"}:
            frozen["files"][c["specs"][0]] = digest(body.encode())
            frozen.setdefault("clauses", {})[c["specs"][0]] = clauses(root, c).get(
                c["specs"][0], {}
            )
            frozen.setdefault("decisions", {})[ident] = {
                "op": op,
                "source": d["decision"],
            }
            save(base, frozen)
    except (OSError, ValueError):
        if op in {"new", "change", "cancel"}:
            if check.read_text() == text:
                atomic(check, original)
            if spec.read_text() == body:
                atomic(spec, before)
        raise
    return item if op != "cancel" else {"cancelled": ident}


def handoff(root, d):
    s = scan(root)
    require(d.get("stamp") == s["stamp"], "请先核实现行范围")
    folder = private_dir(root, "handoffs")
    dest = Path(d["out"]) if d.get("out") else folder / dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    out = dest.absolute()
    require(
        out == out.resolve() and (root not in out.parents or out.parent == folder)
        and out != root and not out.exists(),
        "使用 .delivery/handoffs 下的新目录或工作区外新目录",
    )
    require(
        d.get("note") and d["note"] == public(d["note"]), "停点需脱敏且不超过 380 字"
    )
    missing = d.get("missing", [])
    require(
        isinstance(missing, list)
        and all(
            isinstance(x, str) and public(x) == x
            for x in [
                *missing,
                s["project"],
                s["scope"],
                s["version"],
                *d.get("files", []),
            ]
        ),
        "交接字段需脱敏",
    )
    files = {}
    for name in d.get("files", []):
        require(name not in ("ENTRY.md", "manifest.json"), "入口名称冲突")
        path = explicit_file(root, name)
        require(
            path.is_file() and path.suffix in {".md", ".json", ".txt", ".csv"},
            "仅允许明确选定的脱敏证据",
        )
        data = path.read_text()
        require(
            not any(public(line) == "敏感内容已省略" for line in data.splitlines()),
            "证据疑含敏感字段，请先脱敏",
        )
        if path.suffix == ".csv":
            for row in csv.reader(data.splitlines()):
                require(
                    all(
                        public(cell.strip() + "=", limit=None) == cell.strip() + "="
                        for cell in row
                    ),
                    "表格附件需脱敏",
                )
        if path.suffix == ".json":
            require(
                public(encode(json.loads(data)), limit=None)
                == encode(json.loads(data)),
                "结构化附件需脱敏",
            )
        files[name] = data.encode()
    out.mkdir(mode=0o700, parents=True)
    for name, data in files.items():
        dst = explicit_file(out, name)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
    save(
        out / "manifest.json",
        {
            "project": s["project"],
            "scope": s["scope"],
            "stamp": s["stamp"],
            "version": s["version"],
            "files": {k: digest(v) for k, v in files.items()},
            "missing": d.get("missing", []),
        },
    )
    note = public(d["note"])
    command = shlex.join(
        ["python3", str(Path(__file__).resolve()), "receive", "--out", str(out)]
    )
    atomic(
        out / "ENTRY.md",
        f"# {s['project']} · {s['version']}\n\n{note}\n\n从项目根目录读取 AGENTS.md，沿用本机已核实的工具和数据目录。换机先核实路径。未核对前不继承权限或结论。\n\n```bash\n{command}\n```\n",
    )
    manifest = read(out / "manifest.json")
    manifest["files"]["ENTRY.md"] = digest((out / "ENTRY.md").read_bytes())
    save(out / "manifest.json", manifest)
    return {
        "entry": str(out / "ENTRY.md"),
        "prompt": f"请从 {out / 'ENTRY.md'} 接手 {s['project']}，先核实版本、证据、分工和权限，按当前有效目标继续。",
    }


def receive(root, d):
    base = Path(d["out"]).resolve()
    m = read(base / "manifest.json")
    s = scan(root)
    require(m["project"] == s["project"], "交接项目不匹配")
    require(m.get("scope", s["scope"]) == s["scope"], "交接范围不符")
    require(isinstance(m["files"], dict) and "ENTRY.md" in m["files"], "交接缺入口校验")
    missing = list(m["missing"])
    for name, sha in m["files"].items():
        path = explicit_file(base, name)
        if not path.is_file() or digest(path.read_bytes()) != sha:
            missing.append(name)
    return {
        "missing": missing,
        "same": not missing and s["stamp"] == m["stamp"],
        "current": project_view(s)["focus"],
        "alerts": project_view(s)["alerts"],
        "main": s["main"],
        "claims": project_view(s)["claims"],
    }


def dashboard(root, refresh=False, launch=True):
    root = authority(root)
    page = root / BOARD
    check_layout(root)
    if refresh or not page.exists():
        publish([root], page)
    try:
        verify([root], page)
    except (ValueError, KeyError, OSError) as exc:
        raise ValueError("快照过期或损坏，核对后用 delivery dashboard --refresh") from exc
    if launch:
        if shutil.which("wslpath") and shutil.which("explorer.exe"):
            win = subprocess.check_output(["wslpath", "-w", str(page)], text=True).strip()
            subprocess.Popen(["explorer.exe", win])
        elif shutil.which("xdg-open"):
            subprocess.Popen(["xdg-open", str(page)])
        else:
            print("请在浏览器中打开下方文件", file=sys.stderr)
    return str(page)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=[
            "health",
            "migrate",
            "install",
            "dashboard",
            "bind",
            "detach",
            "status",
            "audit",
            "claim",
            "takeover",
            "release",
            "record",
            "align",
            "handoff",
            "receive",
            "publish",
            "verify",
        ],
    )
    parser.add_argument("args", nargs="*")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--out", type=Path)
    parser.add_argument("--id")
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--no-open", action="store_true")
    a = parser.parse_args()
    root = a.root.resolve()
    cmd = a.command
    if cmd == "dashboard":
        return dashboard(root, a.refresh, not a.no_open)
    if cmd == "install":
        require(
            not any(
                (HOME / n).exists()
                and (HOME / n).read_bytes() != Path(__file__).with_name(n).read_bytes()
                for n in ("flow.py", "maintenance.py", "GUIDE.md", "board.html")
            ),
            "安装位置已有不同版本，请选择隔离的 XDG_DATA_HOME",
        )
        launcher = Path(os.getenv("XDG_BIN_HOME") or Path.home() / ".local/bin") / "delivery"
        script = '#!/bin/sh\nexec python3 -B "${XDG_DATA_HOME:-$HOME/.local/share}/codex-delivery/flow.py" "$@"\n'
        require(not launcher.is_symlink() and (not launcher.exists() or launcher.read_text() == script),
                "已有其他 delivery 命令，未覆盖")
        HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
        for name in ("flow.py", "GUIDE.md", "board.html", "maintenance.py"):
            atomic(HOME / name, Path(__file__).with_name(name).read_text())
        atomic(launcher, script)
        launcher.chmod(0o755)
        return str(HOME)
    if cmd in {"publish", "verify"}:
        require(a.out and a.args, "需要项目路径及 --out")
        roots = [Path(p).resolve() for p in a.args]
        if cmd == "publish":
            return publish(roots, a.out)
        return verify(roots, a.out)
    if cmd in {"health", "migrate"}:
        import maintenance

        return maintenance.run(
            sys.modules[__name__],
            root,
            cmd,
            json.loads(a.args[0]) if a.args else json.load(sys.stdin),
        )
    if cmd in {"status", "audit"}:
        view = project_view(scan(root))
        if view.get("localState"):
            view["localGuide"] = (
                "本机定位仅供核实，work/ 从仓库父目录解析。"
                "按编号查 .delivery/evidence/index.json。历史资料按需读取。"
            )
        else:
            view["localGuide"] = "未载入本机资料，不能推定回执齐全或继承其他人的验收。"
        if cmd == "audit":
            owner = authority(root)
            c = read(owner / CONFIG)
            path = local(owner, c["checklist"])
            view["native"] = [
                {
                    "id": r["id"],
                    "section": public(r["section"]),
                    "source": r["source"],
                    "kind": r["kind"],
                    "excerpt": public(r["text"]),
                }
                for r in native_entries(path.read_text() if path.is_file() else "", c)
                if not a.id or r["id"] == a.id
            ]
        if cmd == "status":
            view["catalogSize"] = len(view.pop("items"))
            if not view["main"]:
                owner = authority(root)
                source = local(owner, read(owner / CONFIG)["checklist"])
                if source.is_file():
                    view["scopeReview"] = {
                        "instruction": "先核页首决定和各节适用范围。对比仍可推进的候选，引用决定、未结原项和停止条件。不得按排列顺序或旧分树提示定优先级。",
                        "sections": [
                            {"line": n, "heading": public(line[3:].strip(), limit=90)}
                            for n, line in enumerate(source.read_text().splitlines(), 1)
                            if line.startswith("## ")
                        ],
                    }

        elif a.id:
            if view["main"] != a.id:
                view["main"] = None
            view["claims"] = [
                x for x in view["claims"] if x.get("task", x["id"]) == a.id
            ]
            view["items"] = [x for x in view["items"] if x["id"] == a.id]
            view["focus"] = [x for x in view["focus"] if x["id"] == a.id]
            if not view["items"] and not view["focus"] and not view["native"]:
                view["alerts"].append("未找到指定映射，请核实现行规范")
            view["coverage"] = "仅指定项，项目级提醒另列"
        return view
    if cmd not in ("receive", "claim", "release", "takeover"):
        require(authority(root) == root, "请在权威工作树维护主清单")
    if cmd == "receive":
        if a.out:
            return receive(root, {"out": str(a.out)})
        if a.args and not a.args[0].lstrip().startswith("{"):
            return receive(root, {"out": a.args[0]})
        return receive(root, json.loads(a.args[0]) if a.args else json.load(sys.stdin))
    if cmd == "bind":
        require(not (root / ".codex/delivery.json").exists(), "旧绑定尚未迁移，先备份并核对")
        ensure_ignored(root)
    else:
        check_layout(authority(root))
    with lock(shared(root)):
        if cmd == "detach":
            require((root / CONFIG).is_file(), "未接入")
            entry = local(root, "AGENTS.md")
            text = entry.read_text()
            generated = next((v for v in (ENTRY, LEGACY_ENTRY) if v in text), None)
            if generated:
                atomic(entry, text.replace("\n" + generated + "\n", ""))
            else:
                require(project_entry(text), "入口已变化")
            local(root, CONFIG).unlink()
            return "detached"
        d = json.loads(a.args[0]) if a.args else json.load(sys.stdin)
        if cmd == "bind":
            return bind(root, d)
        require(local(authority(root), CONFIG).is_file(), "权威工作树未接入")
        if cmd in {"claim", "takeover", "release"}:
            return claim(root, cmd, d)
        if cmd == "record":
            return change(root, d)
        if cmd == "align":
            c = read(root / CONFIG)
            base = state(root) / "sources.json"
            require(
                d["decision"] and d["stamp"] == scan(root)["stamp"],
                "需核实现行决定与版本",
            )
            old = read(base, {"files": {}})
            current = anchors(root, c)
            for name in d["files"]:
                if name == c["checklist"]:
                    old.setdefault("decisions", {})[name] = d["decision"]
                    old["native"] = native_hash(root, c)
                    old["focusHash"] = digest(encode(c.get("focus", [])).encode())
                    if "continueFrom" in d:
                        quotes = d["continueFrom"]
                        body = local(root, name).read_text()
                        if quotes is None:
                            old.pop("continuation", None)
                        else:
                            selected = continuation(body, c, quotes, root)
                            require(
                                selected["id"] not in c.get("retired", {}),
                                "已撤项不能继续",
                            )
                            old["continuation"] = {
                                "scope": scope_key(root, body, c, current),
                                "quotes": quotes,
                            }
                    old["body"] = digest(
                        native_body(local(root, name).read_text()).encode()
                    )
                    for item in c.get("focus", []):
                        if item["id"] not in d.get("verified", []):
                            continue
                        require(
                            item.get("oracle")
                            and item.get("version")
                            and item.get("evidence"),
                            "缺验收依据、版本或证据",
                        )
                        ev = local(root, item["evidence"])
                        require(ev.is_file() and ev.stat().st_size, "缺证据")
                        old.setdefault("proofs", {})[item["id"]] = {
                            "binding": proof_scope(item),
                            "facts": {
                                "proof": digest(ev.read_bytes()),
                                "revision": revision(root, c, item["id"]),
                            },
                        }

                    continue
                require(
                    name in current
                    or name in old["files"]
                    and name not in source_files(c),
                    "来源缺失",
                )
                if name in current:
                    old["files"][name] = current[name]
                    if name in c["specs"]:
                        old.setdefault("lines", {})[name] = line_index(
                            local(root, name).read_text()
                        )
                else:
                    old["files"].pop(name)
                old.setdefault("clauses", {})[name] = clauses(root, c).get(name, {})
                old.setdefault("decisions", {})[name] = d["decision"]
            save(base, old)
            return "aligned"
        return handoff(root, d) if cmd == "handoff" else receive(root, d)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=False, indent=2))
    except (ValueError, KeyError, OSError, TypeError, IndexError) as e:
        sys.exit("待核 · " + str(e))
