"""Project creation and trusted, project-local extension loading."""
import hashlib
import importlib.util
import json
import shutil
import sys
from pathlib import Path

from . import __version__

ROOT = Path(__file__).resolve().parent.parent
CORE = ("foundry", "docs", ".agents", ".codex", "AGENTS.md", "pyproject.toml",
        ".python-version", "uv.lock", ".gitignore")
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc")


def copy_item(source, target):
    if source.is_dir():
        shutil.copytree(source, target, ignore=IGNORE)
    else:
        shutil.copyfile(source, target)


def initialize(target, example=False, *, frontend=False):
    template = ROOT / "templates" / "project"
    if not template.is_dir():
        raise ValueError("请从发行包根目录运行 init")
    target.mkdir(parents=True, exist_ok=False)
    try:
        for name in CORE:
            copy_item(ROOT / name, target / name)
        # Only the framework ships ENTRY.md, AgentGauge and the publishing scripts.
        rules = (ROOT / "AGENTS.md").read_text().split("\n## 业务项目\n", 1)[1]
        (target / "AGENTS.md").write_text("# Agent Foundry · 业务项目\n" + rules)
        manual = (ROOT / "README.md").read_text().split("## 智能体接手与验收手册", 1)[1]
        (target / "docs/quality.md").write_text("# 智能体接手与验收手册" + manual.split("\n## ", 1)[0])
        if frontend:
            copy_item(ROOT / "extensions/web-design-guidelines", target / ".agents/skills/web-design-guidelines")
        for item in template.iterdir():
            copy_item(item, target / item.name)
        if example:
            sample = ROOT / "examples" / "dispatch"
            for item in sample.iterdir():
                if item.is_dir():
                    shutil.copytree(item, target / item.name, dirs_exist_ok=True, ignore=IGNORE)
                else:
                    shutil.copyfile(item, target / item.name)
        (target / "CHECKLIST.md").rename(target / "docs/CHECKLIST.md")
        binding = {"project": target.name, "scope": target.name, "framework": "Agent Foundry",
                   "goal": "按 SPEC.md 核实用户交付与责任边界", "limits": [],
                   "specs": ["SPEC.md"], "rules": ["AGENTS.md", "docs/constitution.md"],
                   "checklist": "docs/CHECKLIST.md"}
        if not example:
            binding["focus"] = [{"id": "AC-001", "anchor": "| AC-001 |", "title": "首个真实场景",
                                 "status": "未启动", "next": "明确目标、授权、SPEC 及首个独立用例"}]
        (target / ".delivery").mkdir()
        (target / ".delivery/project.json").write_text(json.dumps(binding, ensure_ascii=False, indent=2) + "\n")
        manifest = {"version": __version__, "contract": 1, "files": managed_files(target)}
        (target / "foundry-release.json").write_text(json.dumps(manifest, indent=2))
    except BaseException:
        shutil.rmtree(target)
        raise
    return target.resolve()


def extension(path, *, source=None):
    """The developer controls the Python modules in a trusted project."""
    key = "_foundry_" + hashlib.sha256(str(path.resolve()).encode()).hexdigest()[:16]
    spec = importlib.util.spec_from_file_location(key, path, submodule_search_locations=[str(path.parent)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[key] = module
    # Timestamp-based bytecode can survive a same-size rewrite within one second.
    code = compile(path.read_bytes() if source is None else source, str(path), "exec", dont_inherit=True)
    exec(code, module.__dict__)
    return module


def digest_files(root, paths):
    hasher = hashlib.sha256()
    for path in sorted(paths):
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
            relative = path.relative_to(root).as_posix().encode()
            hasher.update(len(relative).to_bytes(4, "big") + relative)
            hasher.update(hashlib.sha256(path.read_bytes()).digest())
    return hasher.hexdigest()


def local_business_digest(root):
    business = root / "business"
    if not business.exists() and not business.is_symlink():
        return None
    if not business.is_dir() or business.is_symlink():
        raise ValueError("本地业务目录无效")
    paths = list(business.rglob("*"))
    if any(path.is_symlink() for path in paths):
        raise ValueError("本地业务目录含未核实的链接")
    return digest_files(root, paths)


def managed_files(root):
    result = {}
    for item in CORE:
        path = root / item
        for file in path.rglob("*") if path.is_dir() else [path]:
            if file.relative_to(root).as_posix() in {"docs/CHECKLIST.md", ".delivery/project.json", ".codex/delivery.json"}:
                continue
            if file.is_file() and "__pycache__" not in file.parts and file.suffix != ".pyc":
                result[file.relative_to(root).as_posix()] = hashlib.sha256(file.read_bytes()).hexdigest()
    return result


def upgrade(source, destination, *, frontend=False):
    """Side-by-side upgrade of the supported single-project layout."""
    source = source.resolve()
    destination = destination.resolve()
    if destination.is_relative_to(source):
        raise ValueError("升级候选必须位于旧项目之外的新目录")
    manifest = json.loads((source / "foundry-release.json").read_text())
    if manifest.get("contract") != 1 or manifest.get("files") != managed_files(source):
        raise ValueError("框架文件已被定制或业务契约版本不兼容，请先审阅差异")
    owned = {"business", "evals", "SPEC.md", "README.md"}
    legacy = (source / "CHECKLIST.md").exists()
    old_binding = source / ".codex/delivery.json"
    if old_binding.exists() or old_binding.is_symlink():
        raise ValueError("升级前请先备份并迁移旧绑定及项目本机资料")
    if (source / ".delivery").is_symlink():
        raise ValueError("项目资料目录不可使用链接")
    if legacy:
        if (source / "docs/CHECKLIST.md").exists() or (source / ".delivery/project.json").exists():
            raise ValueError("存在多份清单或绑定冲突，请核实原入口")
        owned.add("CHECKLIST.md")
    else:
        owned.update({"docs/CHECKLIST.md", ".delivery/project.json"})
    if (source / "archive").exists() or (source / "archive").is_symlink():
        owned.add("archive")
    kept_in_source = {".delivery", ".git", ".runs", ".venv", "__pycache__", ".env", "foundry-release.json"}
    extra = {p.name for p in source.iterdir() if not p.name.startswith(".env.")} - owned - kept_in_source - set(CORE)
    if extra:
        raise ValueError("请先明确这些额外资产的迁移方式：" + ", ".join(sorted(extra)))
    for name in owned:
        path = source / name
        if not path.exists() or any(p.is_symlink() for p in [path, *path.rglob("*")]):
            raise ValueError(f"缺少业务资产或含外部符号链接：{name}")
    # The shared candidate would track this binding without its private ledger.
    if not legacy and json.loads((source / ".delivery/project.json").read_text()).get("mode") == "personal":
        raise ValueError("个人绑定和本机清单需一起迁移。请先备份并核对迁移范围，再在独立副本中升级。")
    has_frontend = ".agents/skills/web-design-guidelines/SKILL.md" in manifest["files"]
    initialize(destination, frontend=frontend or has_frontend)
    try:
        if legacy:
            # Preserve the old authority until an explicit migration.
            (destination / "docs/CHECKLIST.md").unlink()
            (destination / ".delivery/project.json").unlink()
            for name in ("AGENTS.md", ".agents/skills/foundry-iterate/SKILL.md", "docs/quality.md", "docs/operations.md", "docs/review.md", "docs/archive.md"):
                path = destination / name
                path.write_text(path.read_text().replace("docs/CHECKLIST.md", "CHECKLIST.md"))
            release = destination / "foundry-release.json"
            release.write_text(json.dumps(dict(json.loads(release.read_text()), files=managed_files(destination)), indent=2))
        for name in owned:
            path = destination / name
            if path.is_dir():
                shutil.rmtree(path)
            elif path.exists():
                path.unlink()
            copy_item(source / name, path)
    except BaseException:
        shutil.rmtree(destination)
        raise
    return destination
