"""Laboratory settings, runs, and gated reads with composite corpus+snapshot isolation."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import new_id, now_utc
from ..models_profiles import (
    ExperimentalLabRun,
    ExperimentalLabSettings,
    LabArchetype,
    LabArchetypeWeight,
    LabBtScore,
    LabClinicalWindow,
    LabCognitiveIndicator,
    LabCsdWindow,
    LabMessageFact,
    LabRankEstimate,
    LabSensitivityRow,
    SignedTriadDiagnostic,
)
from .e1_clinical import compute_clinical_windows, read_clinical_windows
from .e2_cognitive import compute_cognitive_indicators, read_cognitive_indicators
from .e3_sensitivity import compute_sensitivity_rows, read_sensitivity_rows
from .e4_rankings import ARCHETYPE_KEYS, compute_rank_estimates, read_rank_board
from .facts import replace_lab_message_facts
from .gate import (
    CONSENT_TEXT_VERSION,
    RULES_VERSION,
    SUBMODULE_FLAGS,
    LabConflictError,
    LabConsentError,
    LabDisabledError,
    LabNotFoundError,
    _as_utc,
    consent_is_complete,
    default_settings_payload,
    enabled_submodules,
    load_settings_row,
    profile_is_off,
    require_corpus,
    require_lab_enabled,
    require_participant,
    require_person_readable,
    require_snapshot,
    require_submodule,
    sanitize_lab_payload,
    settings_payload,
)


def get_lab_settings(session: Session, corpus_id: str) -> dict[str, Any]:
    """Status probe. PLAN §5.8: returns 200 even when the laboratory is off."""
    require_corpus(session, corpus_id)
    return sanitize_lab_payload(settings_payload(load_settings_row(session, corpus_id)))


def _parse_consented_at(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return _as_utc(value)
    if isinstance(value, str) and value:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return _as_utc(parsed)
    raise LabConsentError("consented_at_invalid")


def update_lab_settings(
    session: Session,
    corpus_id: str,
    *,
    lab_enabled: bool | None = None,
    clinical_signals: bool | None = None,
    cognitive_complexity: bool | None = None,
    sensitivity_triggers: bool | None = None,
    comparative_rankings: bool | None = None,
    csd_patterns: bool | None = None,
    bradley_terry: bool | None = None,
    cutler_breiman: bool | None = None,
    signed_balance: bool | None = None,
    consent_text_version: str | None = None,
    consented_at: datetime | str | None = None,
    consent_boxes: list[bool] | tuple[bool, ...] | None = None,
) -> dict[str, Any]:
    require_corpus(session, corpus_id)
    row = load_settings_row(session, corpus_id)
    now = now_utc()
    if row is None:
        row = ExperimentalLabSettings(
            id=new_id(),
            corpus_id=corpus_id,
            lab_enabled=False,
            clinical_signals=False,
            cognitive_complexity=False,
            sensitivity_triggers=False,
            comparative_rankings=False,
            csd_patterns=False,
            bradley_terry=False,
            cutler_breiman=False,
            signed_balance=False,
            consent_text_version=None,
            consented_at=None,
            updated_at=now,
        )
        session.add(row)
        session.flush()

    incoming_enabled = row.lab_enabled if lab_enabled is None else bool(lab_enabled)
    if incoming_enabled:
        version = (
            consent_text_version
            if consent_text_version is not None
            else row.consent_text_version
        )
        if version is not None:
            version = str(version).strip()
        stamp = (
            _parse_consented_at(consented_at) if consented_at is not None else row.consented_at
        )
        if lab_enabled is True and (
            consent_boxes is None
            or len(consent_boxes) != 4
            or not all(item is True for item in consent_boxes)
        ):
            raise LabConsentError("consent_boxes_required")
        if not version or stamp is None:
            raise LabConsentError("consent_text_version_and_consented_at_required")
        row.consent_text_version = str(version)[:40]
        row.consented_at = _as_utc(stamp)
        row.lab_enabled = True
    elif lab_enabled is False:
        row.lab_enabled = False
        row.consented_at = None

    flag_updates = {
        "clinical_signals": clinical_signals,
        "cognitive_complexity": cognitive_complexity,
        "sensitivity_triggers": sensitivity_triggers,
        "comparative_rankings": comparative_rankings,
        "csd_patterns": csd_patterns,
        "bradley_terry": bradley_terry,
        "cutler_breiman": cutler_breiman,
        "signed_balance": signed_balance,
    }
    for flag, value in flag_updates.items():
        if value is not None:
            if not isinstance(value, bool):
                raise LabConsentError(f"{flag}_must_be_bool")
            setattr(row, flag, value)
    if consent_text_version is not None and not incoming_enabled:
        stripped = str(consent_text_version).strip()
        if not stripped:
            raise LabConsentError("consent_text_version_blank")
        row.consent_text_version = stripped[:40]
    if consented_at is not None and not incoming_enabled and lab_enabled is not False:
        row.consented_at = _parse_consented_at(consented_at)
    if lab_enabled is False:
        row.consented_at = None
    row.updated_at = now
    session.flush()
    return sanitize_lab_payload(settings_payload(row))


def _config_hash(corpus_id: str, snapshot_id: str, submodules: list[str]) -> str:
    payload = {
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "rules_version": RULES_VERSION,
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


def run_experimental_lab(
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
    submodules = enabled_submodules(settings)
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
        "clinical_windows": 0,
        "cognitive_indicators": 0,
        "sensitivity_rows": 0,
        "rank_estimates": 0,
        "submodules": list(submodules),
    }
    if settings.clinical_signals:
        summary["clinical_windows"] = compute_clinical_windows(
            session, corpus_id, snapshot_id, run.id
        )
    if settings.cognitive_complexity:
        summary["cognitive_indicators"] = compute_cognitive_indicators(
            session, corpus_id, snapshot_id, run.id
        )
    if settings.sensitivity_triggers:
        summary["sensitivity_rows"] = compute_sensitivity_rows(
            session, corpus_id, snapshot_id, run.id
        )
    if settings.comparative_rankings:
        summary["rank_estimates"] = compute_rank_estimates(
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


def get_latest_run(session: Session, corpus_id: str, snapshot_id: str) -> dict[str, Any]:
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


def _latest_completed_for_submodule(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    flag: str,
    model: Any,
) -> ExperimentalLabRun:
    runs = list(
        session.scalars(
            select(ExperimentalLabRun)
            .where(
                ExperimentalLabRun.corpus_id == corpus_id,
                ExperimentalLabRun.snapshot_id == snapshot_id,
                ExperimentalLabRun.status == "completed",
            )
            .order_by(ExperimentalLabRun.started_at.desc(), ExperimentalLabRun.id.desc())
        )
    )
    for run in runs:
        submodules = run.submodules or []
        if flag in submodules:
            return run
    return _latest_run_with_rows(session, corpus_id, snapshot_id, model)


def _require_latest_completed(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    model: Any | None = None,
    flag: str | None = None,
) -> ExperimentalLabRun:
    if model is not None and flag is not None:
        return _latest_completed_for_submodule(
            session, corpus_id, snapshot_id, flag, model
        )
    if model is not None:
        return _latest_run_with_rows(session, corpus_id, snapshot_id, model)
    run = _latest_run(session, corpus_id, snapshot_id)
    if run is None or run.status != "completed":
        raise LabNotFoundError("run_not_found")
    if run.corpus_id != corpus_id or run.snapshot_id != snapshot_id:
        raise LabNotFoundError("run_not_found")
    return run


def get_clinical(
    session: Session, corpus_id: str, snapshot_id: str, participant_id: str
) -> dict[str, Any]:
    require_submodule(session, corpus_id, "clinical_signals")
    require_snapshot(session, corpus_id, snapshot_id)
    require_person_readable(session, corpus_id, participant_id, snapshot_id)
    run = _require_latest_completed(
        session, corpus_id, snapshot_id, LabClinicalWindow, "clinical_signals"
    )
    items = read_clinical_windows(session, corpus_id, snapshot_id, run.id, participant_id)
    return sanitize_lab_payload({"run_id": run.id, "items": items})


def get_cognitive(
    session: Session, corpus_id: str, snapshot_id: str, participant_id: str
) -> dict[str, Any]:
    require_submodule(session, corpus_id, "cognitive_complexity")
    require_snapshot(session, corpus_id, snapshot_id)
    require_person_readable(session, corpus_id, participant_id, snapshot_id)
    run = _require_latest_completed(
        session, corpus_id, snapshot_id, LabCognitiveIndicator, "cognitive_complexity"
    )
    items = read_cognitive_indicators(session, corpus_id, snapshot_id, run.id, participant_id)
    return sanitize_lab_payload({"run_id": run.id, "items": items})


def get_sensitivities(
    session: Session, corpus_id: str, snapshot_id: str, participant_id: str
) -> dict[str, Any]:
    require_submodule(session, corpus_id, "sensitivity_triggers")
    require_snapshot(session, corpus_id, snapshot_id)
    require_person_readable(session, corpus_id, participant_id, snapshot_id)
    run = _require_latest_completed(
        session, corpus_id, snapshot_id, LabSensitivityRow, "sensitivity_triggers"
    )
    items = read_sensitivity_rows(session, corpus_id, snapshot_id, run.id, participant_id)
    return sanitize_lab_payload({"run_id": run.id, "items": items})


def get_rankings(
    session: Session, corpus_id: str, snapshot_id: str, archetype_key: str
) -> dict[str, Any]:
    require_submodule(session, corpus_id, "comparative_rankings")
    require_snapshot(session, corpus_id, snapshot_id)
    if archetype_key not in ARCHETYPE_KEYS:
        raise LabNotFoundError("archetype_not_found")
    run = _require_latest_completed(
        session, corpus_id, snapshot_id, LabRankEstimate, "comparative_rankings"
    )
    items = read_rank_board(session, corpus_id, snapshot_id, run.id, archetype_key)
    return sanitize_lab_payload({"run_id": run.id, "archetype_key": archetype_key, "items": items})


def delete_lab_derived(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, Any]:
    require_corpus(session, corpus_id)
    require_snapshot(session, corpus_id, snapshot_id)
    deleted = 0
    for model in (
        LabArchetypeWeight,
        LabArchetype,
        LabBtScore,
        LabCsdWindow,
        SignedTriadDiagnostic,
        LabRankEstimate,
        LabSensitivityRow,
        LabCognitiveIndicator,
        LabClinicalWindow,
        LabMessageFact,
        ExperimentalLabRun,
    ):
        result = session.execute(
            delete(model).where(model.corpus_id == corpus_id, model.snapshot_id == snapshot_id)
        )
        deleted += int(result.rowcount or 0)
    session.flush()
    return sanitize_lab_payload(
        {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot_id,
            "deleted": deleted,
        }
    )


def assert_unresolved_excluded(session: Session, corpus_id: str, sender_id: str | None) -> None:
    if sender_id is None:
        raise LabNotFoundError("unresolved_sender")
    require_participant(session, corpus_id, sender_id)


# Re-export helpers used by tests.
__all__ = [
    "CONSENT_TEXT_VERSION",
    "RULES_VERSION",
    "SUBMODULE_FLAGS",
    "LabConflictError",
    "LabConsentError",
    "LabDisabledError",
    "LabNotFoundError",
    "consent_is_complete",
    "default_settings_payload",
    "get_clinical",
    "get_cognitive",
    "get_lab_settings",
    "get_latest_run",
    "get_rankings",
    "get_sensitivities",
    "profile_is_off",
    "run_experimental_lab",
    "delete_lab_derived",
    "update_lab_settings",
]
