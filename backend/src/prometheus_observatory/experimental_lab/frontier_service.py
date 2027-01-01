"""Frontier laboratory runs and corpus+snapshot-scoped gated readers."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import new_id, now_utc
from ..models_profiles import (
    ExperimentalLabRun,
    LabArchetype,
    LabBtScore,
    LabCsdWindow,
    SignedTriadDiagnostic,
)
from .facts import replace_lab_message_facts
from .frontier_archetypes import compute_archetypes, read_archetypes
from .frontier_balance import compute_signed_balance, read_signed_balance
from .frontier_bt import compute_bt_scores, read_bt_board
from .frontier_csd import compute_csd_windows, read_csd_windows
from .gate import (
    RULES_VERSION,
    LabConflictError,
    LabNotFoundError,
    enabled_submodules,
    require_lab_enabled,
    require_person_readable,
    require_snapshot,
    require_submodule,
    sanitize_lab_payload,
)

FRONTIER_FLAGS = ("csd_patterns", "bradley_terry", "cutler_breiman", "signed_balance")


def _config_hash(corpus_id: str, snapshot_id: str, submodules: list[str]) -> str:
    payload = {
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "rules_version": RULES_VERSION,
        "lane": "frontier",
        "submodules": sorted(submodules),
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _latest_run(session: Session, corpus_id: str, snapshot_id: str) -> ExperimentalLabRun | None:
    return session.scalar(
        select(ExperimentalLabRun)
        .where(
            ExperimentalLabRun.corpus_id == corpus_id,
            ExperimentalLabRun.snapshot_id == snapshot_id,
        )
        .order_by(ExperimentalLabRun.started_at.desc(), ExperimentalLabRun.id.desc())
    )


def _latest_run_with_rows(
    session: Session, corpus_id: str, snapshot_id: str, model: Any
) -> ExperimentalLabRun:
    run_ids = list(
        session.execute(
            select(model.run_id)
            .where(model.corpus_id == corpus_id, model.snapshot_id == snapshot_id)
            .distinct()
        ).scalars()
    )
    if not run_ids:
        raise LabNotFoundError("run_not_found")
    run = session.scalar(
        select(ExperimentalLabRun)
        .where(
            ExperimentalLabRun.corpus_id == corpus_id,
            ExperimentalLabRun.snapshot_id == snapshot_id,
            ExperimentalLabRun.id.in_(run_ids),
            ExperimentalLabRun.status == "completed",
        )
        .order_by(ExperimentalLabRun.started_at.desc(), ExperimentalLabRun.id.desc())
    )
    if run is None:
        raise LabNotFoundError("run_not_found")
    return run


def run_experimental_lab_frontier(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, Any]:
    settings = require_lab_enabled(session, corpus_id)
    require_snapshot(session, corpus_id, snapshot_id)
    running = session.scalar(
        select(ExperimentalLabRun).where(
            ExperimentalLabRun.corpus_id == corpus_id,
            ExperimentalLabRun.snapshot_id == snapshot_id,
            ExperimentalLabRun.status == "running",
        )
    )
    if running is not None:
        raise LabConflictError("lab_run_already_running")
    submodules = [flag for flag in enabled_submodules(settings) if flag in FRONTIER_FLAGS]
    run = ExperimentalLabRun(
        id=new_id(),
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        rules_version=RULES_VERSION,
        config_hash=_config_hash(corpus_id, snapshot_id, submodules),
        submodules=list(submodules),
        status="running",
        started_at=now_utc(),
        finished_at=None,
        error_code=None,
        summary=None,
    )
    session.add(run)
    session.flush()
    facts_written = replace_lab_message_facts(session, corpus_id, snapshot_id)
    summary: dict[str, Any] = {
        "facts": facts_written,
        "csd_windows": 0,
        "bt_scores": 0,
        "archetypes": 0,
        "signed_balance": 0,
        "submodules": list(submodules),
    }
    if settings.csd_patterns:
        summary["csd_windows"] = compute_csd_windows(session, corpus_id, snapshot_id, run.id)
    if settings.bradley_terry:
        summary["bt_scores"] = compute_bt_scores(session, corpus_id, snapshot_id, run.id)
    if settings.cutler_breiman:
        summary["archetypes"] = compute_archetypes(session, corpus_id, snapshot_id, run.id)
    if settings.signed_balance:
        summary["signed_balance"] = compute_signed_balance(
            session, corpus_id, snapshot_id, run.id
        )
    run.status = "completed"
    run.finished_at = now_utc()
    run.summary = summary
    session.flush()
    return sanitize_lab_payload(
        {
            "run_id": run.id,
            "corpus_id": corpus_id,
            "snapshot_id": snapshot_id,
            "status": run.status,
            "config_hash": run.config_hash,
            "rules_version": run.rules_version,
            "submodules": list(submodules),
            "summary": summary,
        }
    )


def get_csd(
    session: Session, corpus_id: str, snapshot_id: str, participant_id: str
) -> dict[str, Any]:
    require_submodule(session, corpus_id, "csd_patterns")
    require_snapshot(session, corpus_id, snapshot_id)
    require_person_readable(session, corpus_id, participant_id, snapshot_id)
    run = _latest_run_with_rows(session, corpus_id, snapshot_id, LabCsdWindow)
    items = read_csd_windows(session, corpus_id, snapshot_id, run.id, participant_id)
    return sanitize_lab_payload({"run_id": run.id, "items": items})


def get_uptake_board(session: Session, corpus_id: str, snapshot_id: str) -> dict[str, Any]:
    require_submodule(session, corpus_id, "bradley_terry")
    require_snapshot(session, corpus_id, snapshot_id)
    run = _latest_run_with_rows(session, corpus_id, snapshot_id, LabBtScore)
    items = read_bt_board(session, corpus_id, snapshot_id, run.id)
    return sanitize_lab_payload({"run_id": run.id, "board_key": "uptake", "items": items})


def get_archetypes(session: Session, corpus_id: str, snapshot_id: str) -> dict[str, Any]:
    require_submodule(session, corpus_id, "cutler_breiman")
    require_snapshot(session, corpus_id, snapshot_id)
    run = _latest_run_with_rows(session, corpus_id, snapshot_id, LabArchetype)
    payload = read_archetypes(session, corpus_id, snapshot_id, run.id)
    payload["run_id"] = run.id
    return sanitize_lab_payload(payload)


def get_signed_balance(session: Session, corpus_id: str, snapshot_id: str) -> dict[str, Any]:
    require_submodule(session, corpus_id, "signed_balance")
    require_snapshot(session, corpus_id, snapshot_id)
    run = _latest_run_with_rows(session, corpus_id, snapshot_id, SignedTriadDiagnostic)
    payload = read_signed_balance(session, corpus_id, snapshot_id, run.id)
    payload["run_id"] = run.id
    return sanitize_lab_payload(payload)


def latest_frontier_run(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, Any]:
    require_lab_enabled(session, corpus_id)
    require_snapshot(session, corpus_id, snapshot_id)
    run = _latest_run(session, corpus_id, snapshot_id)
    if run is None:
        raise LabNotFoundError("run_not_found")
    return sanitize_lab_payload(
        {
            "run_id": run.id,
            "status": run.status,
            "config_hash": run.config_hash,
            "submodules": run.submodules,
            "summary": run.summary,
        }
    )
