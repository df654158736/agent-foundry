"""Explicit, reviewable document operations. No discovery of business decisions."""

import datetime
import json
import os
import re
from pathlib import Path
from urllib.parse import unquote

TARGET = "docs/CHECKLIST.md"
LINK = re.compile(r"(\]\()([^)#\s]+)([^)]*\))")


def active_files(root):
    ignored = {
        "archive",
        "archives",
        "归档",
        ".git",
        ".delivery",
        "node_modules",
        ".venv",
        "vendor",
        "__pycache__",
    }

    def failed(exc):
        raise exc

    for folder, dirs, files in os.walk(root, onerror=failed):
        dirs[:] = [n for n in dirs if n not in ignored]
        for name in files:
            path = Path(folder) / name
            if not path.is_symlink() and path.is_file():
                yield path


def documents(root, checklist=None):
    for path in active_files(root):
        rel = path.relative_to(root)
        if (
            str(rel) == checklist
            or path.suffix.lower() in {".md", ".mdx", ".rst", ".txt"}
            or (path.suffix == ".toml" and rel.parts[0] in {".codex", ".agents"})
        ):
            yield path


def referenced(root, original, fragment, content, changes=None):
    """Check active guidance and script references. Never edit consumers."""
    changes = changes or {}
    name = original.name + ("#" if fragment else "")
    if fragment:
        remaining = changes[original] if original in changes else original.read_text()
        anchors = {
            re.sub(r"[^\w -]", "", heading.strip().lower()).replace(" ", "-")
            for heading in re.findall(r"(?m)^#{1,6} +(.+)$", remaining)
        }
        anchors.update(re.findall(r"""(?:id|name)=["']([^"']+)["']""", remaining))
        pattern = re.compile(re.escape(name) + r"""([^\s)'"><]*)""")
    for path in active_files(root):
        if path == original or (path in changes and changes[path] is None):
            continue
        if (
            path.suffix.lower()
            not in {
                ".md",
                ".mdx",
                ".rst",
                ".txt",
                ".toml",
                ".py",
                ".js",
                ".mjs",
                ".cjs",
                ".ts",
                ".sh",
                ".bash",
                ".yaml",
                ".yml",
                ".json",
                ".go",
                ".java",
                ".rs",
            }
            and path.name != "Makefile"
        ):
            continue
        data = changes[path].encode() if path in changes else path.read_bytes()
        if content and content.strip() in data:
            return True
        if name.encode() in data and (
            not fragment
            or any(
                unquote(anchor) not in anchors
                for anchor in pattern.findall(data.decode(errors="replace"))
            )
        ):
            return True
    return False


def has_basis(f, root, basis, keepers):
    if (
        not isinstance(basis, dict)
        or not basis.get("file")
        or not basis.get("quote", "").strip()
    ):
        return False
    path = f.local(root, basis["file"])
    keepers.add(path)
    data = path.read_bytes()
    return (
        f.digest(data) == basis.get("sha") and data.count(basis["quote"].encode()) == 1
    )


def findings(f, docs, root):
    groups = {}
    broken = []
    for path, body in docs.items():
        if body.strip():
            groups.setdefault(f.digest(body.encode()), []).append(
                str(path.relative_to(root))
            )
        for link in LINK.finditer(body):
            name = link[2]
            if (
                ":" not in name
                and not name.startswith("/")
                and not (path.parent / name).exists()
            ):
                broken.append(
                    f.public(
                        f"{path.relative_to(root)}:{body.count(chr(10), 0, link.start()) + 1}"
                    )
                )
    return {
        "duplicateCandidates": [sorted(v) for v in groups.values() if len(v) > 1],
        "unresolvedLinks": sorted(set(broken)),
    }


def rewrite(text, src, dest, old, new):
    def replace(m):
        link = m[2]
        if ":" in link or link.startswith("/"):
            return m[0]
        target = Path(os.path.normpath(src.parent / link))
        if target == old:
            target = new
        elif src == dest:
            return m[0]
        return m[1] + os.path.relpath(target, dest.parent) + m[3]

    return LINK.sub(replace, text)


def migration(f, root, c, docs):
    old = f.local(root, c["checklist"])
    new = f.local(root, TARGET)
    if old == new:
        f.require(new.is_file() and TARGET in docs[root / "AGENTS.md"], "切换不完整")
        return {}
    f.require(not new.exists(), "目标已存在，不覆盖")
    body = old.read_text()
    moved = rewrite(body, old, new, old, new)
    f.require(body and rewrite(moved, new, old, new, old) == body, "不能无损重定位原文")
    changes = {new: moved}
    for path, text in docs.items():
        if path == old or (
            path != root / "AGENTS.md"
            and path.relative_to(root).parts[0] not in {"docs", ".codex"}
        ):
            continue
        after = rewrite(text, path, path, old, new)
        if path.suffix == ".toml":
            after = after.replace(c["checklist"], TARGET)
        if path == root / "AGENTS.md" and TARGET not in after:
            after += "\n唯一活动清单 [CHECKLIST](docs/CHECKLIST.md)\n"
        if after != text:
            changes[path] = after
    changes[root / f.CONFIG] = (
        json.dumps(dict(c, checklist=TARGET), ensure_ascii=False, indent=2) + "\n"
    )
    return changes


def plan_health(f, root, c, docs, ops):
    changes = {}
    history = {}
    protected = {
        root / "AGENTS.md",
        root / c["checklist"],
        *(root / n for n in f.source_files(c)),
    }
    keepers = set()
    for op in ops:
        path = f.local(root, op["file"])
        f.require(
            path in docs
            and path not in changes
            and op.get("reason")
            and (
                path == root / "AGENTS.md" or path.relative_to(root).parts[0] == "docs"
            ),
            "只处理唯一明确的研发文档",
        )
        before = docs[path]
        f.require(f.digest(before.encode()) == op["sha"], "文档已变化")
        action = op["action"]
        if action == "correct":
            f.require(
                op["old"]
                and before.count(op["old"]) == 1
                and op["new"].strip()
                and (
                    path not in protected
                    or (
                        before.strip() != op["old"].strip()
                        and "\n" not in op["old"]
                        and "\n" not in op["new"]
                        and f.TAG not in op["old"]
                        and f.TAG not in op["new"]
                        and has_basis(f, root, op.get("basis"), keepers)
                    )
                ),
                "修订范围不唯一",
            )
            changes[path] = before.replace(op["old"], op["new"])
            if path in protected:
                f.require(
                    f.tracked(changes[path]) == f.tracked(before)
                    and all(
                        link[2] in changes[path]
                        for link in LINK.finditer(before)
                        if link[2] == c["checklist"]
                    ),
                    "不得破坏活动任务或主入口",
                )
            continue
        f.require(
            op.get("closed") is True
            and path.suffix == ".md"
            and path != root / c["checklist"],
            "只处理明确已结说明",
        )
        if action == "duplicate":
            keep = f.local(root, op["keep"])
            f.require(
                keep != path
                and keep in docs
                and docs[keep] == before
                and path not in protected,
                "无法证明有相同保留件",
            )
            keepers.add(keep)
            changes[path] = None
        elif action == "archive":
            f.require(path not in protected, "不能移出活动条款")
            part = op.get("fragment")
            if part is not None:
                f.require(
                    part.strip()
                    and before.count(part) == 1
                    and before.replace(part, "").strip(),
                    "片段不唯一或无剩余正文",
                )
                changes[path] = before.replace(part, "")
            else:
                f.require(path not in protected, "不能移出活动入口")
                changes[path] = None
            history[path] = part or before
        else:
            raise ValueError("未知处理动作")
    f.require(not keepers.intersection(changes), "保留件也在变更范围")
    active = {p: t for p, t in {**docs, **changes}.items() if t is not None}
    for path, new in changes.items():
        if new is None or path in history:
            f.require(
                not referenced(
                    root, path, new is not None, history.get(path, "").encode(), changes
                ),
                "仍有活动引用或历史正文",
            )
        if new is None:
            f.require(
                not any(path.name in t for t in [*active.values(), f.encode(c)]),
                "仍有活动引用",
            )
        if path in history:
            f.require(
                not any(history[path].strip() in t for t in active.values()),
                "历史正文仍在活动资料",
            )
    return changes, history


def archive_root(f, root):
    return f.private_dir(root, "archives")


def archive(f, root, history):
    if not history:
        return []
    folder = archive_root(f, root) / datetime.date.today().isoformat()
    f.require(folder == folder.resolve(), "归档目录不可使用链接")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    number = max((int(p.name) for p in folder.iterdir() if p.name.isdecimal()), default=0)
    dest = folder / f"{number + 1:03d}"
    dest.mkdir(mode=0o700)
    receipts = []
    for path, body in history.items():
        rel = str(path.relative_to(root))
        target = dest / rel
        f.atomic(target, body)
        f.require(target.read_bytes() == body.encode(), "外部副本不一致")
        receipts.append(
            {
                "file": rel,
                "location": str(target),
                "sha": f.digest(body.encode()),
                "fragment": body != path.read_text(),
                "checked": f.now(),
            }
        )
    return receipts


def run(f, root, cmd, d):
    f.require(
        root == Path.cwd().resolve() == f.authority(root)
        and f.git(root, "rev-parse", "--show-toplevel") == str(root)
        and d.get("target") == f.data_key(root)
        and d.get("repo") == root.name,
        "目标仓、当前目录或权威工作树不符，请回正确入口",
    )
    c = f.read(f.local(root, f.CONFIG))
    f.require(
        c["project"] == d["project"]
        and c["checklist"] == d["checklist"]
        and f.local(root, c["checklist"]).is_file()
        and f.local(root, "AGENTS.md").is_file()
        and all(f.local(root, n).is_file() for n in f.source_files(c)),
        "绑定或来源不明",
    )
    docs = {p: p.read_text() for p in documents(root, c["checklist"])}
    routes = [root / "AGENTS.md", root / "docs/README.md"]
    bound = root / c["checklist"]
    targets = {
        (path.parent / m[2]).resolve()
        for path in routes
        for m in LINK.finditer(docs.get(path, ""))
        if Path(m[2]).name in {bound.name, "CHECKLIST.md"}
    }
    if not targets and ("`" + c["checklist"] + "`") in docs[root / "AGENTS.md"]:
        targets.add(bound)
    f.require(targets == {bound}, "现行入口与绑定冲突")
    s = f.scan(root)
    f.require(d["stamp"] == s["stamp"], "现场已变化，请重新核对")
    history = {}
    if cmd == "migrate":
        changes = migration(f, root, c, docs)
        if changes:
            for src, body in changes.items():
                if src.suffix != ".md":
                    continue
                origin = bound if src == root / TARGET else src
                old_links = list(LINK.finditer(docs[origin]))
                links = list(LINK.finditer(body))
                for a, b in zip(old_links, links, strict=False):
                    if ":" in a[2]:
                        continue
                    old = (origin.parent / a[2]).resolve()
                    new = (src.parent / b[2]).resolve()
                    f.require(
                        (old == bound and new == root / TARGET) or old == new,
                        "新增断链或错向",
                    )
                f.require(len(links) >= len(old_links), "迁移丢失链接")
    else:
        changes, history = plan_health(f, root, c, docs, d.get("operations", []))
    changes = {p: v for p, v in changes.items() if not p.exists() or p.read_text() != v}
    result = {
        "files": [str(p.relative_to(root)) for p in changes],
        "alerts": s["alerts"],
        "findings": findings(f, docs, root) if cmd == "health" else {},
        "applied": False,
    }
    if not changes or d.get("apply") is not True:
        return result
    f.require(d.get("decision") and d["action"] == cmd, "缺本次明确处理依据")
    original = {p: p.read_text() if p.exists() else None for p in changes}
    written = []
    with f.lock(f.shared(root)):
        f.require(
            f.scan(root)["stamp"] == s["stamp"]
            and docs == {p: p.read_text() for p in documents(root, c["checklist"])},
            "并发修改",
        )
        if cmd == "health":
            f.require(
                plan_health(f, root, c, docs, d.get("operations", []))
                == (changes, history),
                "依据或引用已变更",
            )
        receipts = archive(f, root, history)
        try:
            for path, after in changes.items():
                f.require(
                    (path.read_text() if path.exists() else None) == original[path],
                    "并发修改，已停止",
                )
                if after is None:
                    path.unlink()
                else:
                    f.atomic(path, after)
                written.append(path)
            for path, after in changes.items():
                f.require(
                    (path.read_text() if path.exists() else None) == after,
                    "移除或写入未核实",
                )
            if cmd == "migrate":
                f.require(
                    f.scan(root)["checklist"] == TARGET
                    and (root / c["checklist"]).read_text()
                    == docs[root / c["checklist"]],
                    "原件或绑定变化",
                )
            else:
                f.require(
                    f.scan(root)["checklist"] == c["checklist"], "自查不能切换清单"
                )
            if receipts:
                for r in receipts:
                    r.update(
                        reason=d["decision"],
                        removed=True,
                        checkedDocs=True,
                        target=f.data_key(root),
                        remaining=f.digest((root / r["file"]).read_bytes())
                        if r["fragment"]
                        else None,
                    )
                batch = Path(receipts[0]["location"]).parents[
                    len(Path(receipts[0]["file"]).parts) - 1
                ]
                f.save(batch / "receipt.json", [
                    dict(r, location=str(Path(r["location"]).relative_to(root)))
                    for r in receipts
                ])
                index_archives(f, root)
            return dict(result, applied=True, receipts=receipts)
        except Exception:
            for path in reversed(written):
                if (path.read_text() if path.exists() else None) == changes[path]:
                    if original[path] is None:
                        path.unlink()
                    else:
                        f.atomic(path, original[path])
            raise


def receipt_path(f, root, name):
    # A prior in-repo archive may itself have been moved outside the workspace.
    # Permit that location for receipt checks only, never for active input.
    path = Path(name)
    if path.parent == Path("docs/archive") and path.suffix == ".md":
        folder = root / path.parent
        f.require(folder.resolve() == folder, "归档目录不能是链接")
        return f.local(folder, path.name)
    return f.local(root, name)


def index_archives(f, root):
    """Derived navigation only. Verification always uses the original receipts."""
    base = archive_root(f, root)
    paths = [str(p.relative_to(base)) for p in sorted(base.glob("*/*/receipt.json"))
             if p.resolve() == p and p.is_file()]
    f.save(f.local(base, "index.json"), {"receipts": paths})


def review_archives(f, root):
    """Read receipt metadata only. Hash copies in place; never include archive text."""
    base = archive_root(f, root)
    if not base.is_dir() or base.resolve() != base:
        return []
    rows = []
    for receipt in sorted(base.glob("*/*/receipt.json")):
        if receipt.resolve() != receipt:
            continue
        try:
            records = f.read(receipt)
            for r in records:
                if r.get("target") != f.data_key(root):
                    continue
                original = receipt_path(f, root, r["file"])
                target = receipt_path(f, receipt.parent, r["file"])
                ok = target.is_file() and f.digest(target.read_bytes()) == r["sha"]
                removed = (
                    (
                        original.is_file()
                        and f.digest(original.read_bytes()) == r.get("remaining")
                    )
                    if r["fragment"]
                    else not original.exists()
                )
                ok = ok and removed and r["removed"] and r["checkedDocs"]
                if ok:
                    ok = not referenced(
                        root, original, r["fragment"], target.read_bytes()
                    )
                    if ok and r["fragment"]:
                        ok = target.read_bytes().strip() not in original.read_bytes()
                rows.append(
                    {
                        "file": f.public(r["file"]),
                        "location": f.public(
                            str(target.relative_to(root))
                        ),
                        "checked": f.public(r["checked"]),
                        "fragment": r["fragment"],
                        "status": "已归档" if ok else "待核",
                        "check": "外部内容、移除范围及活动文档已核"
                        if ok
                        else "副本、原位置或活动引用有变化",
                    }
                )
        except (OSError, KeyError, ValueError, TypeError, AttributeError):
            rows.append(
                {
                    "file": "回执待核",
                    "location": f.public(str(receipt)),
                    "checked": f.now()[:10],
                    "status": "待核",
                    "check": "缺件或回执不可读",
                }
            )
    return rows
