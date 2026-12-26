"""Offline consumer of Delivery Foundry protocol 1."""
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

HERE = Path(__file__).resolve().parent
FILES = {"flow.py", "maintenance.py", "board.html", "GUIDE.md", "VERSION", "router.py", "install.py"}


def unpack(folder):
    pin = json.loads((HERE / "core.lock.json").read_text())
    data = (HERE / "core.zip").read_bytes()
    if (pin["source"] != "https://github.com/df654158736/delivery-foundry"
            or pin["protocol"] != 1 or hashlib.sha256(data).hexdigest() != pin["sha256"]):
        raise ValueError("公共包来源、协议或摘要不符")
    with ZipFile(BytesIO(data)) as archive:
        if sorted(archive.namelist()) != sorted(FILES) or archive.read("VERSION").decode().strip() != pin["version"]:
            raise ValueError("公共包文件或版本不符")
        for name in FILES:
            (folder / name).write_bytes(archive.read(name))
    return pin


def main(args):
    if args[:1] in (["install"], ["rollback"], ["check"]):
        with TemporaryDirectory() as tmp:
            pin = unpack(Path(tmp))
            if args == ["check"]:
                print(json.dumps(pin))
                return 0
            return subprocess.call([sys.executable, "-EB", str(Path(tmp) / "install.py"), "agent", *args])
    home = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share")
    if any(arg.split("=")[0] == "--framework" for arg in args):
        raise ValueError("本入口仅用于 Agent Foundry")
    return subprocess.call([sys.executable, "-IB", str(home / "codex-delivery/flow.py"),
                            "--framework", "agent", *args])


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (ValueError, KeyError, TypeError, OSError, BadZipFile) as exc:
        sys.exit(str(exc))
