"""Thin FastAPI router for the default-off experimental laboratory (V-EL-5)."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .database import get_session
from .epistemic.barnum import SnapshotTurn, load_snapshot_turns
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
    LabNotFoundError,
    person_is_suppressed,
    require_lab_enabled,
    require_snapshot,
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
from .models import (
    Conversation,
    LabBtScore,
    LabClinicalWindow,
    LabCognitiveIndicator,
    LabCsdWindow,
    LabRankEstimate,
    LabSensitivityRow,
    Message,
    MessageRevision,
    SnapshotMessageRevision,
    now_utc,
)
from .schemas_lab import (
    LabArchetypesRead,
    LabBradleyTerryRead,
    LabClinicalRead,
    LabCognitiveRead,
    LabCsdRead,
    LabEvidenceRead,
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


def _entropy_norm(values: list[float]) -> float | None:
    cleaned = [float(item) for item in values if item is not None]
    if len(cleaned) < 2:
        return None
    total = sum(abs(item) for item in cleaned)
    if total <= 0.0:
        return 0.0
    probs = [abs(item) / total for item in cleaned]
    entropy = -sum(p * math.log(p) for p in probs if p > 0.0)
    denom = math.log(len(probs))
    if denom <= 0.0:
        return 0.0
    return max(0.0, min(1.0, entropy / denom))


def _card_split_half_stability(
    turns: tuple[SnapshotTurn, ...] | list[SnapshotTurn],
    *,
    participant_id: str | None,
    evidence: Any,
) -> float | None:
    observed_ids = {
        str(raw.get("message_id"))
        for raw in _walk_span_dicts(evidence)
        if raw.get("message_id")
    }
    if not observed_ids:
        return None
    eligible = [
        turn
        for turn in turns
        if turn.sender_id is not None
        and (participant_id is None or turn.sender_id == participant_id)
    ]
    if len(eligible) < 2:
        return None
    mid = len(eligible) // 2
    early = eligible[:mid] or eligible[:1]
    late = eligible[mid:] or eligible[-1:]

    def _rate(chunk: list[SnapshotTurn]) -> float:
        if not chunk:
            return 0.0
        hits = sum(1 for turn in chunk if turn.message_id in observed_ids)
        return hits / len(chunk)

    early_rate = _rate(early)
    late_rate = _rate(late)
    if early_rate == 0.0 and late_rate == 0.0:
        return None
    denom = max(early_rate, late_rate, 1e-9)
    return float(1.0 - abs(early_rate - late_rate) / denom)


def _forcing_metadata(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    participant_id: str | None,
    item: dict[str, Any],
    *,
    turns: Any | None = None,
) -> dict[str, Any]:
    resolved_turns = turns if turns is not None else load_snapshot_turns(
        session, corpus_id, snapshot_id
    )
    numeric = [
        item.get(key)
        for key in (
            "effect",
            "value",
            "observed_delta",
            "shrunk_theta",
            "raw_rate",
            "var_window",
            "acf_window",
            "boot_low",
            "boot_high",
        )
        if isinstance(item.get(key), (int, float))
    ]
    item["split_half_stability"] = _card_split_half_stability(
        resolved_turns,
        participant_id=participant_id,
        evidence=item.get("evidence"),
    )
    item["entropy_norm"] = _entropy_norm([float(value) for value in numeric])
    item["H_norm"] = item["entropy_norm"]
    return item


def _enrich_lab_payload(
    session: Session, corpus_id: str, snapshot_id: str | None, payload: Any
) -> Any:
    if not isinstance(payload, dict) or snapshot_id is None:
        return payload
    items = payload.get("items")
    if isinstance(items, list):
        turns = load_snapshot_turns(session, corpus_id, snapshot_id)
        enriched = []
        for item in items:
            if isinstance(item, dict):
                enriched.append(
                    _forcing_metadata(
                        session,
                        corpus_id,
                        snapshot_id,
                        item.get("participant_id"),
                        dict(item),
                        turns=turns,
                    )
                )
            else:
                enriched.append(item)
        payload = dict(payload)
        payload["items"] = enriched
        if enriched and isinstance(enriched[0], dict):
            payload["split_half_stability"] = enriched[0].get("split_half_stability")
            payload["entropy_norm"] = enriched[0].get("entropy_norm")
            payload["H_norm"] = enriched[0].get("H_norm")
    return payload


def _invoke[T](
    session: Session,
    work: Callable[[], T],
    *,
    commit: bool = False,
    corpus_id: str | None = None,
    snapshot_id: str | None = None,
) -> T:
    try:
        result = work()
        if corpus_id is not None:
            result = _enrich_lab_payload(session, corpus_id, snapshot_id, result)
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


_LAB_CARD_TABLES: tuple[tuple[Any, str], ...] = (
    (LabClinicalWindow, "clinical_signals"),
    (LabCognitiveIndicator, "cognitive_complexity"),
    (LabSensitivityRow, "sensitivity_triggers"),
    (LabRankEstimate, "comparative_rankings"),
    (LabCsdWindow, "csd_patterns"),
    (LabBtScore, "bradley_terry"),
)


def _walk_span_dicts(raw: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(raw, dict):
        if raw.get("message_id") and raw.get("revision_id"):
            found.append(raw)
        for value in raw.values():
            found.extend(_walk_span_dicts(value))
    elif isinstance(raw, list):
        for item in raw:
            found.extend(_walk_span_dicts(item))
    return found


def _pinned_lab_text(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    message_id: str,
    revision_id: str,
) -> str | None:
    return session.execute(
        select(MessageRevision.text)
        .join(Message, Message.id == MessageRevision.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(
            SnapshotMessageRevision,
            (SnapshotMessageRevision.revision_id == MessageRevision.id)
            & (SnapshotMessageRevision.message_id == Message.id)
            & (SnapshotMessageRevision.snapshot_id == snapshot_id),
        )
        .where(
            Message.id == message_id,
            MessageRevision.id == revision_id,
            MessageRevision.message_id == Message.id,
            Conversation.corpus_id == corpus_id,
            SnapshotMessageRevision.snapshot_id == snapshot_id,
        )
    ).scalar_one_or_none()


def _lab_card_row(
    session: Session, corpus_id: str, snapshot_id: str, card_id: str
) -> tuple[Any, str] | None:
    for model, submodule in _LAB_CARD_TABLES:
        row = session.get(model, card_id)
        if row is None:
            continue
        if row.corpus_id != corpus_id or row.snapshot_id != snapshot_id:
            raise LabNotFoundError("card_not_found")
        return row, submodule
    return None


def read_lab_evidence(
    session: Session, corpus_id: str, snapshot_id: str, card_id: str
) -> dict[str, Any]:
    require_lab_enabled(session, corpus_id)
    require_snapshot(session, corpus_id, snapshot_id)
    found = _lab_card_row(session, corpus_id, snapshot_id, card_id)
    if found is None:
        raise LabNotFoundError("card_not_found")
    row, submodule = found
    require_submodule(session, corpus_id, submodule)
    participant_id = getattr(row, "participant_id", None)
    if participant_id and person_is_suppressed(
        session, corpus_id, snapshot_id, str(participant_id)
    ):
        raise LabNotFoundError("card_suppressed")
    items: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int, int]] = set()
    for raw in _walk_span_dicts(getattr(row, "evidence", None)):
        message_id = str(raw.get("message_id") or "")
        revision_id = str(raw.get("revision_id") or "")
        text = _pinned_lab_text(session, corpus_id, snapshot_id, message_id, revision_id)
        if text is None:
            continue
        try:
            span_start = int(raw["span_start"]) if raw.get("span_start") is not None else 0
            span_end = (
                int(raw["span_end"]) if raw.get("span_end") is not None else len(text)
            )
        except (TypeError, ValueError):
            continue
        if span_start < 0 or span_end > len(text) or span_start >= span_end:
            continue
        key = (message_id, revision_id, span_start, span_end)
        if key in seen:
            continue
        seen.add(key)
        items.append(
            {
                "message_id": message_id,
                "revision_id": revision_id,
                "span_start": span_start,
                "span_end": span_end,
                "text": text,
            }
        )
    turns = load_snapshot_turns(session, corpus_id, snapshot_id)
    meta = _forcing_metadata(
        session,
        corpus_id,
        snapshot_id,
        str(participant_id) if participant_id else None,
        {
            "effect": getattr(row, "effect", None),
            "value": getattr(row, "value", None),
            "observed_delta": getattr(row, "observed_delta", None),
            "shrunk_theta": getattr(row, "shrunk_theta", None),
            "raw_rate": getattr(row, "raw_rate", None),
            "var_window": getattr(row, "var_window", None),
            "acf_window": getattr(row, "acf_window", None),
            "boot_low": getattr(row, "boot_low", None),
            "boot_high": getattr(row, "boot_high", None),
            "evidence": getattr(row, "evidence", None),
        },
        turns=turns,
    )
    return {
        "card_id": card_id,
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "submodule": submodule,
        "items": items,
        "split_half_stability": meta.get("split_half_stability"),
        "entropy_norm": meta.get("entropy_norm"),
        "H_norm": meta.get("H_norm"),
    }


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

    return _invoke(
        session, work, corpus_id=corpus_id, snapshot_id=snapshot_id
    )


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

    return _invoke(
        session, work, corpus_id=corpus_id, snapshot_id=snapshot_id
    )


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

    return _invoke(
        session, work, corpus_id=corpus_id, snapshot_id=snapshot_id
    )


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

    return _invoke(
        session, work, corpus_id=corpus_id, snapshot_id=snapshot_id
    )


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

    return _invoke(
        session, work, corpus_id=corpus_id, snapshot_id=snapshot_id
    )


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

    return _invoke(
        session, work, corpus_id=corpus_id, snapshot_id=snapshot_id
    )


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

    return _invoke(
        session, work, corpus_id=corpus_id, snapshot_id=snapshot_id
    )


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

    return _invoke(
        session, work, corpus_id=corpus_id, snapshot_id=snapshot_id
    )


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

    return _invoke(
        session, work, corpus_id=corpus_id, snapshot_id=snapshot_id
    )


@router.get(
    "/corpora/{corpus_id}/experimental-lab/evidence/{card_id}",
    response_model=LabEvidenceRead,
)
def read_lab_card_evidence(
    corpus_id: str,
    card_id: str,
    snapshot_id: str | None = Query(default=None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    def work() -> dict[str, Any]:
        return read_lab_evidence(
            session, corpus_id, _require_snapshot_id(snapshot_id), card_id
        )

    return _invoke(session, work)
