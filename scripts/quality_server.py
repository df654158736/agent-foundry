"""Read-only viewer with optional private-network access."""
import argparse
import csv
import json
import os
from ipaddress import IPv4Address, IPv4Network
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def task_rows(path):
    return [s.strip("|").split("|") for s in path.read_text(encoding="utf8").splitlines()
            if s.startswith("|") and s[1:2].isdigit() and s.count("|") == 4]


def read_status(args, *, cwd=None, env=None):
    try:
        proc = subprocess.run(args.command, capture_output=True, text=True, timeout=25,
                              cwd=cwd, env=env)
        data = json.loads(proc.stdout)
        if data.get("action") != "resume" or (proc.returncode and data.get("state") == "passed"):
            raise ValueError("复查结果与退出码不一致")
        return data
    except (ValueError, OSError, AttributeError, subprocess.TimeoutExpired) as error:
        return {"state": "blocked", "error": str(error)}


def project_status(entry):
    from types import SimpleNamespace
    name, path, python = entry
    profile = Path(path).resolve()
    try:
        root = Path(json.loads(profile.read_bytes())["project"])
        if not root.is_absolute():
            raise ValueError("absolute project path required")
        command = [str(Path(python).absolute()), "-m", "foundry", "quality", "resume"]
        result = read_status(SimpleNamespace(command=command), cwd=root,
                             env=dict(os.environ, FOUNDRY_PYTEST_PROFILE=str(profile)))
    except (ValueError, KeyError, OSError, TypeError):
        result = {"state": "blocked"}
    fields = ("scope", "state", "reason", "version", "started", "seconds", "recorded",
              "expected", "counts", "changed", "comparison", "history_count")
    scopes = [{k: row[k] for k in fields if k in row}
              for row in result.get("scopes", [result])]
    return dict(projectName=name, state=result["state"], scopes=scopes)


class Handler(BaseHTTPRequestHandler):
    timeout = 15

    def do_GET(self):
        if self.headers.get("Host") not in self.server.hosts:
            return self.send_error(403)
        if not any(IPv4Address(self.client_address[0]) in net for net in self.server.networks):
            return self.send_error(403)
        args = self.server.args
        if self.path == "/tasks" and args.tasks:
            try:
                body = json.dumps({"tasks": task_rows(args.tasks), "projectName": args.name}).encode()
            except (OSError, UnicodeError):
                return self.send_error(503)
            kind = "application/json"
        elif self.path == "/" and args.tasks and not args.prototype:
            body = Path(__file__).with_name("quality_home.html").read_bytes()
            kind = "text/html"
        elif self.path == "/live" or (self.path == "/" and not args.command and not args.prototype):
            body = Path(__file__).with_name("quality_live.html").read_bytes()
            kind = "text/html"
        elif self.path == "/projects":
            body = json.dumps([p[0] for p in args.project]).encode()
            kind = "application/json"
        elif self.path.startswith("/projects/"):
            index = self.path.removeprefix("/projects/")
            if index not in {str(i) for i in range(len(args.project))}:
                return self.send_error(404)
            body = json.dumps(project_status(args.project[int(index)])).encode()
            kind = "application/json"
        elif self.path == "/" and args.prototype:
            body = args.prototype.read_bytes()
            kind = "text/html"
        elif self.path in ("/", "/legacy"):
            body = Path(__file__).with_name("quality_server.html").read_bytes()
            kind = "text/html"
        elif self.path == "/status" and args.command:
            data = read_status(args)
            data["projectName"] = args.name
            data["release"] = args.release
            if args.tasks:
                data["tasks"] = task_rows(args.tasks)
            if args.behaviors:
                with args.behaviors.open(encoding="utf8") as f:
                    data["gaps"] = [r for r in csv.DictReader(f) if r["已核断言"] == "-"]
            reports = {}
            for i, row in enumerate(data.get("scopes", [data])):
                if row.get("evidence"):
                    file = Path(row["evidence"]) / "report.json"
                    if file.is_file() and not file.is_symlink():
                        reports[f"/report/{i}"] = file
            self.server.reports = reports
            body = json.dumps(data, ensure_ascii=False, indent=2).encode()
            kind = "application/json"
        elif (file := self.server.reports.get(self.path)) is not None:
            if not file.is_file() or file.is_symlink():
                return self.send_error(404)
            body = file.read_bytes()
            kind = "application/json"
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--bind", type=IPv4Address, default="127.0.0.1")
    parser.add_argument("--forwarded-host", type=IPv4Address)
    parser.add_argument("--forwarded-port", type=int)
    parser.add_argument("--allow", type=IPv4Network, action="append", default=[])
    parser.add_argument("--name", default="本地项目")
    parser.add_argument("--release", default="")
    parser.add_argument("--project", action="append", nargs=3, default=[],
                        metavar=("NAME", "PROFILE", "PYTHON"))
    parser.add_argument("--tasks", type=Path)
    parser.add_argument("--prototype", type=Path, help="Optional read-only overview at /, original viewer at /legacy")
    parser.add_argument("--behaviors", type=Path)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.command[:1] == ["--"]:
        args.command.pop(0)
    if len(set(p[0] for p in args.project)) != len(args.project):
        parser.error("duplicate project name")
    if (not args.command and not args.project) or (args.command and args.command[-1] not in ("resume", "--resume")):
        parser.error("provide a trusted resume command after --")
    with ThreadingHTTPServer((str(args.bind), args.port), Handler) as server:
        server.hosts = {f"{args.bind}:{server.server_port}", f"localhost:{server.server_port}"}
        if args.forwarded_host:
            server.hosts.add(f"{args.forwarded_host}:{args.forwarded_port or server.server_port}")
        server.networks = [IPv4Network("127.0.0.0/8"), *args.allow]
        server.reports = {}
        server.args = args
        print(f"http://{args.bind}:{server.server_port}", flush=True)
        server.serve_forever()
