"""Thin FastAPI router for psych Tier 1/2, consents, questionnaires, and frontier reads."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .database import get_session
from .excluded_people import excluded_participants
from .models import (
    Corpus,
    CorpusSnapshot,
    Participant,
    PersonConsent,
    PersonProfileRun,
    PortraitTrial,
)
from .person_profiles.psych.frontier_service import (
    FrontierNotFoundError,
    get_coping,
    get_framing,
    get_idio_network,
    get_ipc_turns,
    get_johari,
    get_narrative,
    run_psych_frontier,
)
from .person_profiles.psych.questionnaires import (
    ConsentError,
    grant_consent,
    read_questionnaires,
    score_questionnaire,
    withdraw_consent,
)
from .person_profiles.psych.service import (
    PsychConflictError,
    PsychNotFoundError,
    get_psych_profile,
    get_psych_settings,
    latest_psych_run,
    run_psych_profile,
    update_psych_settings,
)
from .person_profiles.psych.tier2 import TIER2_CAVEAT
from .person_profiles.service import ProfileNotFoundError, get_profile_settings
from .schemas_psych import (
    PsychConsentCreate,
    PsychConsentListRead,
    PsychConsentRead,
    PsychConsentWithdrawRead,
    PsychCopingRead,
    PsychFramingRead,
    PsychFrontierRunCreate,
    PsychFrontierRunRead,
    PsychIdiographicRead,
    PsychIpcTurnsRead,
    PsychJohariRead,
    PsychLoreRead,
    PsychNarrativeRead,
    PsychQuestionnaireCreate,
    PsychQuestionnaireListRead,
    PsychQuestionnaireRead,
    PsychRunCreate,
    PsychRunRead,
    PsychSettingsRead,
    PsychSettingsUpdate,
    PsychTier1Read,
    PsychTier2Read,
)

RANKING_QUERY_KEYS = frozenset(
    {"sort", "order", "rank", "ranking", "sort_by", "order_by", "rank_by"}
)
TIER1_KEYS = (
    "corpus_id",
    "snapshot_id",
    "participant_id",
    "run_id",
    "profile_off",
    "reason",
    "state",
    "density",
    "caps",
    "ipc",
    "ipc_pairs",
    "discourse",
    "discourse_hits",
    "pairs",
    "lexicon_manifests",
    "day_observables",
    "settings",
)


def reject_ranking_query(request: Request) -> None:
    keys = {key.lower() for key in request.query_params}
    if keys & RANKING_QUERY_KEYS:
        raise HTTPException(status_code=422, detail="sort_forbidden")


router = APIRouter(prefix="/api", tags=["psych"], dependencies=[Depends(reject_ranking_query)])


@contextmanager
def _http_errors() -> Iterator[None]:
    try:
        yield
    except HTTPException:
        raise
    except (PsychNotFoundError, FrontierNotFoundError, ProfileNotFoundError) as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except PsychConflictError as error:
        raise HTTPException(status_code=409, detail=error.code) from error
    except ConsentError as error:
        code = str(error)
        if code in {"participant_not_found", "consent_not_found"}:
            raise HTTPException(status_code=404, detail=code) from error
        if code == "consent_required":
            raise HTTPException(status_code=409, detail=code) from error
        raise HTTPException(status_code=422, detail=code) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except IntegrityError as error:
        raise HTTPException(status_code=409, detail="integrity_conflict") from error
    except (ValueError, TypeError, KeyError, OverflowError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


def _require_corpus(session: Session, corpus_id: str) -> Corpus:
    corpus = session.get(Corpus, corpus_id)
    if corpus is None:
        raise PsychNotFoundError("corpus_not_found")
    return corpus


def _require_snapshot(session: Session, corpus_id: str, snapshot_id: str) -> CorpusSnapshot:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        raise PsychNotFoundError("snapshot_not_found")
    return snapshot


def _require_finished_profile_run(
    session: Session, corpus_id: str, snapshot_id: str
) -> PersonProfileRun:
    _require_snapshot(session, corpus_id, snapshot_id)
    run = session.execute(
        select(PersonProfileRun)
        .where(
            PersonProfileRun.corpus_id == corpus_id,
            PersonProfileRun.snapshot_id == snapshot_id,
            PersonProfileRun.status == "done",
        )
        .order_by(PersonProfileRun.created_at.desc(), PersonProfileRun.id.desc())
    ).scalars().first()
    if run is None:
        raise PsychConflictError(
            "profile_run_required", "finished person_profile_runs row required"
        )
    return run


def _require_owned_consent(
    session: Session, corpus_id: str, participant_id: str, consent_id: str
) -> PersonConsent:
    row = session.get(PersonConsent, consent_id)
    if (
        row is None
        or row.corpus_id != corpus_id
        or row.participant_id != participant_id
    ):
        raise ConsentError("consent_not_found")
    if row.withdrawn_at is not None:
        raise ConsentError("consent_required")
    return row


def _frontier_payload(
    raw: dict[str, Any],
    *,
    participant_id: str,
    partner_id: str | None = None,
) -> dict[str, Any]:
    payload = dict(raw)
    payload["participant_id"] = participant_id
    if partner_id is not None:
        payload["partner_id"] = partner_id
    payload.setdefault("items", [])
    return payload


def _require_participant(session: Session, corpus_id: str, participant_id: str) -> Participant:
    participant = session.get(Participant, participant_id)
    if participant is None or participant.corpus_id != corpus_id:
        raise PsychNotFoundError("participant_not_found")
    return participant


def _is_reserved(
    session: Session,
    corpus_id: str,
    participant_id: str,
    snapshot_id: str | None,
) -> bool:
    stmt = select(PortraitTrial.id).where(
        PortraitTrial.corpus_id == corpus_id,
        PortraitTrial.participant_id == participant_id,
        PortraitTrial.state == "reserved",
    )
    if snapshot_id is not None:
        stmt = stmt.where(PortraitTrial.snapshot_id == snapshot_id)
    return session.execute(stmt).first() is not None


def _person_block(
    session: Session,
    corpus_id: str,
    snapshot_id: str | None,
    participant_id: str,
) -> dict[str, Any] | None:
    settings = get_profile_settings(session, corpus_id, participant_id)
    if settings["profile_off"]:
        return {"reason": "profile_off", "profile_off": True}
    if participant_id in excluded_participants(session, corpus_id):
        return {"reason": "excluded", "state": "excluded"}
    if _is_reserved(session, corpus_id, participant_id, snapshot_id):
        return {"reason": "reserved", "state": "reserved"}
    return None


def _refuse_hidden_write(
    session: Session, corpus_id: str, participant_id: str, snapshot_id: str | None = None
) -> None:
    _require_participant(session, corpus_id, participant_id)
    blocked = _person_block(session, corpus_id, snapshot_id, participant_id)
    if blocked is not None:
        raise HTTPException(status_code=409, detail=blocked["reason"])


def _tier1_payload(raw: dict[str, Any]) -> dict[str, Any]:
    payload = {key: raw.get(key) for key in TIER1_KEYS}
    for key in (
        "density",
        "caps",
        "discourse",
        "discourse_hits",
        "pairs",
        "ipc_pairs",
        "lexicon_manifests",
    ):
        if payload.get(key) is None:
            payload[key] = []
    payload.pop("tier2", None)
    payload.pop("lore", None)
    payload.pop("questionnaires", None)
    return payload


@router.get(
    "/corpora/{corpus_id}/psych/settings",
    response_model=PsychSettingsRead,
)
def read_psych_settings(
    corpus_id: str, session: Session = Depends(get_session)
) -> dict[str, Any]:
    with _http_errors():
        _require_corpus(session, corpus_id)
        return get_psych_settings(session, corpus_id)


@router.put(
    "/corpora/{corpus_id}/psych/settings",
    response_model=PsychSettingsRead,
)
def write_psych_settings(
    corpus_id: str,
    payload: PsychSettingsUpdate,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    with _http_errors():
        _require_corpus(session, corpus_id)
        updated = update_psych_settings(
            session,
            corpus_id,
            tier2_on=payload.tier2_on,
            llm_act_coding_on=payload.llm_act_coding_on,
            moral_discourse_others_on=payload.moral_discourse_others_on,
        )
        session.commit()
        return updated


@router.post(
    "/corpora/{corpus_id}/psych-runs",
    response_model=PsychRunRead,
)
def create_psych_run(
    corpus_id: str,
    payload: PsychRunCreate,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    with _http_errors():
        _require_corpus(session, corpus_id)
        result = run_psych_profile(session, corpus_id, payload.snapshot_id)
        session.commit()
        return result


@router.get(
    "/corpora/{corpus_id}/psych-runs",
    response_model=PsychRunRead,
)
def read_psych_runs(
    corpus_id: str,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    with _http_errors():
        _require_corpus(session, corpus_id)
        return latest_psych_run(session, corpus_id, snapshot_id)


@router.get(
    "/corpora/{corpus_id}/participants/{participant_id}/psych",
    response_model=PsychTier1Read,
)
def read_psych_tier1(
    corpus_id: str,
    participant_id: str,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    with _http_errors():
        _require_corpus(session, corpus_id)
        blocked = _person_block(session, corpus_id, snapshot_id, participant_id)
        if blocked is not None:
            return _tier1_payload(
                {
                    "corpus_id": corpus_id,
                    "snapshot_id": snapshot_id,
                    "participant_id": participant_id,
                    **blocked,
                    "density": [],
                    "caps": [],
                    "ipc": None,
                    "discourse": [],
                    "discourse_hits": [],
                    "pairs": [],
                    "ipc_pairs": [],
                    "lexicon_manifests": [],
                }
            )
        raw = get_psych_profile(session, corpus_id, snapshot_id, participant_id)
        return _tier1_payload(raw)


@router.get(
    "/corpora/{corpus_id}/participants/{participant_id}/psych/tier2",
    response_model=PsychTier2Read,
)
def read_psych_tier2(
    corpus_id: str,
    participant_id: str,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    with _http_errors():
        _require_corpus(session, corpus_id)
        blocked_person = _person_block(session, corpus_id, snapshot_id, participant_id)
        settings = get_psych_settings(session, corpus_id)
        if blocked_person is not None:
            blocked = blocked_person["reason"]
            return {
                "corpus_id": corpus_id,
                "snapshot_id": snapshot_id,
                "participant_id": participant_id,
                "run_id": None,
                "tier2_on": bool(settings["tier2_on"]),
                "state": blocked,
                "reason": blocked,
                "lenses": [],
                "caveat": TIER2_CAVEAT,
            }
        raw = get_psych_profile(session, corpus_id, snapshot_id, participant_id)
        blocked = raw.get("reason")
        if blocked in {"profile_off", "reserved", "excluded"}:
            return {
                "corpus_id": corpus_id,
                "snapshot_id": snapshot_id,
                "participant_id": participant_id,
                "run_id": raw.get("run_id"),
                "tier2_on": bool(settings["tier2_on"]),
                "state": blocked,
                "reason": blocked,
                "lenses": [],
                "caveat": TIER2_CAVEAT,
            }
        if not settings["tier2_on"]:
            return {
                "corpus_id": corpus_id,
                "snapshot_id": snapshot_id,
                "participant_id": participant_id,
                "run_id": raw.get("run_id"),
                "tier2_on": False,
                "state": "off",
                "reason": "off",
                "lenses": [],
                "caveat": TIER2_CAVEAT,
            }
        lenses = []
        for row in raw.get("tier2") or []:
            payload = dict(row.get("payload") or {})
            payload.pop("quadra", None)
            lenses.append({**row, "payload": payload})
        return {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot_id,
            "participant_id": participant_id,
            "run_id": raw.get("run_id"),
            "tier2_on": True,
            "state": "on",
            "lenses": lenses,
            "caveat": TIER2_CAVEAT,
        }


@router.get(
    "/corpora/{corpus_id}/participants/{participant_id}/psych/lore",
    response_model=PsychLoreRead,
)
def read_psych_lore(
    corpus_id: str,
    participant_id: str,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    with _http_errors():
        _require_corpus(session, corpus_id)
        blocked_person = _person_block(session, corpus_id, snapshot_id, participant_id)
        if blocked_person is not None:
            return {
                "corpus_id": corpus_id,
                "snapshot_id": snapshot_id,
                "participant_id": participant_id,
                "run_id": None,
                "reason": blocked_person["reason"],
                "items": [],
            }
        raw = get_psych_profile(session, corpus_id, snapshot_id, participant_id)
        blocked = raw.get("reason")
        return {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot_id,
            "participant_id": participant_id,
            "run_id": raw.get("run_id"),
            "reason": blocked,
            "items": []
            if blocked in {"profile_off", "reserved", "excluded"}
            else list(raw.get("lore") or []),
        }


@router.post(
    "/corpora/{corpus_id}/participants/{participant_id}/consents",
    response_model=PsychConsentRead,
)
def create_consent(
    corpus_id: str,
    participant_id: str,
    payload: PsychConsentCreate,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    with _http_errors():
        _require_corpus(session, corpus_id)
        _refuse_hidden_write(session, corpus_id, participant_id)
        result = grant_consent(
            session,
            corpus_id,
            participant_id,
            purpose=payload.purpose,
            text_version=payload.text_version,
            given_via=payload.given_via,
        )
        session.commit()
        return result


@router.get(
    "/corpora/{corpus_id}/participants/{participant_id}/psych/consents",
    response_model=PsychConsentListRead,
)
def list_psych_consents(
    corpus_id: str,
    participant_id: str,
    snapshot_id: str | None = Query(default=None, min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    with _http_errors():
        _require_corpus(session, corpus_id)
        _require_participant(session, corpus_id, participant_id)
        if snapshot_id is not None:
            _require_snapshot(session, corpus_id, snapshot_id)
        blocked = _person_block(session, corpus_id, snapshot_id, participant_id)
        if blocked is not None:
            return {
                "corpus_id": corpus_id,
                "participant_id": participant_id,
                "items": [],
                "active_consent_id": None,
                "reason": blocked["reason"],
            }
        rows = list(
            session.scalars(
                select(PersonConsent)
                .where(
                    PersonConsent.corpus_id == corpus_id,
                    PersonConsent.participant_id == participant_id,
                )
                .order_by(PersonConsent.given_at.desc(), PersonConsent.id.desc())
            )
        )
        items = [
            {
                "id": row.id,
                "instrument": row.purpose or "",
                "granted_at": row.given_at.isoformat() if row.given_at is not None else None,
                "withdrawn_at": (
                    row.withdrawn_at.isoformat() if row.withdrawn_at is not None else None
                ),
                "active": row.withdrawn_at is None,
            }
            for row in rows
        ]
        active_consent_id = next((item["id"] for item in items if item["active"]), None)
        return {
            "corpus_id": corpus_id,
            "participant_id": participant_id,
            "items": items,
            "active_consent_id": active_consent_id,
        }


@router.post(
    "/corpora/{corpus_id}/consents/{consent_id}/withdraw",
    response_model=PsychConsentWithdrawRead,
)
def withdraw_consent_route(
    corpus_id: str,
    consent_id: str,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    with _http_errors():
        _require_corpus(session, corpus_id)
        row = session.get(PersonConsent, consent_id)
        if row is None or row.corpus_id != corpus_id:
            raise ConsentError("consent_not_found")
        result = withdraw_consent(session, corpus_id, row.participant_id, consent_id)
        session.commit()
        return result


@router.post(
    "/corpora/{corpus_id}/participants/{participant_id}/questionnaires",
    response_model=PsychQuestionnaireRead,
)
def create_questionnaire(
    corpus_id: str,
    participant_id: str,
    payload: PsychQuestionnaireCreate,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    with _http_errors():
        _require_corpus(session, corpus_id)
        _refuse_hidden_write(session, corpus_id, participant_id)
        _require_owned_consent(session, corpus_id, participant_id, payload.consent_id)
        result = score_questionnaire(
            session,
            corpus_id,
            participant_id,
            payload.consent_id,
            payload.instrument,
            payload.answers,
        )
        session.commit()
        return result


@router.get(
    "/corpora/{corpus_id}/participants/{participant_id}/questionnaires",
    response_model=PsychQuestionnaireListRead,
)
def list_questionnaires(
    corpus_id: str,
    participant_id: str,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    with _http_errors():
        _require_corpus(session, corpus_id)
        _require_snapshot(session, corpus_id, snapshot_id)
        blocked = _person_block(session, corpus_id, snapshot_id, participant_id)
        if blocked is not None:
            return {
                "corpus_id": corpus_id,
                "participant_id": participant_id,
                "reason": blocked["reason"],
                "items": [],
            }
        items = read_questionnaires(session, corpus_id, participant_id)
        return {
            "corpus_id": corpus_id,
            "participant_id": participant_id,
            "items": items,
        }


@router.post(
    "/corpora/{corpus_id}/psych/frontier/runs",
    response_model=PsychFrontierRunRead,
)
def create_frontier_run(
    corpus_id: str,
    payload: PsychFrontierRunCreate,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    with _http_errors():
        _require_corpus(session, corpus_id)
        _require_finished_profile_run(session, corpus_id, payload.snapshot_id)
        result = run_psych_frontier(
            session,
            corpus_id,
            payload.snapshot_id,
            n_boot=payload.n_boot,
            enforce_floors=payload.enforce_floors,
        )
        session.commit()
        return result


@router.get(
    "/corpora/{corpus_id}/participants/{participant_id}/psych/idiographic",
    response_model=PsychIdiographicRead,
)
def read_idiographic(
    corpus_id: str,
    participant_id: str,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    with _http_errors():
        _require_corpus(session, corpus_id)
        return _frontier_payload(
            get_idio_network(session, corpus_id, snapshot_id, participant_id),
            participant_id=participant_id,
        )


@router.get(
    "/corpora/{corpus_id}/participants/{participant_id}/psych/narrative",
    response_model=PsychNarrativeRead,
)
def read_narrative(
    corpus_id: str,
    participant_id: str,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    with _http_errors():
        _require_corpus(session, corpus_id)
        return _frontier_payload(
            get_narrative(session, corpus_id, snapshot_id, participant_id),
            participant_id=participant_id,
        )


@router.get(
    "/corpora/{corpus_id}/participants/{participant_id}/psych/coping",
    response_model=PsychCopingRead,
)
def read_coping(
    corpus_id: str,
    participant_id: str,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    with _http_errors():
        _require_corpus(session, corpus_id)
        return _frontier_payload(
            get_coping(session, corpus_id, snapshot_id, participant_id),
            participant_id=participant_id,
        )


@router.get(
    "/corpora/{corpus_id}/participants/{participant_id}/psych/framing",
    response_model=PsychFramingRead,
)
def read_framing(
    corpus_id: str,
    participant_id: str,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    with _http_errors():
        _require_corpus(session, corpus_id)
        return _frontier_payload(
            get_framing(session, corpus_id, snapshot_id, participant_id),
            participant_id=participant_id,
        )


@router.get(
    "/corpora/{corpus_id}/participants/{participant_id}/psych/johari",
    response_model=PsychJohariRead,
)
def read_johari(
    corpus_id: str,
    participant_id: str,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    with _http_errors():
        _require_corpus(session, corpus_id)
        return _frontier_payload(
            get_johari(session, corpus_id, snapshot_id, participant_id),
            participant_id=participant_id,
        )


@router.get(
    "/corpora/{corpus_id}/participants/{participant_id}/psych/ipc-turns",
    response_model=PsychIpcTurnsRead,
)
def read_ipc_turns(
    corpus_id: str,
    participant_id: str,
    snapshot_id: str = Query(min_length=1, max_length=36),
    partner_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    with _http_errors():
        _require_corpus(session, corpus_id)
        return _frontier_payload(
            get_ipc_turns(session, corpus_id, snapshot_id, participant_id, partner_id),
            participant_id=participant_id,
            partner_id=partner_id,
        )
