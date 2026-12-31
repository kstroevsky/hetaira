"""SAFE-02: package import boundaries for chat_rules, community_bot and the observatory."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
CHAT_RULES = SRC / "chat_rules"
COMMUNITY_BOT = SRC / "community_bot"
OBSERVATORY = SRC / "prometheus_observatory"

STDLIB = set(sys.stdlib_module_names) | {"__future__"}
COMMUNITY_BOT_ALLOWED = STDLIB | {"httpx", "pydantic", "pydantic_settings", "chat_rules"}


def _iter_python_files(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(path for path in root.rglob("*.py") if path.is_file())


def _package_parts(path: Path, src_root: Path) -> list[str]:
    relative = path.resolve().relative_to(src_root.resolve())
    parts = list(relative.parts)
    return parts[:-1]


def _resolve_from(path: Path, node: ast.ImportFrom, src_root: Path) -> str:
    if not node.level:
        return (node.module or "").split(".", 1)[0]
    package = _package_parts(path, src_root)
    climb = node.level - 1
    if climb > len(package):
        return "<outside>"
    base = package[: len(package) - climb]
    resolved = [*base, *node.module.split(".")] if node.module else list(base)
    return resolved[0] if resolved else "<outside>"


def _imported_roots(path: Path, src_root: Path = SRC) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                roots.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom):
            root = _resolve_from(path, node, src_root)
            if root:
                roots.add(root)
    return roots


def test_relative_import_outside_the_package_is_a_violation(tmp_path: Path) -> None:
    package = tmp_path / "community_bot"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    leak = package / "leak.py"
    leak.write_text("from ..prometheus_observatory.api import router\n", encoding="utf-8")
    roots = _imported_roots(leak, src_root=tmp_path)
    assert "prometheus_observatory" in roots
    observatory = tmp_path / "prometheus_observatory"
    nested = observatory / "mcp_observatory"
    nested.mkdir(parents=True)
    (observatory / "__init__.py").write_text("", encoding="utf-8")
    (nested / "__init__.py").write_text("", encoding="utf-8")
    top = observatory / "api.py"
    top.write_text("from ..community_bot import handlers\n", encoding="utf-8")
    assert "community_bot" in _imported_roots(top, src_root=tmp_path)
    inner = nested / "server.py"
    inner.write_text("from ...community_bot import handlers\n", encoding="utf-8")
    assert "community_bot" in _imported_roots(inner, src_root=tmp_path)
    stay = package / "stay.py"
    stay.write_text("from .handlers import Bot\n", encoding="utf-8")
    assert _imported_roots(stay, src_root=tmp_path) == {"community_bot"}


def test_chat_rules_imports_only_the_standard_library() -> None:
    files = _iter_python_files(CHAT_RULES)
    assert files, "chat_rules package is missing"
    offenders: list[str] = []
    for path in files:
        allowed = STDLIB | {"chat_rules"}
        extra = sorted(
            root for root in _imported_roots(path) if root not in allowed or root == "<outside>"
        )
        if extra:
            offenders.append(f"{path.relative_to(SRC)}: {extra}")
    assert offenders == []


def test_observatory_does_not_import_community_bot() -> None:
    files = _iter_python_files(OBSERVATORY)
    assert files, "prometheus_observatory package is missing"
    offenders = [
        str(path.relative_to(SRC))
        for path in files
        if {"community_bot", "<outside>"} & _imported_roots(path)
    ]
    assert offenders == []


def test_community_bot_imports_stay_inside_the_allowed_set() -> None:
    if not COMMUNITY_BOT.is_dir():
        return
    files = _iter_python_files(COMMUNITY_BOT)
    assert files, "community_bot exists but has no Python modules"
    offenders: list[str] = []
    for path in files:
        extra = sorted(
            root
            for root in _imported_roots(path)
            if root not in COMMUNITY_BOT_ALLOWED | {"community_bot"} or root == "<outside>"
        )
        if extra:
            offenders.append(f"{path.relative_to(SRC)}: {extra}")
    assert offenders == []


def test_community_bot_modules_do_not_load_the_observatory() -> None:
    if not COMMUNITY_BOT.is_dir():
        return
    modules = [
        "community_bot" if path.name == "__init__.py" else f"community_bot.{path.stem}"
        for path in _iter_python_files(COMMUNITY_BOT)
        if path.name != "__main__.py"
    ]
    if (COMMUNITY_BOT / "__main__.py").is_file():
        modules.append("community_bot.__main__")
    assert modules
    script = (
        "import importlib, sys\n"
        f"mods = {modules!r}\n"
        "for name in mods:\n"
        "    importlib.import_module(name)\n"
        "loaded = [m for m in sys.modules if m == 'prometheus_observatory' "
        "or m.startswith('prometheus_observatory.')]\n"
        "raise SystemExit(0 if not loaded else 1)\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        check=False,
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": str(SRC)},
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
