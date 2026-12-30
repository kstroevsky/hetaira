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


def _imported_roots(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                roots.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                continue
            if node.module:
                roots.add(node.module.split(".", 1)[0])
    return roots


def test_chat_rules_imports_only_the_standard_library() -> None:
    files = _iter_python_files(CHAT_RULES)
    assert files, "chat_rules package is missing"
    offenders: list[str] = []
    for path in files:
        allowed = STDLIB | {"chat_rules"}
        extra = sorted(root for root in _imported_roots(path) if root not in allowed)
        if extra:
            offenders.append(f"{path.relative_to(SRC)}: {extra}")
    assert offenders == []


def test_observatory_does_not_import_community_bot() -> None:
    files = _iter_python_files(OBSERVATORY)
    assert files, "prometheus_observatory package is missing"
    offenders = [
        str(path.relative_to(SRC)) for path in files if "community_bot" in _imported_roots(path)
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
            if root not in COMMUNITY_BOT_ALLOWED | {"community_bot"}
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
