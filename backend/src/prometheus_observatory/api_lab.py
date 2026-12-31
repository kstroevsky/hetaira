"""Thin FastAPI router for the default-off experimental laboratory (V-EL-5)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .database import get_session
from .experimental_lab.e4_rankings import ARCHETYPE_KEYS
from .experimental_lab.frontier_service import (
    get_archetypes,
    get_csd,
    get_signed_balance,
    get_uptake_board,
    run_experimental_lab_frontier,
)
from .experimental_lab.gate import (
    LabError,
    require_lab_enabled,
    require_submodule,
    sanitize_lab_payload,
)
from .experimental_lab.service import (
    delete_lab_derived,
    get_clinical,
    get_cognitive,
    get_lab_settings,
    get_latest_run,
    get_rankings,
    get_sensitivities,
    run_experimental_lab,
    update_lab_settings,
)
from .models import now_utc
from .schemas_lab import (
    LabArchetypesRead,
    LabBradleyTerryRead,
    LabClinicalRead,
    LabCognitiveRead,
    LabCsdRead,
    LabFrontierRunRequest,
    LabRankingsRead,
    LabRunRead,
    LabRunRequest,
    LabSensitivityRead,
    LabSettingsRead,
    LabSettingsUpdate,
    LabSignedBalanceRead,
)

router = APIRouter(prefix="/api", tags=["experimental-lab"])


def _http_error(error: LabError) -> HTTPException:
    return HTTPException(
        status_code=error.http_status,
        detail={"code": error.code, "message": error.message},
    )


def _invoke[T](session: Session, work: Callable[[], T], *, commit: bool = False) -> T:
    try:
        result = work()
        sanitized = sanitize_lab_payload(result)
        if commit:
            session.commit()
        return sanitized
    except LabError as error:
        session.rollback()
        raise _http_error(error) from error
    except HTTPException:
        session.rollback()
        raise
    except IntegrityError as error:
        session.rollback()
        raise HTTPException(
            status_code=409,
            detail={"code": "lab_conflict", "message": "lab_integrity_conflict"},
        ) from error
    except (TypeError, ValueError, KeyError, OverflowError) as error:
        session.rollback()
        raise HTTPException(
            status_code=422,
            detail={"code": "lab_invalid", "message": str(error)},
        ) from error


def _require_snapshot_id(snapshot_id: str | None) -> str:
    if snapshot_id is None or snapshot_id == "":
        raise HTTPException(
            status_code=422,
            detail={"code": "snapshot_id_required", "message": "snapshot_id is required"},
        )
    return snapshot_id


def _require_participant_id(participant_id: str | None) -> str:
    if participant_id is None or participant_id == "":
        raise HTTPException(
            status_code=422,
            detail={
                "code": "participant_id_required",
                "message": "participant_id is required",
            },
        )
    return participant_id


@router.get(
    "/corpora/{corpus_id}/experimental-lab/settings",
    response_model=LabSettingsRead,
)
def read_lab_settings(
    corpus_id: str, session: Session = Depends(get_session)
) -> dict[str, Any]:
    return _invoke(session, lambda: get_lab_settings(session, corpus_id))


@router.put(
    "/corpora/{corpus_id}/experimental-lab/settings",
    response_model=LabSettingsRead,
)
def write_lab_settings(
    corpus_id: str,
    payload: LabSettingsUpdate,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    def work() -> dict[str, Any]:
        consented_at = payload.consented_at
        if payload.lab_enabled is True and consented_at is None:
            consented_at = now_utc()
        return update_lab_settings(
            session,
            corpus_id,
            lab_enabled=payload.lab_enabled,
            clinical_signals=payload.clinical_signals,
            cognitive_complexity=payload.cognitive_complexity,
            sensitivity_triggers=payload.sensitivity_triggers,
            comparative_rankings=payload.comparative_rankings,
            csd_patterns=payload.csd_patterns,
            bradley_terry=payload.bradley_terry,
            cutler_breiman=payload.cutler_breiman,
            signed_balance=payload.signed_balance,
            consent_text_version=payload.consent_text_version,
            consented_at=consented_at,
            consent_boxes=payload.resolved_consent_boxes(),
        )

    return _invoke(session, work, commit=True)


@router.post(
    "/corpora/{corpus_id}/experimental-lab/runs",
    response_model=LabRunRead,
)
def start_lab_run(
    corpus_id: str,
    payload: LabRunRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    def work() -> dict[str, Any]:
        require_lab_enabled(session, corpus_id)
        return run_experimental_lab(session, corpus_id, payload.snapshot_id)

    return _invoke(session, work, commit=True)


@router.get(
    "/corpora/{corpus_id}/experimental-lab/runs",
    response_model=LabRunRead,
)
def read_lab_runs(
    corpus_id: str,
    snapshot_id: str | None = Query(default=None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    def work() -> dict[str, Any]:
        require_lab_enabled(session, corpus_id)
        return get_latest_run(session, corpus_id, _require_snapshot_id(snapshot_id))

    return _invoke(session, work)


@router.get(
    "/corpora/{corpus_id}/experimental-lab/runs/latest",
    response_model=LabRunRead,
)
def read_lab_runs_latest(
    corpus_id: str,
    snapshot_id: str | None = Query(default=None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    def work() -> dict[str, Any]:
        require_lab_enabled(session, corpus_id)
        return get_latest_run(session, corpus_id, _require_snapshot_id(snapshot_id))

    return _invoke(session, work)


@router.delete("/corpora/{corpus_id}/experimental-lab/derived")
def wipe_lab_derived(
    corpus_id: str,
    snapshot_id: str | None = Query(default=None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    def work() -> dict[str, Any]:
        return delete_lab_derived(session, corpus_id, _require_snapshot_id(snapshot_id))

    return _invoke(session, work, commit=True)


@router.get(
    "/corpora/{corpus_id}/experimental-lab/e1-clinical",
    response_model=LabClinicalRead,
)
def read_e1_clinical(
    corpus_id: str,
    snapshot_id: str | None = Query(default=None),
    participant_id: str | None = Query(default=None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    def work() -> dict[str, Any]:
        require_submodule(session, corpus_id, "clinical_signals")
        return get_clinical(
            session,
            corpus_id,
            _require_snapshot_id(snapshot_id),
            _require_participant_id(participant_id),
        )

    return _invoke(session, work)


@router.get(
    "/corpora/{corpus_id}/experimental-lab/participants/{participant_id}/clinical",
    response_model=LabClinicalRead,
)
def read_participant_clinical(
    corpus_id: str,
    participant_id: str,
    snapshot_id: str | None = Query(default=None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    def work() -> dict[str, Any]:
        require_submodule(session, corpus_id, "clinical_signals")
        return get_clinical(
            session,
            corpus_id,
            _require_snapshot_id(snapshot_id),
            participant_id,
        )

    return _invoke(session, work)


@router.get(
    "/corpora/{corpus_id}/experimental-lab/e2-cognitive",
    response_model=LabCognitiveRead,
)
def read_e2_cognitive(
    corpus_id: str,
    snapshot_id: str | None = Query(default=None),
    participant_id: str | None = Query(default=None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    def work() -> dict[str, Any]:
        require_submodule(session, corpus_id, "cognitive_complexity")
        return get_cognitive(
            session,
            corpus_id,
            _require_snapshot_id(snapshot_id),
            _require_participant_id(participant_id),
        )

    return _invoke(session, work)


@router.get(
    "/corpora/{corpus_id}/experimental-lab/e3-sensitivity",
    response_model=LabSensitivityRead,
)
def read_e3_sensitivity(
    corpus_id: str,
    snapshot_id: str | None = Query(default=None),
    participant_id: str | None = Query(default=None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    def work() -> dict[str, Any]:
        require_submodule(session, corpus_id, "sensitivity_triggers")
        return get_sensitivities(
            session,
            corpus_id,
            _require_snapshot_id(snapshot_id),
            _require_participant_id(participant_id),
        )

    return _invoke(session, work)


@router.get(
    "/corpora/{corpus_id}/experimental-lab/e4-rankings",
    response_model=LabRankingsRead,
)
def read_e4_rankings(
    corpus_id: str,
    snapshot_id: str | None = Query(default=None),
    archetype_key: str | None = Query(default=None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    def work() -> dict[str, Any]:
        require_submodule(session, corpus_id, "comparative_rankings")
        key = archetype_key or ARCHETYPE_KEYS[0]
        return get_rankings(
            session, corpus_id, _require_snapshot_id(snapshot_id), key
        )

    return _invoke(session, work)


@router.post(
    "/corpora/{corpus_id}/experimental-lab/frontier/runs",
    response_model=LabRunRead,
)
def start_frontier_run(
    corpus_id: str,
    payload: LabFrontierRunRequest,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    def work() -> dict[str, Any]:
        require_lab_enabled(session, corpus_id)
        return run_experimental_lab_frontier(session, corpus_id, payload.snapshot_id)

    return _invoke(session, work, commit=True)


@router.get(
    "/corpora/{corpus_id}/experimental-lab/frontier/csd",
    response_model=LabCsdRead,
)
def read_frontier_csd(
    corpus_id: str,
    snapshot_id: str | None = Query(default=None),
    participant_id: str | None = Query(default=None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    def work() -> dict[str, Any]:
        require_submodule(session, corpus_id, "csd_patterns")
        return get_csd(
            session,
            corpus_id,
            _require_snapshot_id(snapshot_id),
            _require_participant_id(participant_id),
        )

    return _invoke(session, work)


@router.get(
    "/corpora/{corpus_id}/experimental-lab/frontier/bradley-terry",
    response_model=LabBradleyTerryRead,
)
def read_frontier_bradley_terry(
    corpus_id: str,
    snapshot_id: str | None = Query(default=None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    def work() -> dict[str, Any]:
        require_submodule(session, corpus_id, "bradley_terry")
        return get_uptake_board(session, corpus_id, _require_snapshot_id(snapshot_id))

    return _invoke(session, work)


@router.get(
    "/corpora/{corpus_id}/experimental-lab/frontier/archetypes",
    response_model=LabArchetypesRead,
)
def read_frontier_archetypes(
    corpus_id: str,
    snapshot_id: str | None = Query(default=None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    def work() -> dict[str, Any]:
        require_submodule(session, corpus_id, "cutler_breiman")
        return get_archetypes(session, corpus_id, _require_snapshot_id(snapshot_id))

    return _invoke(session, work)


@router.get(
    "/corpora/{corpus_id}/experimental-lab/frontier/signed-balance",
    response_model=LabSignedBalanceRead,
)
def read_frontier_signed_balance(
    corpus_id: str,
    snapshot_id: str | None = Query(default=None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    def work() -> dict[str, Any]:
        require_submodule(session, corpus_id, "signed_balance")
        return get_signed_balance(session, corpus_id, _require_snapshot_id(snapshot_id))

    return _invoke(session, work)
