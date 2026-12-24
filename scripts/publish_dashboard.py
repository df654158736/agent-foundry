"""Publish the Foundry preview only on an explicit update or outgoing handoff."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
from datetime import datetime
from urllib.request import build_opener, ProxyHandler
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".runs" / "handoff"
CENTER = LOCAL / "center.html"
ENTRY = LOCAL / "ENTRY.md"
MARK = "function liveView(){"
STATES = {"passed", "failed", "stale", "blocked", "missing", "unfinished", "disabled"}


def collect():
    url = os.environ.get("FOUNDRY_REPORT_STATUS_URL")
    if not url:
        raise SystemExit("接收端尚未配置可信回执源 FOUNDRY_REPORT_STATUS_URL，保留已接收快照")
    with build_opener(ProxyHandler({})).open(url, timeout=32) as reply:
        return json.load(reply)


def snapshot(source, checklist):
    table = checklist.split("|编号 · 项目 · 状态 · 责任 · 工作组|关联|关闭条件|\n|---|---|---|\n")
    if len(table) != 2:
        raise ValueError("清单表头异常")
    rows = [line.strip("|").split("|") for line in table[1].split("\n\n")[0].splitlines()]
    if not rows or rows != source.get("tasks") or source.get("projectName") != "Assistant 问数":
        raise ValueError("来源或清单不一致")
    ids = set()
    for meta, refs, goal in rows:
        parts = meta.split(" · ")
        if (len(parts) != 5 or not parts[0].isdigit() or parts[0] in ids
                or not all(s.strip() for s in [*parts, refs, goal])):
            raise ValueError("清单缺项或编号重复")
        ids.add(parts[0])
    scopes = [{"scope": s["scope"], "state": s["state"],
               "receipt": hashlib.sha256(json.dumps(
                   [s.get(k) for k in ("version", "started", "changed", "counts")],
                   sort_keys=True).encode()).hexdigest()[:16]} for s in source["scopes"]]
    if (not scopes or source["state"] not in STATES or len({s["scope"] for s in scopes}) != len(scopes)
            or any(not s["scope"] or s["state"] not in STATES for s in scopes)
            or (source["state"] == "passed" and any(s["state"] != "passed" for s in scopes))):
        raise ValueError("回执缺失或冲突")
    return dict(tasks=rows, projectName=source["projectName"], scopes=scopes, state=source["state"])


def render(old, template, data):
    prefix, marker, _ = old.partition(MARK)
    if not marker or prefix.count("marks.push('activity')") != 1:
        raise ValueError("未识别历史页面")
    prefix = prefix.replace("实时校验", "校验快照").replace("实时复查与原始回执", "另查实时回执")
    prefix = prefix.replace('<a href="/legacy" target="_blank">另查实时回执 ↗</a>', '<a href="#7">查看校验快照</a>')
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False).replace("<", r"\u003c")
    return prefix + MARK + """
 const box=document.createElement('section')
 for(const line of [published.asOf+' · '+published.projectName, ...published.scopes.map(s=>
   s.scope+' · '+({passed:'通过',failed:'失败',stale:'已过期',missing:'缺失',blocked:'阻塞',unfinished:'未完成',disabled:'未启用'})[s.state])]){
   const row=document.createElement('p')
   row.textContent=line
   box.append(row)
 }
 return box.outerHTML
}
const published=""" + encoded + "\n</script>\n" + template.split("<body>\n", 1)[1]


def replace(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
            tmp.chmod(path.stat().st_mode & 0o777)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def audit(candidate):
    subprocess.run(["node", str(ROOT / "scripts/check_dashboard.cjs"), candidate.as_uri()],
                   check=True, timeout=90)


def verify(center=CENTER, entry=ENTRY):
    text = entry.read_text()
    body, marker, tail = text.rpartition("\n<!-- foundry-handoff ")
    if not marker or not tail.endswith(" -->\n"):
        return "untracked"
    version, _, digest = tail[:-5].partition(" ")
    if hashlib.sha256(body.encode()).hexdigest() != digest:
        return "entry_changed"
    page = center.read_text()
    if "\nconst published=" not in page:
        return "unpublished"
    data = json.loads(page.split("\nconst published=", 1)[1].split("\n</script>", 1)[0])
    return "matched" if data.get("version") == version else "different_version"


def publish(mode, draft=None, *, center=CENTER, entry=ENTRY, root=ROOT, read=collect, check=audit):
    if mode not in ("manual", "handoff") or (mode == "handoff") != (draft is not None):
        raise ValueError("仅支持主动更新或携带交接草稿的交出")
    with center.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        old = center.read_bytes()
        document = draft.read_text() if draft else ""
        if draft and (draft.resolve() == entry.resolve() or "Agent Foundry" not in document
                      or document.count("{{dashboard_snapshot}}") != 1):
            raise ValueError("交接草稿须保留唯一快照占位符")
        original = entry.read_bytes() if draft else None
        binding = root / ".delivery/project.json"
        if binding.is_file():
            checklist = root / json.loads(binding.read_text())["checklist"]
            if checklist.resolve() != checklist or root not in checklist.parents:
                raise ValueError("请核实业务清单绑定")
        else:
            checklist = root / ("CHECKLIST.md" if (root / "CHECKLIST.md").exists() else ".runs/handoff/CHECKLIST.md")
        template = root / "scripts/quality_home.html"
        text, html = checklist.read_text(), template.read_text()
        data = snapshot(read(), text)
        version = hashlib.sha256(render(old.decode(), html, data).encode()).hexdigest()[:16]
        data.update(version=version, asOf=datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M 北京时间"))
        if ('const published={"tasks":' in old.decode() and f'"version": "{version}"' in old.decode()):
            previous = json.loads(old.decode().split("\nconst published=", 1)[1].split("\n</script>", 1)[0])
            data["asOf"] = previous["asOf"]
        result = render(old.decode(), html, data).encode()
        with tempfile.TemporaryDirectory() as folder:
            candidate = Path(folder) / "center.html"
            candidate.write_bytes(result)
            check(candidate)
        if (text != checklist.read_text() or html != template.read_text() or old != center.read_bytes()
                or draft and (document != draft.read_text() or original != entry.read_bytes())):
            raise RuntimeError("发布期间输入改变，请重试")
        if result != old:
            replace(center, result)
        if draft:
            try:
                body = document.replace("{{dashboard_snapshot}}", version)
                digest = hashlib.sha256(body.encode()).hexdigest()
                updated = (body + f"\n<!-- foundry-handoff {version} {digest} -->\n").encode()
                if original != updated:
                    replace(entry, updated)
            except Exception:
                if result != old:
                    replace(center, old)
                raise
        return {"version": version, "changed": result != old, "trigger": mode, "state": data["state"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="mode", required=True)
    commands.add_parser("verify")
    commands.add_parser("manual")
    commands.add_parser("handoff").add_argument("draft", type=Path)
    args = parser.parse_args()
    if args.mode == "verify":
        state = verify()
        print(state)
        raise SystemExit(0 if state == "matched" else 1)
    print(json.dumps(publish(args.mode, getattr(args, "draft", None))))
