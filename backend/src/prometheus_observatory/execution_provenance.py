from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import platform
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session

from .models import (
    AnalysisExecutionAttempt,
    AnalysisRun,
    ExecutionEnvironmentManifest,
    new_id,
    now_utc,
)

TERMINAL_STATUSES = {"completed", "failed", "cancelled"}
MODEL_RUNTIME_PACKAGES = (
    "torch",
    "transformers",
    "sentence-transformers",
    "onnxruntime",
    "llama-cpp-python",
)
NUMERIC_PACKAGES = ("numpy", "scipy", "scikit-learn", "igraph")
THREAD_ENVIRONMENT_KEYS = (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
)


def synchronize_execution_provenance(session: Session) -> None:
    new_runs = [item for item in session.new if isinstance(item, AnalysisRun)]
    for run in new_runs:
        if run.status != "pending":
            _start_attempt(session, run, status=run.status)

    for item in list(session.dirty):
        if not isinstance(item, AnalysisRun) or item in new_runs:
            continue
        history = inspect(item).attrs.status.history
        if not history.has_changes():
            continue
        previous = history.deleted[0] if history.deleted else None
        if item.status == "running" and previous != "running":
            _start_attempt(session, item, status="running")
        elif item.status in TERMINAL_STATUSES and previous != item.status:
            _finish_attempt(session, item, status=item.status)


class ExecutionProvenanceService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def capture_manifest(
        self,
        *,
        deterministic_expected: bool,
        determinism_notes: str,
        environment_override: dict[str, Any] | None = None,
    ) -> ExecutionEnvironmentManifest:
        environment = dict(environment_override or _base_environment())
        environment["deterministic_expected"] = deterministic_expected
        environment["determinism_notes"] = determinism_notes
        content_hash = _hash(environment)
        pending = next(
            (
                manifest
                for manifest in self.session.new
                if isinstance(manifest, ExecutionEnvironmentManifest)
                and manifest.content_hash == content_hash
            ),
            None,
        )
        if pending is not None:
            return pending
        existing = self.session.scalar(
            select(ExecutionEnvironmentManifest).where(
                ExecutionEnvironmentManifest.content_hash == content_hash
            )
        )
        if existing is not None:
            return existing
        manifest = ExecutionEnvironmentManifest(
            id=new_id(),
            git_commit=environment.get("git_commit"),
            uncommitted_changes_hash=environment.get("uncommitted_changes_hash"),
            dependency_lock_hash=environment.get("dependency_lock_hash"),
            dependency_inventory_hash=environment["dependency_inventory_hash"],
            dependency_inventory=environment["dependency_inventory"],
            python_version=environment["python_version"],
            os=environment["os"],
            architecture=environment["architecture"],
            numeric_backend=environment["numeric_backend"],
            thread_configuration=environment["thread_configuration"],
            hardware=environment["hardware"],
            model_runtime_versions=environment["model_runtime_versions"],
            deterministic_expected=deterministic_expected,
            determinism_notes=determinism_notes,
            missing_provenance=environment.get("missing_provenance", {}),
            content_hash=content_hash,
        )
        self.session.add(manifest)
        return manifest

    def start_attempt(
        self,
        run: AnalysisRun,
        *,
        status: str = "running",
        environment_override: dict[str, Any] | None = None,
    ) -> AnalysisExecutionAttempt:
        return _start_attempt(
            self.session,
            run,
            status=status,
            environment_override=environment_override,
        )

    def attempts(self, run_id: str) -> list[dict[str, Any]]:
        if self.session.get(AnalysisRun, run_id) is None:
            raise LookupError("analysis run not found")
        attempts = list(
            self.session.scalars(
                select(AnalysisExecutionAttempt)
                .where(AnalysisExecutionAttempt.run_id == run_id)
                .order_by(AnalysisExecutionAttempt.attempt_number)
            )
        )
        return [self._attempt_payload(attempt) for attempt in attempts]

    def producing_execution(self, run_id: str) -> dict[str, Any] | None:
        attempt = self.session.scalar(
            select(AnalysisExecutionAttempt)
            .where(
                AnalysisExecutionAttempt.run_id == run_id,
                AnalysisExecutionAttempt.status == "completed",
            )
            .order_by(AnalysisExecutionAttempt.attempt_number.desc())
        )
        if attempt is None:
            attempt = self.session.scalar(
                select(AnalysisExecutionAttempt)
                .where(AnalysisExecutionAttempt.run_id == run_id)
                .order_by(AnalysisExecutionAttempt.attempt_number.desc())
            )
        return self._attempt_payload(attempt) if attempt is not None else None

    def _attempt_payload(self, attempt: AnalysisExecutionAttempt) -> dict[str, Any]:
        manifest = self.session.get(
            ExecutionEnvironmentManifest, attempt.environment_manifest_id
        )
        if manifest is None:
            raise LookupError("execution environment manifest not found")
        return {
            "attempt_id": attempt.id,
            "attempt_number": attempt.attempt_number,
            "status": attempt.status,
            "started_at": attempt.started_at,
            "completed_at": attempt.completed_at,
            "environment_policy": attempt.environment_policy,
            "environment": {
                "id": manifest.id,
                "content_hash": manifest.content_hash,
                "git_commit": manifest.git_commit,
                "uncommitted_changes_hash": manifest.uncommitted_changes_hash,
                "dependency_lock_hash": manifest.dependency_lock_hash,
                "dependency_inventory_hash": manifest.dependency_inventory_hash,
                "dependency_inventory": manifest.dependency_inventory,
                "python_version": manifest.python_version,
                "os": manifest.os,
                "architecture": manifest.architecture,
                "numeric_backend": manifest.numeric_backend,
                "thread_configuration": manifest.thread_configuration,
                "hardware": manifest.hardware,
                "model_runtime_versions": manifest.model_runtime_versions,
                "deterministic_expected": manifest.deterministic_expected,
                "determinism_notes": manifest.determinism_notes,
                "missing_provenance": manifest.missing_provenance,
            },
        }


def _start_attempt(
    session: Session,
    run: AnalysisRun,
    *,
    status: str,
    environment_override: dict[str, Any] | None = None,
) -> AnalysisExecutionAttempt:
    if run.id is None:
        run.id = new_id()
    service = ExecutionProvenanceService(session)
    deterministic_expected = bool(run.configuration.get("deterministic_expected", False))
    determinism_notes = str(
        run.configuration.get(
            "determinism_notes",
            "bitwise determinism has not been declared for this method",
        )
    )
    manifest = service.capture_manifest(
        deterministic_expected=deterministic_expected,
        determinism_notes=determinism_notes,
        environment_override=environment_override,
    )
    persisted_max = session.scalar(
        select(func.max(AnalysisExecutionAttempt.attempt_number)).where(
            AnalysisExecutionAttempt.run_id == run.id
        )
    )
    pending_numbers = [
        attempt.attempt_number
        for attempt in session.new
        if isinstance(attempt, AnalysisExecutionAttempt) and attempt.run_id == run.id
    ]
    attempt_number = max([persisted_max or 0, *pending_numbers], default=0) + 1
    policy = {
        "logical_identity_includes_environment": False,
        "bitwise_comparison": (
            "required_when_replay_is_declared_deterministic"
            if deterministic_expected
            else "not_claimed"
        ),
        "numerical_equivalence": "requires_method_specific_predeclared_tolerance",
        "environment_compatibility": (
            "comparison_withheld_until_method_declares_compatibility_and_tolerance"
        ),
    }
    attempt = AnalysisExecutionAttempt(
        id=new_id(),
        run=run,
        attempt_number=attempt_number,
        environment_manifest=manifest,
        status=status,
        started_at=now_utc(),
        completed_at=(run.completed_at or now_utc()) if status in TERMINAL_STATUSES else None,
        environment_policy=policy,
    )
    session.add(attempt)
    return attempt


def _finish_attempt(session: Session, run: AnalysisRun, *, status: str) -> None:
    pending = next(
        (
            attempt
            for attempt in session.new
            if isinstance(attempt, AnalysisExecutionAttempt)
            and attempt.run_id == run.id
            and attempt.status == "running"
        ),
        None,
    )
    if pending is not None:
        pending.status = status
        pending.completed_at = run.completed_at or now_utc()
        return
    attempt = session.scalar(
        select(AnalysisExecutionAttempt)
        .where(
            AnalysisExecutionAttempt.run_id == run.id,
            AnalysisExecutionAttempt.status == "running",
        )
        .order_by(AnalysisExecutionAttempt.attempt_number.desc())
    )
    if attempt is None:
        _start_attempt(session, run, status=status)
        return
    attempt.status = status
    attempt.completed_at = run.completed_at or now_utc()


@lru_cache(maxsize=1)
def _base_environment() -> dict[str, Any]:
    missing: dict[str, str] = {}
    repo_root = Path(__file__).resolve().parents[3]
    git_commit = _command(["git", "rev-parse", "HEAD"], cwd=repo_root)
    if git_commit is None:
        missing["git_commit"] = "git metadata unavailable"
    uncommitted_hash = _working_tree_hash(repo_root, missing)
    dependency_inventory = {
        name.lower(): version
        for name, version in sorted(
            (
                (distribution.metadata.get("Name") or "unknown", distribution.version)
                for distribution in importlib.metadata.distributions()
            ),
            key=lambda item: item[0].lower(),
        )
    }
    dependency_inventory_hash = _hash(dependency_inventory)
    dependency_lock_hash = _dependency_lock_hash(repo_root)
    if dependency_lock_hash is None:
        missing["dependency_lock_hash"] = "no dependency lock file was found"

    numeric_versions = {
        package: _package_version(package) for package in NUMERIC_PACKAGES
    }
    missing_numeric = [name for name, version in numeric_versions.items() if version is None]
    if missing_numeric:
        missing["numeric_backend"] = (
            "missing package versions: " + ", ".join(sorted(missing_numeric))
        )
    numeric_backend = {
        "packages": numeric_versions,
        "leiden_implementation": {
            "package": "igraph",
            "version": numeric_versions.get("igraph"),
            "algorithm": "Graph.community_leiden",
        },
        "python_compiler": platform.python_compiler(),
        "python_implementation": platform.python_implementation(),
        "numpy_configuration": _numpy_configuration(),
    }
    thread_configuration = {
        "environment": {
            key: os.environ.get(key) for key in THREAD_ENVIRONMENT_KEYS
        },
        "runtime_pools": _threadpool_configuration(),
    }
    cpu_identity = _cpu_identity()
    if cpu_identity is None:
        missing["hardware.cpu"] = "CPU identity unavailable"
    hardware = {
        "cpu": cpu_identity,
        "machine": platform.machine(),
        "gpu": None,
    }
    missing["hardware.gpu"] = "GPU identity not exposed by the current runtime"
    model_runtime_versions = {
        package: version
        for package in MODEL_RUNTIME_PACKAGES
        if (version := _package_version(package)) is not None
    }
    if not model_runtime_versions:
        missing["model_runtime_versions"] = (
            "no supported model-serving runtime package is installed in this process"
        )
    return {
        "git_commit": git_commit,
        "uncommitted_changes_hash": uncommitted_hash,
        "dependency_lock_hash": dependency_lock_hash,
        "dependency_inventory_hash": dependency_inventory_hash,
        "dependency_inventory": dependency_inventory,
        "python_version": sys.version,
        "os": {
            "system": platform.system(),
            "release": platform.release(),
            "version": platform.version(),
        },
        "architecture": platform.machine(),
        "numeric_backend": numeric_backend,
        "thread_configuration": thread_configuration,
        "hardware": hardware,
        "model_runtime_versions": model_runtime_versions,
        "missing_provenance": missing,
    }


def _dependency_lock_hash(repo_root: Path) -> str | None:
    candidates = (
        repo_root / "uv.lock",
        repo_root / "backend" / "uv.lock",
        repo_root / "poetry.lock",
        repo_root / "requirements.lock",
    )
    for candidate in candidates:
        if candidate.is_file():
            return hashlib.sha256(candidate.read_bytes()).hexdigest()
    return None


def _working_tree_hash(repo_root: Path, missing: dict[str, str]) -> str | None:
    tracked_diff = _command_bytes(["git", "diff", "--binary", "HEAD"], cwd=repo_root)
    untracked = _command_bytes(
        ["git", "ls-files", "--others", "--exclude-standard", "-z"], cwd=repo_root
    )
    if tracked_diff is None or untracked is None:
        missing["uncommitted_changes_hash"] = "working-tree identity unavailable"
        return None
    if not tracked_diff and not untracked:
        return None
    digest = hashlib.sha256()
    digest.update(tracked_diff)
    for raw_path in filter(None, untracked.split(b"\0")):
        path = repo_root / raw_path.decode(errors="surrogateescape")
        digest.update(raw_path)
        if path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()


def _package_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _numpy_configuration() -> dict[str, Any] | str | None:
    try:
        import numpy.__config__ as numpy_config

        config = getattr(numpy_config, "CONFIG", None)
        if isinstance(config, dict):
            return config
    except Exception:
        return None
    return None


def _threadpool_configuration() -> list[dict[str, Any]]:
    try:
        from threadpoolctl import threadpool_info

        return threadpool_info()
    except Exception:
        return []


def _cpu_identity() -> str | None:
    reported = platform.processor().strip()
    if reported:
        return reported
    if platform.system() == "Darwin":
        return _command(["sysctl", "-n", "machdep.cpu.brand_string"])
    return platform.machine() or None


def _command(command: list[str], *, cwd: Path | None = None) -> str | None:
    raw = _command_bytes(command, cwd=cwd)
    if raw is None:
        return None
    value = raw.decode(errors="replace").strip()
    return value or None


def _command_bytes(command: list[str], *, cwd: Path | None = None) -> bytes | None:
    try:
        result = subprocess.run(
            command,
            cwd=cwd,
            check=True,
            capture_output=True,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout


def _hash(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
