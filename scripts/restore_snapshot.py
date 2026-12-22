"""Restore optional private data alongside a GitHub checkout, never over it."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

if __package__:
    from .publish_dashboard import verify
else:
    from publish_dashboard import verify


LEGACY_SHA256 = "c89ffde7c4f56c3c6b046580ee04cc5b7e63933f5c943b7913b62f8a2478fc12"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", help="Trusted scp source or local archive")
    parser.add_argument("--port", type=int, help="SSH port for scp")
    parser.add_argument("--sha256", default=LEGACY_SHA256, help="Trusted archive digest from sender")
    args = parser.parse_args()
    if args.port is not None and not 1 <= args.port <= 65535:
        parser.error("invalid SSH port")
    if len(args.sha256) != 64 or any(c not in "0123456789abcdef" for c in args.sha256.lower()):
        parser.error("invalid SHA-256")
    root = Path(__file__).resolve().parents[1]
    target = root / ".runs/handoff"
    if target.exists():
        raise SystemExit("Existing handoff preserved. Run publish_dashboard.py verify.")
    target.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as work:
        archive = Path(work) / "snapshot.zip"
        if Path(args.source).is_file():
            shutil.copyfile(args.source, archive)
        else:
            options = ["-P", str(args.port)] if args.port else []
            subprocess.run(["scp", *options, "--", args.source, str(archive)], check=True)
        with archive.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != args.sha256.lower():
            raise SystemExit("Unexpected archive. Check the source and release.")
        content = Path(work) / "snapshot"
        with zipfile.ZipFile(archive) as source:
            source.extractall(content)
        if not all((content / name).is_file() for name in ("ENTRY.md", "center.html", "CHECKLIST.md", "SPEC.md")):
            raise SystemExit("Incomplete snapshot. Existing checkout preserved.")
        if verify(content / "center.html", content / "ENTRY.md") != "matched":
            raise SystemExit("Dashboard and handoff do not match.")
        content.rename(target)
    print("matched")


if __name__ == "__main__":
    main()
