"""Restore optional private data alongside a GitHub checkout, never over it."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", help="Trusted scp source or local archive")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    target = root / ".runs/handoff"
    if target.exists():
        raise SystemExit("Existing handoff preserved. Run publish_dashboard.py verify.")
    target.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as work:
        archive = Path(work) / "snapshot.zip"
        subprocess.run(["scp", "--", args.source, str(archive)], check=True)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        if digest != "c89ffde7c4f56c3c6b046580ee04cc5b7e63933f5c943b7913b62f8a2478fc12":
            raise SystemExit("Unexpected archive. Check the source and release.")
        content = Path(work) / "snapshot"
        with zipfile.ZipFile(archive) as source:
            source.extractall(content)
        content.rename(target)
    subprocess.run([sys.executable, "scripts/publish_dashboard.py", "verify"], cwd=root, check=True)


if __name__ == "__main__":
    main()
