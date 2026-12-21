from __future__ import annotations

import hashlib
import importlib.metadata
import json
import math
import os
import platform
import subprocess
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import (
    AnalysisExecutionAttempt,
    AnalysisRun,
    ExecutionEnvironmentManifest,
    new_id,
    now_utc,
)
from .object_store import ContentAddressedStore

VOLATILE_OUTPUT_KEYS = frozenset({"generated_at", "computed_at", "measurement_result_ids"})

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
DEFAULT_COMPATIBILITY_FIELDS = (
    "git_commit",
    "uncommitted_changes_hash",
    "dependency_lock_hash",
    "dependency_inventory_hash",
    "python_version",
    "os",
    "architecture",
    "numeric_backend",
    "thread_configuration",
    "hardware",
    "model_runtime_versions",
)
COMPATIBILITY_POLICY_VERSION = "execution-environment-compatibility@1"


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
        run = self.session.get(AnalysisRun, run_id)
        if run is None:
            raise LookupError("analysis run not found")
        attempts = list(
            self.session.scalars(
                select(AnalysisExecutionAttempt)
                .where(AnalysisExecutionAttempt.run_id == run_id)
                .order_by(AnalysisExecutionAttempt.attempt_number)
            )
        )
        if not attempts and run.status != "pending":
            return [self._unknown_legacy_execution(run)]
        return [self._attempt_payload(attempt) for attempt in attempts]

    def producing_execution(self, run_id: str) -> dict[str, Any] | None:
        run = self.session.get(AnalysisRun, run_id)
        if run is None:
            raise LookupError("analysis run not found")
        attempt = self.session.scalar(
            select(AnalysisExecutionAttempt)
            .where(
                AnalysisExecutionAttempt.run_id == run_id,
                AnalysisExecutionAttempt.status == "completed",
                AnalysisExecutionAttempt.replay_comparison.is_(None),
            )
            .order_by(AnalysisExecutionAttempt.attempt_number.desc())
        )
        if attempt is None:
            attempt = self.session.scalar(
                select(AnalysisExecutionAttempt)
                .where(
                    AnalysisExecutionAttempt.run_id == run_id,
                    AnalysisExecutionAttempt.status == "completed",
                )
                .order_by(AnalysisExecutionAttempt.attempt_number.asc())
            )
        if attempt is None:
            attempt = self.session.scalar(
                select(AnalysisExecutionAttempt)
                .where(AnalysisExecutionAttempt.run_id == run_id)
                .order_by(AnalysisExecutionAttempt.attempt_number.desc())
            )
        if attempt is not None:
            return self._attempt_payload(attempt)
        if run.status == "pending":
            return None
        return self._unknown_legacy_execution(run)

    def compare_attempts(
        self,
        run_id: str,
        *,
        baseline_attempt_id: str,
        candidate_attempt_id: str,
        baseline_output_hash: str | None = None,
        candidate_output_hash: str | None = None,
        numerical_comparisons: dict[str, dict[str, float]] | None = None,
    ) -> dict[str, Any]:
        run = self.session.get(AnalysisRun, run_id)
        if run is None:
            raise LookupError("analysis run not found")
        baseline = self._attempt_for_run(run_id, baseline_attempt_id)
        candidate = self._attempt_for_run(run_id, candidate_attempt_id)
        baseline_manifest = self._manifest_for_attempt(baseline)
        candidate_manifest = self._manifest_for_attempt(candidate)
        baseline_policy = baseline.environment_policy.get("compatibility_contract")
        candidate_policy = candidate.environment_policy.get("compatibility_contract")
        if not isinstance(baseline_policy, dict) or not isinstance(candidate_policy, dict):
            return {
                "status": "unavailable",
                "reason": "execution_attempt_lacks_frozen_compatibility_contract",
                "logical_identity_unchanged": True,
                "requires_separate_execution": True,
            }
        if baseline_policy != candidate_policy:
            return {
                "status": "incompatible",
                "reason": "execution_attempts_use_different_compatibility_contracts",
                "logical_identity_unchanged": True,
                "requires_separate_execution": True,
                "baseline_policy": baseline_policy,
                "candidate_policy": candidate_policy,
            }

        environment_comparison = _compare_environment_manifests(
            baseline_manifest,
            candidate_manifest,
            baseline_policy,
        )
        resolved_baseline_hash = (
            baseline_output_hash
            if baseline_output_hash is not None
            else baseline.output_content_hash
        )
        resolved_candidate_hash = (
            candidate_output_hash
            if candidate_output_hash is not None
            else candidate.output_content_hash
        )
        bitwise = _bitwise_comparison(
            baseline_manifest,
            resolved_baseline_hash,
            resolved_candidate_hash,
        )
        numerical = _numerical_comparison(
            baseline_policy,
            numerical_comparisons or {},
        )
        return {
            "status": (
                "compatible"
                if environment_comparison["compatible"]
                else "incompatible"
            ),
            "logical_identity_unchanged": True,
            "requires_separate_execution": not environment_comparison["compatible"],
            "environment": environment_comparison,
            "bitwise": bitwise,
            "numerical": numerical,
        }

    def record_attempt_output(
        self,
        attempt: AnalysisExecutionAttempt,
        *,
        logical_specification_hash: str,
        canonical_output: dict[str, Any],
        store: ContentAddressedStore | None = None,
    ) -> str:
        sanitized = canonicalize_replay_output(canonical_output)
        encoded = json.dumps(
            sanitized, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        content_hash = hashlib.sha256(encoded).hexdigest()
        if (
            attempt.output_content_hash is not None
            and attempt.output_content_hash != content_hash
        ):
            raise ValueError(
                "cannot overwrite immutable execution attempt output with a different hash"
            )
        object_store = store or ContentAddressedStore(get_settings().object_store)
        stored = object_store.put_bytes(encoded)
        attempt.logical_specification_hash = logical_specification_hash
        attempt.output_content_hash = content_hash
        attempt.output_object_path = str(stored.path.relative_to(object_store.root))
        return content_hash

    def record_completed_run_output(
        self,
        run: AnalysisRun,
        *,
        logical_specification_hash: str,
        canonical_output: dict[str, Any],
        store: ContentAddressedStore | None = None,
    ) -> str | None:
        self.session.flush()
        attempt = self.session.scalar(
            select(AnalysisExecutionAttempt)
            .where(
                AnalysisExecutionAttempt.run_id == run.id,
                AnalysisExecutionAttempt.status == "completed",
            )
            .order_by(AnalysisExecutionAttempt.attempt_number.desc())
        )
        if attempt is None:
            return None
        return self.record_attempt_output(
            attempt,
            logical_specification_hash=logical_specification_hash,
            canonical_output=canonical_output,
            store=store,
        )

    def read_attempt_output(
        self,
        run_id: str,
        attempt_id: str,
        *,
        store: ContentAddressedStore | None = None,
    ) -> dict[str, Any]:
        run = self.session.get(AnalysisRun, run_id)
        if run is None:
            raise LookupError("analysis run not found")
        attempt = self._attempt_for_run(run_id, attempt_id)
        if not attempt.output_object_path or not attempt.output_content_hash:
            raise ValueError(
                "retained execution output is unavailable for this execution attempt"
            )
        object_store = store or ContentAddressedStore(get_settings().object_store)
        root_resolved = object_store.root.resolve()
        path = (object_store.root / attempt.output_object_path).resolve()
        if root_resolved not in path.parents:
            raise ValueError("retained execution output path escapes local object store")
        if not path.is_file():
            raise ValueError(
                "retained execution output object is missing from local storage"
            )
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if digest != attempt.output_content_hash:
            raise ValueError(
                "retained execution output checksum does not match recorded content hash"
            )
        return {
            "run_id": run.id,
            "attempt_id": attempt.id,
            "attempt_number": attempt.attempt_number,
            "logical_specification_hash": attempt.logical_specification_hash,
            "output_content_hash": attempt.output_content_hash,
            "output": json.loads(raw.decode("utf-8")),
        }

    def evaluate_environment_compatibility(
        self,
        run_id: str,
        *,
        baseline_attempt_id: str | None = None,
        environment_override: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        run = self.session.get(AnalysisRun, run_id)
        if run is None:
            raise LookupError("analysis run not found")
        if baseline_attempt_id is not None:
            baseline = self._attempt_for_run(run_id, baseline_attempt_id)
            if baseline.status != "completed":
                raise ValueError("selected baseline execution attempt is not completed")
        else:
            baseline = self.session.scalar(
                select(AnalysisExecutionAttempt)
                .where(
                    AnalysisExecutionAttempt.run_id == run_id,
                    AnalysisExecutionAttempt.status == "completed",
                    AnalysisExecutionAttempt.replay_comparison.is_(None),
                )
                .order_by(AnalysisExecutionAttempt.attempt_number.desc())
            )
            if baseline is None:
                baseline = self.session.scalar(
                    select(AnalysisExecutionAttempt)
                    .where(
                        AnalysisExecutionAttempt.run_id == run_id,
                        AnalysisExecutionAttempt.status == "completed",
                    )
                    .order_by(AnalysisExecutionAttempt.attempt_number.asc())
                )
        if baseline is None:
            return {
                "status": "unavailable",
                "reason": "legacy_execution_environment_unrecoverable",
                "requires_separate_execution": True,
                "baseline_attempt": None,
                "candidate_manifest": None,
                "environment": None,
            }
        policy = baseline.environment_policy.get("compatibility_contract")
        if not isinstance(policy, dict):
            return {
                "status": "unavailable",
                "reason": "execution_attempt_lacks_frozen_compatibility_contract",
                "requires_separate_execution": True,
                "baseline_attempt": baseline,
                "candidate_manifest": None,
                "environment": None,
            }
        baseline_manifest = self._manifest_for_attempt(baseline)
        candidate_manifest = self.capture_manifest(
            deterministic_expected=baseline_manifest.deterministic_expected,
            determinism_notes=baseline_manifest.determinism_notes,
            environment_override=environment_override,
        )
        comparison = _compare_environment_manifests(
            baseline_manifest,
            candidate_manifest,
            policy,
        )
        return {
            "status": "compatible" if comparison["compatible"] else "incompatible",
            "reason": None if comparison["compatible"] else "environment_differs_from_contract",
            "requires_separate_execution": not comparison["compatible"],
            "baseline_attempt": baseline,
            "candidate_manifest": candidate_manifest,
            "environment": comparison,
        }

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
            "logical_specification_hash": attempt.logical_specification_hash,
            "output_content_hash": attempt.output_content_hash,
            "output_object_path": attempt.output_object_path,
            "replay_comparison": attempt.replay_comparison,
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

    def _attempt_for_run(
        self, run_id: str, attempt_id: str
    ) -> AnalysisExecutionAttempt:
        attempt = self.session.get(AnalysisExecutionAttempt, attempt_id)
        if attempt is None or attempt.run_id != run_id:
            raise LookupError("analysis execution attempt not found for run")
        return attempt

    def _manifest_for_attempt(
        self, attempt: AnalysisExecutionAttempt
    ) -> ExecutionEnvironmentManifest:
        manifest = self.session.get(
            ExecutionEnvironmentManifest, attempt.environment_manifest_id
        )
        if manifest is None:
            raise LookupError("execution environment manifest not found")
        return manifest

    @staticmethod
    def _unknown_legacy_execution(run: AnalysisRun) -> dict[str, Any]:
        reason = "legacy_execution_environment_unrecoverable"
        return {
            "attempt_id": None,
            "attempt_number": None,
            "status": "unknown",
            "started_at": run.started_at,
            "completed_at": run.completed_at,
            "logical_specification_hash": run.configuration.get("fingerprint"),
            "output_content_hash": None,
            "output_object_path": None,
            "replay_comparison": None,
            "reason": reason,
            "environment_policy": {
                "status": "unknown",
                "reason": reason,
                "logical_identity_includes_environment": False,
            },
            "environment": {
                "id": None,
                "content_hash": None,
                "status": "unknown",
                "missing_provenance": {"legacy_execution": reason},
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
    compatibility_contract = _compatibility_contract(run)
    policy = {
        "logical_identity_includes_environment": False,
        "bitwise_comparison": (
            "required_when_replay_is_declared_deterministic"
            if deterministic_expected
            else "not_claimed"
        ),
        "numerical_equivalence": "requires_method_specific_predeclared_tolerance",
        "environment_compatibility": (
            "evaluated_against_frozen_compatibility_contract"
        ),
        "compatibility_contract": compatibility_contract,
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
        "python_build": list(platform.python_build()),
        "libc": list(platform.libc_ver()),
        "numpy_configuration": _numpy_configuration(),
    }
    if numeric_backend["numpy_configuration"] is None:
        missing["numeric_backend.numpy_configuration"] = (
            "NumPy build/backend configuration unavailable"
        )
    thread_configuration = {
        "environment": {
            key: os.environ.get(key) for key in THREAD_ENVIRONMENT_KEYS
        },
        "runtime_pools": _threadpool_configuration(),
    }
    cpu_identity = _cpu_identity()
    if cpu_identity is None:
        missing["hardware.cpu"] = "CPU identity unavailable"
    gpu_identity = _gpu_identity()
    hardware = {
        "cpu": cpu_identity,
        "machine": platform.machine(),
        "gpu": gpu_identity,
    }
    if gpu_identity is None:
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


def _gpu_identity() -> list[dict[str, str]] | None:
    output = _command(
        [
            "nvidia-smi",
            "--query-gpu=name,uuid,driver_version",
            "--format=csv,noheader,nounits",
        ]
    )
    if output is None:
        return None
    devices: list[dict[str, str]] = []
    for row in output.splitlines():
        parts = [part.strip() for part in row.split(",", 2)]
        if len(parts) == 3:
            devices.append(
                {"name": parts[0], "uuid": parts[1], "driver_version": parts[2]}
            )
    return devices or None


def _compatibility_contract(run: AnalysisRun) -> dict[str, Any]:
    raw = run.configuration.get("environment_compatibility_policy")
    if raw is None:
        return {
            "version": COMPATIBILITY_POLICY_VERSION,
            "method": run.run_type,
            "required_equal_fields": list(DEFAULT_COMPATIBILITY_FIELDS),
            "allowed_difference_fields": [],
            "numerical_tolerances": {},
            "numerical_tolerance_status": "unavailable_not_declared_by_method",
        }
    if not isinstance(raw, dict):
        raise ValueError("environment_compatibility_policy must be an object")
    required = raw.get("required_equal_fields")
    allowed = raw.get("allowed_difference_fields", [])
    tolerances = raw.get("numerical_tolerances", {})
    if not isinstance(required, list) or not required or not all(
        isinstance(item, str) and item in _environment_field_names() for item in required
    ):
        raise ValueError(
            "environment compatibility required_equal_fields must name environment fields"
        )
    if not isinstance(allowed, list) or not all(
        isinstance(item, str) and item in _environment_field_names() for item in allowed
    ):
        raise ValueError(
            "environment compatibility allowed_difference_fields must name environment fields"
        )
    if set(required) & set(allowed):
        raise ValueError("environment compatibility fields cannot be both required and allowed")
    if not isinstance(tolerances, dict):
        raise ValueError("numerical_tolerances must be an object")
    normalized_tolerances: dict[str, dict[str, float]] = {}
    for metric, tolerance in tolerances.items():
        if not isinstance(metric, str) or not isinstance(tolerance, dict):
            raise ValueError("numerical tolerance entries must be metric objects")
        absolute = tolerance.get("absolute")
        relative = tolerance.get("relative")
        if absolute is None and relative is None:
            raise ValueError("numerical tolerance requires absolute or relative bound")
        normalized: dict[str, float] = {}
        for key, value in (("absolute", absolute), ("relative", relative)):
            if value is None:
                continue
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
                or value < 0
            ):
                raise ValueError("numerical tolerance bounds must be non-negative numbers")
            normalized[key] = float(value)
        normalized_tolerances[metric] = normalized
    return {
        "version": str(raw.get("version") or COMPATIBILITY_POLICY_VERSION),
        "method": run.run_type,
        "required_equal_fields": sorted(set(required)),
        "allowed_difference_fields": sorted(set(allowed)),
        "numerical_tolerances": normalized_tolerances,
        "numerical_tolerance_status": (
            "declared" if normalized_tolerances else "unavailable_not_declared_by_method"
        ),
    }


def _environment_field_names() -> set[str]:
    return {
        "git_commit",
        "uncommitted_changes_hash",
        "dependency_lock_hash",
        "dependency_inventory_hash",
        "python_version",
        "os",
        "architecture",
        "numeric_backend",
        "thread_configuration",
        "hardware",
        "model_runtime_versions",
    }


def _manifest_field(manifest: ExecutionEnvironmentManifest, field: str) -> Any:
    return getattr(manifest, field)


def _compare_environment_manifests(
    baseline: ExecutionEnvironmentManifest,
    candidate: ExecutionEnvironmentManifest,
    policy: dict[str, Any],
) -> dict[str, Any]:
    required = list(policy["required_equal_fields"])
    allowed = set(policy["allowed_difference_fields"])
    differences = {
        field: {
            "baseline": _manifest_field(baseline, field),
            "candidate": _manifest_field(candidate, field),
        }
        for field in _environment_field_names()
        if _manifest_field(baseline, field) != _manifest_field(candidate, field)
    }
    blocking = sorted(field for field in differences if field in required)
    undeclared = sorted(
        field
        for field in differences
        if field not in required and field not in allowed
    )
    return {
        "compatible": not blocking and not undeclared,
        "policy": policy,
        "blocking_differences": blocking,
        "allowed_differences": sorted(field for field in differences if field in allowed),
        "undeclared_differences": undeclared,
        "differences": differences,
    }


def _bitwise_comparison(
    baseline_manifest: ExecutionEnvironmentManifest,
    baseline_output_hash: str | None,
    candidate_output_hash: str | None,
) -> dict[str, Any]:
    if baseline_output_hash is None or candidate_output_hash is None:
        return {
            "status": "unavailable",
            "reason": "output_content_hashes_not_supplied",
        }
    equal = baseline_output_hash == candidate_output_hash
    if equal:
        return {"status": "equal", "equal": True}
    if baseline_manifest.deterministic_expected:
        return {
            "status": "deterministic_replay_discrepancy",
            "equal": False,
            "reason": "expected_deterministic_replay_differs_bitwise",
        }
    return {
        "status": "different_bitwise_determinism_not_claimed",
        "equal": False,
    }


def _numerical_comparison(
    policy: dict[str, Any],
    comparisons: dict[str, dict[str, float]],
) -> dict[str, Any]:
    if not comparisons:
        return {"status": "unavailable", "reason": "numerical_comparisons_not_supplied"}
    tolerances = policy.get("numerical_tolerances", {})
    results: dict[str, Any] = {}
    unavailable: list[str] = []
    for metric, values in sorted(comparisons.items()):
        tolerance = tolerances.get(metric)
        if tolerance is None:
            unavailable.append(metric)
            results[metric] = {
                "status": "unavailable",
                "reason": "predeclared_tolerance_not_available",
            }
            continue
        baseline = float(values["baseline"])
        candidate = float(values["candidate"])
        if not math.isfinite(baseline) or not math.isfinite(candidate):
            raise ValueError("numerical replay comparisons require finite values")
        difference = abs(candidate - baseline)
        bounds: list[float] = []
        if "absolute" in tolerance:
            bounds.append(float(tolerance["absolute"]))
        if "relative" in tolerance:
            bounds.append(abs(baseline) * float(tolerance["relative"]))
        allowed_difference = max(bounds)
        results[metric] = {
            "status": "equivalent" if difference <= allowed_difference else "different",
            "baseline": baseline,
            "candidate": candidate,
            "absolute_difference": difference,
            "allowed_difference": allowed_difference,
            "tolerance": tolerance,
        }
    if unavailable:
        return {
            "status": "unavailable",
            "reason": "one_or_more_metrics_lack_predeclared_tolerance",
            "unavailable_metrics": unavailable,
            "results": results,
        }
    return {
        "status": (
            "equivalent"
            if all(result["status"] == "equivalent" for result in results.values())
            else "different"
        ),
        "results": results,
    }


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


def canonicalize_replay_output(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: canonicalize_replay_output(item)
            for key, item in sorted(value.items())
            if key not in VOLATILE_OUTPUT_KEYS
        }
    if isinstance(value, list):
        return [canonicalize_replay_output(item) for item in value]
    return value


def _hash(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
