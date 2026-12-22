"""Restore a trusted, extracted Foundry handoff into a new work directory."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    dest = args.destination.resolve()
    if dest.exists():
        raise SystemExit("目标已存在，选择新目录，保留既有工作。")
    base = Path(__file__).resolve().parent
    manifest = json.loads((base / "manifest.json").read_text(encoding="utf8"))
    for name, expected in manifest["files"].items():
        file = (base / name).resolve()
        if not file.is_relative_to(base) or hashlib.sha256(file.read_bytes()).hexdigest() != expected:
            raise SystemExit(f"校验失败 {name}")
    subprocess.run(["git", "clone", "-b", manifest["branch"], str(base / "source.bundle"), str(dest)], check=True)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=dest, text=True).strip()
    if head != manifest["commit"]:
        raise SystemExit("提交与清单不符")
    subprocess.run(["git", "remote", "remove", "origin"], cwd=dest, check=True)
    local = dest / ".runs/handoff"
    local.mkdir(parents=True)
    for name in manifest["files"]:
        if name.endswith((".md", ".html")):
            target = local / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(base / name, target)
    subprocess.run([sys.executable, "scripts/publish_dashboard.py", "verify"], cwd=dest, check=True)
    print(head, local / "center.html")


if __name__ == "__main__":
    main()
