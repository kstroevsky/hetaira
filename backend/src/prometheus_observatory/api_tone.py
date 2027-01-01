"""Thin FastAPI router for Chat-Tone reads and Anti-Barnum challenge packets."""

from __future__ import annotations

import base64
import json
from collections import Counter
from datetime import datetime
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .annotation_workbench import CENSUS_PROTOCOL, AnnotationWorkbenchService
from .database import get_session
from .epistemic.barnum import profile_off_ids, reserved_ids
from .epistemic.packets import EpistemicScopeError, build_challenge_packet
from .epistemic.reviews import CognitiveForcingError, record_review, review_history
from .excluded_people import excluded_participants
from .models import (
    AnnotationSet,
    Conversation,
    Corpus,
    CorpusSnapshot,
    GoldTaskJudgment,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageRevision,
)
from .models_shared import LlmJobQueue
from .models_tone import (
    ReactionGlossEntry,
    SnapshotFrameFact,
    SnapshotIronyPair,
    SnapshotReactionCascade,
    SnapshotReplyOpportunity,
    SnapshotSignUse,
    SnapshotVoiceFact,
)
from .schemas_tone import (
    EpistemicPacketCreate,
    EpistemicReviewWrite,
    ToneCensusCarryRequest,
    ToneCensusSetRequest,
    ToneChangeQuery,
    ToneChangeRequest,
    ToneDictionaryWrite,
    ToneFactsBuildRequest,
    ToneModelLaneRequest,
    TonePlayCuesRequest,
    ToneReactionGlossWrite,
    ToneVal02ScheduleRequest,
)
from .snapshot_facts import _as_utc
from .snapshot_reactors import reaction_names
from .tone.arcs import day_cue_counts, talk_arcs
from .tone.cascades import snapshot_reaction_cascades
from .tone.census import (
    carry_readings,
    census_publication_state,
    compute_val02_agreement,
    expand_census_lottery,
    latest_census_set,
    readings_for_label,
    schedule_val02_reread,
    snapshot_tone_facts_ready,
)
from .tone.change import census_label_period_bounds, compare_cue_periods, placebo_cue_change
from .tone.chill import snapshot_reply_opportunities, talk_chills
from .tone.compute import (
    RULES_VERSION_TONE_FACTS,
    ComputeOwnershipError,
    ToneRunConflict,
    build_tone_facts_incremental,
    get_watermark,
)
from .tone.facts import play_cues
from .tone.follow_ups import after_act_outcomes
from .tone.frames import topic_frames
from .tone.lsm import linguistic_style_matching
from .tone.model_lane import (
    ModelLaneDisabled,
    ModelLaneUnavailable,
    assert_loopback_endpoint,
    lane_status,
    load_census_gold_readings,
    refuse_weight_download,
    run_model_lane,
)
from .tone.phrases import _rows, catchphrases, lexical_lifecycle, rituals, stories
from .tone.quantify import census_share, single_message_badge
from .tone.reactions import (
    community_reaction_cards,
    create_reaction_gloss,
    person_reactions,
)
from .tone.shapes import talk_shapes
from .tone.shifts import lemma_shifts
from .tone.signs import list_glosses, person_expression, put_gloss, sign_card
from .tone.stance import pair_signs
from .tone.stickers import sticker_cards
from .tone.voice import snapshot_irony_pairs, snapshot_voice_facts

router = APIRouter(prefix="/api", tags=["tone"])

_RANKING_KEYS = frozenset(
    {"sort", "order", "rank", "ranking", "order_by", "sort_by", "rank_by"}
)
_RANKING_VALUES = frozenset({"person", "people", "participant", "sender"})
_NOT_FOUND_MARKERS = (
    "not found",
    "not_found",
    "foreign",
    "snapshot_not_found",
    "claim_not_found",
    "packet_not_found",
    "claim_foreign",
    "packet_foreign",
)
_CONFLICT_MARKERS = (
    "tone_facts",
    "requires populated",
    "already running",
    "own-07",
    "model lane",
)


def _refuse_person_ranking(request: Request) -> None:
    for key, value in request.query_params.multi_items():
        folded_key = key.casefold()
        folded_val = value.casefold()
        if folded_key == "rank_by":
            raise HTTPException(422, "sort=person is refused")
        if folded_key in _RANKING_KEYS and (
            folded_val in _RANKING_VALUES or "person" in folded_val
        ):
            raise HTTPException(422, "sort=person is refused")
        if "sort" in folded_key and "person" in folded_val:
            raise HTTPException(422, "sort=person is refused")
        if folded_key in {"sort_person", "rank_people", "person_rank"}:
            raise HTTPException(422, "sort=person is refused")


def _require_corpus(session: Session, corpus_id: str) -> Corpus:
    corpus = session.get(Corpus, corpus_id)
    if corpus is None:
        raise HTTPException(404, "corpus not found")
    return corpus


def _require_snapshot(session: Session, corpus_id: str, snapshot_id: str) -> CorpusSnapshot:
    _require_corpus(session, corpus_id)
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        raise HTTPException(404, "snapshot not found")
    return snapshot


def _require_participant(session: Session, corpus_id: str, participant_id: str) -> Participant:
    person = session.get(Participant, participant_id)
    if person is None or person.corpus_id != corpus_id:
        raise HTTPException(404, "participant not found")
    return person


def _require_facts(session: Session, corpus_id: str, snapshot_id: str) -> None:
    if not snapshot_tone_facts_ready(session, corpus_id, snapshot_id):
        raise HTTPException(409, "tone facts required")


def _hidden_person_ids(session: Session, corpus_id: str, snapshot_id: str) -> set[str]:
    return (
        set(profile_off_ids(session, corpus_id))
        | set(reserved_ids(session, corpus_id, snapshot_id))
        | set(excluded_participants(session, corpus_id))
    )


def _visible_glosses(items: list[dict[str, Any]], hidden: set[str]) -> list[dict[str, Any]]:
    visible: list[dict[str, Any]] = []
    for item in items:
        participant_id = item.get("participant_id")
        if participant_id is not None and participant_id in hidden:
            continue
        visible.append(item)
    return visible


def _require_snapshot_messages(
    session: Session, corpus_id: str, snapshot_id: str, message_ids: list[str]
) -> None:
    wanted = list(dict.fromkeys(message_ids))
    if not wanted:
        raise HTTPException(422, "message_ids must be non-empty")
    found = {
        message_id
        for (message_id,) in session.execute(
            select(Message.id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(
                SnapshotMessageRevision,
                SnapshotMessageRevision.message_id == Message.id,
            )
            .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
            .where(
                Message.id.in_(wanted),
                SnapshotMessageRevision.snapshot_id == snapshot_id,
                SnapshotMessageRevision.message_id == Message.id,
                Conversation.corpus_id == corpus_id,
                CorpusSnapshot.corpus_id == corpus_id,
            )
        )
    }
    if found != set(wanted):
        raise HTTPException(404, "message not found")


def _validate_evidence_spans(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    spans: list[dict[str, Any]],
) -> None:
    for span in spans:
        message_id = span.get("message_id")
        revision_id = span.get("revision_id")
        start = span.get("start_codepoint")
        end = span.get("end_codepoint")
        row = session.execute(
            select(MessageRevision.text)
            .join(Message, Message.id == MessageRevision.message_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(
                SnapshotMessageRevision,
                (SnapshotMessageRevision.message_id == Message.id)
                & (SnapshotMessageRevision.revision_id == MessageRevision.id),
            )
            .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
            .where(
                Message.id == message_id,
                MessageRevision.id == revision_id,
                MessageRevision.message_id == Message.id,
                SnapshotMessageRevision.snapshot_id == snapshot_id,
                Conversation.corpus_id == corpus_id,
                CorpusSnapshot.corpus_id == corpus_id,
            )
        ).first()
        if row is None:
            raise HTTPException(404, "evidence span not found")
        text = row[0] or ""
        if (
            type(start) is not int
            or type(end) is not int
            or start < 0
            or end <= start
            or end > len(text)
        ):
            raise HTTPException(422, "invalid codepoint span")


_PERSON_STRATA_KEYS = {
    "common_strata",
    "dropped_before_strata",
    "dropped_after_strata",
    "decisive_strata",
}
_PERSON_RATE_KEYS = {
    "stratum_key",
    "rate_before",
    "rate_after",
    "rate_before_pp",
    "rate_after_pp",
    "rate_diff_pp",
}


def _prof05_sanitize(value: Any) -> Any:
    """PROF-05: never expose per-person Kitagawa strata or rates."""
    if isinstance(value, list):
        cleaned_list = []
        for item in value:
            if isinstance(item, dict) and "stratum_key" in item:
                continue
            cleaned_list.append(_prof05_sanitize(item))
        return cleaned_list
    if not isinstance(value, dict):
        return value
    cleaned: dict[str, Any] = {}
    for key, item in value.items():
        if key in _PERSON_STRATA_KEYS:
            if key == "common_strata" and isinstance(item, list):
                cleaned["strata_count"] = len(item)
            continue
        if key in _PERSON_RATE_KEYS:
            continue
        cleaned[key] = _prof05_sanitize(item)
    return cleaned


def _public_form12b(bounds: Any) -> Any:
    if not isinstance(bounds, dict):
        return bounds
    return _prof05_sanitize(bounds)


def _cap_census_share(
    share: dict[str, Any] | None, publication: dict[str, Any]
) -> dict[str, Any] | None:
    if share is None:
        return None
    capped = dict(share)
    if int(publication.get("reading_count") or 0) >= 400 and not publication.get(
        "val02_verified"
    ):
        capped["published"] = False
        capped["capped_until_val02"] = True
    return capped


def _public_change(result: dict[str, Any]) -> dict[str, Any]:
    kitagawa = result.get("kitagawa") if isinstance(result.get("kitagawa"), dict) else {}
    comparison = result.get("comparison") if isinstance(result.get("comparison"), dict) else {}
    common = kitagawa.get("common_strata") if isinstance(kitagawa, dict) else None
    strata_count = len(common) if isinstance(common, list) else 0
    return {
        "status": result.get("status"),
        "reason": result.get("reason"),
        "cue": result.get("cue"),
        "form": result.get("form"),
        "stratum": result.get("stratum"),
        "unresolved_for_cues": result.get("unresolved_for_cues"),
        "null_senders_dropped": result.get("null_senders_dropped"),
        "within_stratum": kitagawa.get("within_context_change") if kitagawa else None,
        "compositional": kitagawa.get("composition_change") if kitagawa else None,
        "total_diff": (
            kitagawa.get("total_common_change")
            if kitagawa
            else comparison.get("total_change")
        ),
        "common_support_share": {
            "before": kitagawa.get("common_support_share_before") if kitagawa else None,
            "after": kitagawa.get("common_support_share_after") if kitagawa else None,
        },
        "manski_bounds": result.get("manski") or comparison.get("missingness_bounds"),
        "strata_count": strata_count,
        "form12b_label_bounds": _public_form12b(result.get("form12b_label_bounds")),
        "form11_placebo": result.get("form11_placebo"),
        "nine_rulers": result.get("nine_rulers"),
    }


def _run_tone_change(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    cue_name: str,
    before_start: datetime,
    before_end: datetime,
    after_start: datetime,
    after_end: datetime,
    stratum: str,
    event_at: datetime | None = None,
    label: str = "шутка",
    task: str = "tone_key",
) -> dict[str, Any]:
    query = ToneChangeQuery(
        snapshot_id=snapshot_id,
        cue_name=cue_name,
        before_start=before_start,
        before_end=before_end,
        after_start=after_start,
        after_end=after_end,
        stratum=stratum if stratum in {"person", "topic"} else "person",
        event_at=event_at,
        label=label,
        task=task,
    )
    if stratum not in {"person", "topic"}:
        raise ValueError("unknown stratum")
    result = compare_cue_periods(
        session,
        corpus_id,
        snapshot_id,
        cue_name=query.cue_name,
        before_start=query.before_start,
        before_end=query.before_end,
        after_start=query.after_start,
        after_end=query.after_end,
        stratum=query.stratum,
    )
    event = query.event_at or query.after_start
    try:
        placebo = placebo_cue_change(
            session,
            corpus_id,
            snapshot_id,
            cue_name=query.cue_name,
            event_at=event,
        )
    except ValueError:
        placebo = {
            "status": "unavailable",
            "reason": "placebo_unavailable",
            "form": "FORM-11",
            "cue": query.cue_name,
        }
    bounds = census_label_period_bounds(
        session,
        corpus_id,
        snapshot_id,
        before_start=query.before_start,
        before_end=query.before_end,
        after_start=query.after_start,
        after_end=query.after_end,
        task=query.task,
        label=query.label,
    )
    public = _public_change(result)
    public["form11_placebo"] = placebo
    public["nine_rulers"] = placebo.get("rulers")
    public["form12b_label_bounds"] = _public_form12b(bounds)
    return public


def _map_error(error: Exception) -> HTTPException:
    if isinstance(error, HTTPException):
        return error
    if isinstance(error, CognitiveForcingError):
        return HTTPException(422, str(error) or "cognitive_forcing_required")
    if isinstance(error, (LookupError, ComputeOwnershipError)):
        return HTTPException(404, "resource not found")
    if isinstance(error, (ToneRunConflict, ModelLaneDisabled, ModelLaneUnavailable)):
        return HTTPException(409, "tone prerequisite missing")
    if isinstance(error, (httpx.HTTPError, OSError, TimeoutError)):
        return HTTPException(409, "model lane unavailable")
    text = str(error).casefold()
    if isinstance(error, EpistemicScopeError):
        if any(marker in text for marker in _NOT_FOUND_MARKERS):
            return HTTPException(404, "resource not found")
        return HTTPException(422, "invalid epistemic request")
    if isinstance(error, IntegrityError):
        return HTTPException(409, "integrity_conflict")
    if isinstance(error, ValueError):
        if any(marker in text for marker in _NOT_FOUND_MARKERS):
            return HTTPException(404, "resource not found")
        if any(marker in text for marker in _CONFLICT_MARKERS):
            return HTTPException(409, "tone prerequisite missing")
        if "span" in text or "codepoint" in text:
            return HTTPException(422, "invalid codepoint span")
        return HTTPException(422, "invalid tone request")
    if isinstance(error, (TypeError, KeyError, OverflowError)):
        return HTTPException(422, "invalid tone request")
    raise error


def _encode_cursor(parts: list[str]) -> str:
    raw = json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str, size: int) -> list[str]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except (ValueError, json.JSONDecodeError, UnicodeError) as error:
        raise HTTPException(422, "invalid_cursor") from error
    if (
        not isinstance(payload, list)
        or len(payload) != size
        or not all(isinstance(item, str) for item in payload)
    ):
        raise HTTPException(422, "invalid_cursor")
    return payload


def _page_after_cursor(
    items: list[dict[str, Any]],
    *,
    keys: tuple[str, ...],
    cursor: str | None,
    limit: int | None,
) -> tuple[list[dict[str, Any]], str | None, bool]:
    start = 0
    if cursor is not None:
        marker = tuple(_decode_cursor(cursor, len(keys)))
        found = False
        for index, item in enumerate(items):
            current = tuple(str(item[key]) for key in keys)
            if current > marker:
                start = index
                found = True
                break
        if not found:
            start = len(items)
    sliced = items[start:]
    if limit is None:
        return sliced, None, False
    page = sliced[:limit]
    has_more = len(sliced) > limit
    next_cursor = None
    if has_more and page:
        next_cursor = _encode_cursor([str(page[-1][key]) for key in keys])
    return page, next_cursor, has_more


def _envelope(corpus_id: str, snapshot_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        **payload,
        "message_badges": [],
        "form01": single_message_badge(""),
    }


def _commit(session: Session) -> None:
    session.commit()


def _derived_rows_exist(
    session: Session, model: type, corpus_id: str, snapshot_id: str
) -> bool:
    row = session.execute(
        select(model.snapshot_id).where(
            model.corpus_id == corpus_id,
            model.snapshot_id == snapshot_id,
        )
    ).first()
    return row is not None


@router.post("/corpora/{corpus_id}/tone/facts/build")
def build_tone_facts_route(
    corpus_id: str,
    payload: ToneFactsBuildRequest,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _refuse_person_ranking(request)
    _require_snapshot(session, corpus_id, payload.snapshot_id)
    try:
        result = build_tone_facts_incremental(
            session,
            corpus_id,
            payload.snapshot_id,
            hardware_tier=payload.hardware_tier,
        )
        _commit(session)
    except Exception as error:
        session.rollback()
        raise _map_error(error) from error
    return _envelope(corpus_id, payload.snapshot_id, result)


@router.post("/corpora/{corpus_id}/tone/build")
def tone_build_alias(
    corpus_id: str,
    payload: ToneFactsBuildRequest,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    return build_tone_facts_route(corpus_id, payload, request, session)


@router.get("/corpora/{corpus_id}/tone/overview")
def tone_overview(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    annotation_set_id: str | None = Query(default=None, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _refuse_person_ranking(request)
    _require_snapshot(session, corpus_id, snapshot_id)
    _require_facts(session, corpus_id, snapshot_id)
    coverage = reaction_names(session, snapshot_id)
    cues = day_cue_counts(session, corpus_id, snapshot_id)
    share: dict[str, Any] | None = None
    reading_count = 0
    if annotation_set_id:
        annotation_set = session.get(AnnotationSet, annotation_set_id)
        if (
            annotation_set is None
            or annotation_set.corpus_id != corpus_id
            or annotation_set.snapshot_id != snapshot_id
        ):
            raise HTTPException(404, "annotation set not found")
        cells = readings_for_label(session, annotation_set_id, "tone_key", "шутка")
        reading_count = sum(item["n"] for item in cells.values())
        share = census_share(cells, reading_count=reading_count)
    publication = census_publication_state(
        session,
        corpus_id,
        snapshot_id,
        reading_count=reading_count,
        annotation_set_id=annotation_set_id,
    )
    share = _cap_census_share(share, publication)
    census_payload = share or {
        "published": False,
        "state": "unread",
        "method": "form03",
        "classify_and_count_used": False,
    }
    census_payload = {
        **census_payload,
        "val02_verified": publication["val02_verified"],
        "census_stage": publication["census_stage"],
        "display_cap_notice": publication["display_cap_notice"],
        "val02_status": publication["val02_status"],
        "val02_positive_agreement": publication["val02_positive_agreement"],
        "val02_n_repeats": publication["val02_n_repeats"],
        "val02_ready_at": publication["val02_ready_at"],
    }
    return _envelope(
        corpus_id,
        snapshot_id,
        {
            "census": census_payload,
            "cue_counts": cues,
            "coverage": {
                "named": coverage.get("named", 0),
                "total": coverage.get("total", 0),
            },
            "reading_count": reading_count,
            "val02_status": publication["val02_status"],
            "val02_positive_agreement": publication["val02_positive_agreement"],
            "val02_n_repeats": publication["val02_n_repeats"],
            "val02_ready_at": publication["val02_ready_at"],
            "val02_verified": publication["val02_verified"],
            "census_stage": publication["census_stage"],
            "display_cap_notice": publication["display_cap_notice"],
            "publish_state": publication["census_stage"],
        },
    )


@router.post("/corpora/{corpus_id}/tone/census/sets")
def create_census_set(
    corpus_id: str,
    payload: ToneCensusSetRequest,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _refuse_person_ranking(request)
    _require_snapshot(session, corpus_id, payload.snapshot_id)
    _require_facts(session, corpus_id, payload.snapshot_id)
    try:
        existing = session.scalar(
            select(AnnotationSet).where(
                AnnotationSet.corpus_id == corpus_id,
                AnnotationSet.snapshot_id == payload.snapshot_id,
                AnnotationSet.name == payload.name,
            )
        )
        if (
            existing is not None
            and (existing.sampling_spec or {}).get("judgment_protocol") == CENSUS_PROTOCOL
            and payload.target_size > int(existing.target_size or 0)
        ):
            created = expand_census_lottery(
                session,
                corpus_id,
                payload.snapshot_id,
                existing.id,
                target_size=payload.target_size,
            )
            _commit(session)
        else:
            created = AnnotationWorkbenchService(session).create_set(
                corpus_id=corpus_id,
                snapshot_id=payload.snapshot_id,
                name=payload.name,
                target_size=payload.target_size,
                codebook_key="tone-ru",
                codebook_version="0.2.0",
                seed=payload.seed,
                required_tasks=payload.required_tasks,
                judgment_protocol=CENSUS_PROTOCOL,
            )
    except Exception as error:
        session.rollback()
        raise _map_error(error) from error
    return {
        "corpus_id": corpus_id,
        "snapshot_id": payload.snapshot_id,
        "annotation_set_id": created.id,
        "name": created.name,
        "target_size": created.target_size,
        "status": created.status,
        "strategy": created.sampling_spec.get("strategy"),
    }


def _census_reading_counts(session: Session, annotation_set_ids: list[str]) -> dict[str, int]:
    counts = {set_id: 0 for set_id in annotation_set_ids}
    if not annotation_set_ids:
        return counts
    rows = session.execute(
        select(GoldTaskJudgment.annotation_set_id, func.count())
        .where(
            GoldTaskJudgment.annotation_set_id.in_(annotation_set_ids),
            GoldTaskJudgment.task == "tone_key",
            GoldTaskJudgment.slot == "FINAL",
            GoldTaskJudgment.status != "NOT_ANNOTATED",
        )
        .group_by(GoldTaskJudgment.annotation_set_id)
    )
    for set_id, count in rows:
        counts[str(set_id)] = int(count)
    return counts


def _iso_created(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _as_utc(value).isoformat()


@router.get("/corpora/{corpus_id}/tone/census/sets")
def list_census_sets(
    corpus_id: str,
    request: Request,
    snapshot_id: str | None = Query(default=None, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _refuse_person_ranking(request)
    if snapshot_id:
        _require_snapshot(session, corpus_id, snapshot_id)
    else:
        _require_corpus(session, corpus_id)
    statement = select(AnnotationSet).where(AnnotationSet.corpus_id == corpus_id)
    if snapshot_id:
        statement = statement.where(AnnotationSet.snapshot_id == snapshot_id)
    rows = list(
        session.scalars(
            statement.order_by(AnnotationSet.created_at.desc(), AnnotationSet.id.desc())
        )
    )
    census_rows = []
    for row in rows:
        spec = row.sampling_spec if isinstance(row.sampling_spec, dict) else {}
        if spec.get("judgment_protocol") != CENSUS_PROTOCOL:
            continue
        census_rows.append(row)
    reading_counts = _census_reading_counts(session, [row.id for row in census_rows])
    items = [
        {
            "id": row.id,
            "snapshot_id": row.snapshot_id,
            "status": row.status,
            "reading_count": reading_counts.get(row.id, 0),
            "created_at": _iso_created(row.created_at),
        }
        for row in census_rows
    ]
    return {
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "items": items,
        "latest_set_id": items[0]["id"] if items else None,
    }


@router.post("/corpora/{corpus_id}/tone/census")
def census_alias(
    corpus_id: str,
    payload: ToneCensusSetRequest,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    return create_census_set(corpus_id, payload, request, session)


@router.get("/corpora/{corpus_id}/tone/census/shares")
def census_shares(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    annotation_set_id: str = Query(min_length=1, max_length=36),
    task: str = Query(default="tone_key", min_length=1, max_length=40),
    label: str = Query(default="шутка", min_length=1, max_length=80),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _refuse_person_ranking(request)
    _require_snapshot(session, corpus_id, snapshot_id)
    _require_facts(session, corpus_id, snapshot_id)
    annotation_set = session.get(AnnotationSet, annotation_set_id)
    if (
        annotation_set is None
        or annotation_set.corpus_id != corpus_id
        or annotation_set.snapshot_id != snapshot_id
    ):
        raise HTTPException(404, "annotation set not found")
    cells = readings_for_label(session, annotation_set_id, task, label)
    reading_count = sum(item["n"] for item in cells.values())
    share = census_share(cells, reading_count=reading_count)
    publication = census_publication_state(
        session,
        corpus_id,
        snapshot_id,
        reading_count=reading_count,
        annotation_set_id=annotation_set_id,
    )
    share = _cap_census_share(share, publication) or share
    share = {
        **share,
        "val02_verified": publication["val02_verified"],
        "census_stage": publication["census_stage"],
        "display_cap_notice": publication["display_cap_notice"],
    }
    return _envelope(
        corpus_id,
        snapshot_id,
        {
            "annotation_set_id": annotation_set_id,
            "cells": cells,
            "share": share,
            "val02_status": publication["val02_status"],
            "val02_positive_agreement": publication["val02_positive_agreement"],
            "val02_n_repeats": publication["val02_n_repeats"],
            "val02_ready_at": publication["val02_ready_at"],
            "val02_verified": publication["val02_verified"],
            "census_stage": publication["census_stage"],
            "display_cap_notice": publication["display_cap_notice"],
            "publish_state": publication["census_stage"],
        },
    )


@router.get("/corpora/{corpus_id}/tone/census")
def census_overview(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    annotation_set_id: str | None = Query(default=None, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _refuse_person_ranking(request)
    _require_snapshot(session, corpus_id, snapshot_id)
    _require_facts(session, corpus_id, snapshot_id)
    chosen_id = annotation_set_id
    if chosen_id is None:
        latest = latest_census_set(session, corpus_id, snapshot_id)
        chosen_id = None if latest is None else latest.id
    reading_count = 0
    share: dict[str, Any] | None = None
    cells = None
    if chosen_id:
        annotation_set = session.get(AnnotationSet, chosen_id)
        if (
            annotation_set is None
            or annotation_set.corpus_id != corpus_id
            or annotation_set.snapshot_id != snapshot_id
        ):
            raise HTTPException(404, "annotation set not found")
        cells = readings_for_label(session, chosen_id, "tone_key", "шутка")
        reading_count = sum(item["n"] for item in cells.values())
        share = census_share(cells, reading_count=reading_count)
    publication = census_publication_state(
        session,
        corpus_id,
        snapshot_id,
        reading_count=reading_count,
        annotation_set_id=chosen_id,
    )
    share = _cap_census_share(share, publication)
    return _envelope(
        corpus_id,
        snapshot_id,
        {
            "annotation_set_id": chosen_id,
            "cells": cells,
            "share": share,
            "reading_count": reading_count,
            **{
                key: publication[key]
                for key in (
                    "val02_status",
                    "val02_positive_agreement",
                    "val02_n_repeats",
                    "val02_ready_at",
                    "val02_verified",
                    "census_stage",
                    "display_cap_notice",
                )
            },
            "publish_state": publication["census_stage"],
        },
    )


@router.post("/corpora/{corpus_id}/tone/census/val02/schedule")
def schedule_val02(
    corpus_id: str,
    payload: ToneVal02ScheduleRequest,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _refuse_person_ranking(request)
    _require_snapshot(session, corpus_id, payload.snapshot_id)
    try:
        result = schedule_val02_reread(
            session,
            corpus_id,
            payload.snapshot_id,
            source_set_id=payload.source_set_id,
            sample_size=payload.sample_size,
            min_delay_days=payload.min_delay_days,
            seed=payload.seed,
        )
        _commit(session)
    except Exception as error:
        session.rollback()
        raise _map_error(error) from error
    agreement = compute_val02_agreement(session, corpus_id, payload.snapshot_id)
    return {
        "corpus_id": corpus_id,
        "snapshot_id": payload.snapshot_id,
        **result,
        "val02_status": agreement["val02_status"],
        "val02_ready_at": agreement["val02_ready_at"],
    }


@router.get("/corpora/{corpus_id}/tone/census/val02")
def read_val02(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    annotation_set_id: str | None = Query(default=None, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _refuse_person_ranking(request)
    _require_snapshot(session, corpus_id, snapshot_id)
    try:
        agreement = compute_val02_agreement(
            session,
            corpus_id,
            snapshot_id,
            reread_set_id=annotation_set_id,
        )
    except Exception as error:
        raise _map_error(error) from error
    return _envelope(corpus_id, snapshot_id, agreement)


def _latest_corpus_snapshot(session: Session, corpus_id: str) -> CorpusSnapshot | None:
    return session.scalar(
        select(CorpusSnapshot)
        .where(CorpusSnapshot.corpus_id == corpus_id)
        .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
    )


def _snapshots_conversation_external_ids(
    session: Session, corpus_id: str, snapshot_ids: list[str]
) -> set[str]:
    if not snapshot_ids:
        return set()
    rows = session.scalars(
        select(Conversation.external_id)
        .join(Message, Message.conversation_id == Conversation.id)
        .join(
            SnapshotMessageRevision,
            SnapshotMessageRevision.message_id == Message.id,
        )
        .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
        .where(
            SnapshotMessageRevision.snapshot_id.in_(snapshot_ids),
            CorpusSnapshot.corpus_id == corpus_id,
            Conversation.corpus_id == corpus_id,
            MessageRevision.message_id == Message.id,
        )
        .distinct()
    )
    return {str(item) for item in rows}


def _old_corpus_carry_snapshot_ids(session: Session, old_corpus_id: str) -> list[str]:
    snapshot_ids = [
        str(item)
        for item in session.scalars(
            select(AnnotationSet.snapshot_id)
            .where(AnnotationSet.corpus_id == old_corpus_id)
            .distinct()
        )
    ]
    if snapshot_ids:
        return snapshot_ids
    latest = _latest_corpus_snapshot(session, old_corpus_id)
    return [] if latest is None else [latest.id]


@router.post("/corpora/{corpus_id}/tone/census/carry")
def census_carry(
    corpus_id: str,
    payload: ToneCensusCarryRequest,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _refuse_person_ranking(request)
    _require_snapshot(session, corpus_id, payload.snapshot_id)
    _require_corpus(session, payload.old_corpus_id)
    if payload.old_corpus_id != corpus_id and not payload.confirm_cross_corpus:
        raise HTTPException(422, "carry_confirmation_required")
    old_chats = _snapshots_conversation_external_ids(
        session,
        payload.old_corpus_id,
        _old_corpus_carry_snapshot_ids(session, payload.old_corpus_id),
    )
    new_chats = _snapshots_conversation_external_ids(
        session, corpus_id, [payload.snapshot_id]
    )
    if not (old_chats & new_chats):
        raise HTTPException(409, "archive_mismatch")
    try:
        result = carry_readings(
            session,
            payload.old_corpus_id,
            corpus_id,
            target_snapshot_id=payload.snapshot_id,
        )
        _commit(session)
    except Exception as error:
        session.rollback()
        raise _map_error(error) from error
    return {
        "corpus_id": corpus_id,
        "snapshot_id": payload.snapshot_id,
        "old_corpus_id": payload.old_corpus_id,
        **result,
    }


@router.get("/corpora/{corpus_id}/tone/census/{set_id}")
def census_set_alias(
    corpus_id: str,
    set_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    task: str = Query(default="tone_key", min_length=1, max_length=40),
    label: str = Query(default="шутка", min_length=1, max_length=80),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    return census_shares(
        corpus_id,
        request,
        snapshot_id,
        set_id,
        task,
        label,
        session,
    )


@router.get("/corpora/{corpus_id}/tone/signs")
def list_signs(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _refuse_person_ranking(request)
    _require_snapshot(session, corpus_id, snapshot_id)
    _require_facts(session, corpus_id, snapshot_id)
    rows = session.execute(
        select(SnapshotSignUse.sign_key, SnapshotSignUse.sign_kind, func.count())
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotSignUse.snapshot_id)
        .where(
            SnapshotSignUse.corpus_id == corpus_id,
            SnapshotSignUse.snapshot_id == snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
        )
        .group_by(SnapshotSignUse.sign_key, SnapshotSignUse.sign_kind)
        .order_by(SnapshotSignUse.sign_key, SnapshotSignUse.sign_kind)
    )
    items = [
        {"sign_key": key, "sign_kind": kind, "uses": int(count)}
        for key, kind, count in rows
    ]
    return _envelope(corpus_id, snapshot_id, {"items": items})


@router.get("/corpora/{corpus_id}/tone/signs/{sign_key}")
def read_sign(
    corpus_id: str,
    sign_key: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    person: str | None = Query(default=None, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _refuse_person_ranking(request)
    _require_snapshot(session, corpus_id, snapshot_id)
    _require_facts(session, corpus_id, snapshot_id)
    if not sign_key.strip():
        raise HTTPException(422, "invalid sign key")
    card = sign_card(session, corpus_id, snapshot_id, sign_key)
    hidden = _hidden_person_ids(session, corpus_id, snapshot_id)
    card = {**card, "glosses": _visible_glosses(list(card.get("glosses") or []), hidden)}
    person_payload = None
    if person is not None:
        _require_participant(session, corpus_id, person)
        person_payload = person_expression(session, corpus_id, snapshot_id, person)
        if person_payload.get("reason") == "not_found":
            raise HTTPException(404, "participant not found")
    return _envelope(
        corpus_id,
        snapshot_id,
        {"card": card, "person": person_payload},
    )


@router.post("/corpora/{corpus_id}/tone/dictionary")
def write_dictionary(
    corpus_id: str,
    payload: ToneDictionaryWrite,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _refuse_person_ranking(request)
    _require_snapshot(session, corpus_id, payload.snapshot_id)
    if payload.participant_id is not None:
        _require_participant(session, corpus_id, payload.participant_id)
    _validate_evidence_spans(
        session,
        corpus_id,
        payload.snapshot_id,
        [span.model_dump() for span in payload.evidence],
    )
    try:
        entry = put_gloss(
            session,
            corpus_id,
            payload.sign_key,
            payload.gloss,
            [span.model_dump() for span in payload.evidence],
            participant_id=payload.participant_id,
        )
        _commit(session)
    except Exception as error:
        session.rollback()
        raise _map_error(error) from error
    return {
        "id": entry.id,
        "corpus_id": corpus_id,
        "snapshot_id": payload.snapshot_id,
        "sign_key": entry.sign_key,
        "gloss": entry.gloss,
        "participant_id": entry.participant_id,
        "supersedes_id": entry.supersedes_id,
        "status": entry.status,
    }


@router.get("/corpora/{corpus_id}/tone/dictionary")
def read_dictionary(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    sign_key: str | None = Query(default=None, max_length=120),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _refuse_person_ranking(request)
    _require_snapshot(session, corpus_id, snapshot_id)
    items = _visible_glosses(
        list_glosses(session, corpus_id, sign_key),
        _hidden_person_ids(session, corpus_id, snapshot_id),
    )
    return {"corpus_id": corpus_id, "snapshot_id": snapshot_id, "items": items}


def _read_ready(
    session: Session, corpus_id: str, snapshot_id: str, request: Request
) -> None:
    _refuse_person_ranking(request)
    _require_snapshot(session, corpus_id, snapshot_id)
    _require_facts(session, corpus_id, snapshot_id)


@router.get("/corpora/{corpus_id}/tone/phrases")
def tone_phrases(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _read_ready(session, corpus_id, snapshot_id, request)
    shared_rows = _rows(session, corpus_id, snapshot_id)
    return _envelope(
        corpus_id,
        snapshot_id,
        {
            "catchphrases": catchphrases(
                session, corpus_id, snapshot_id, rows=shared_rows
            ),
            "rituals": rituals(session, corpus_id, snapshot_id, rows=shared_rows),
            "stories": stories(session, corpus_id, snapshot_id, rows=shared_rows),
            "lexical_lifecycle": lexical_lifecycle(
                session, corpus_id, snapshot_id, rows=shared_rows
            ),
        },
    )


@router.get("/corpora/{corpus_id}/tone/arcs")
def tone_arcs(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _read_ready(session, corpus_id, snapshot_id, request)
    return _envelope(corpus_id, snapshot_id, talk_arcs(session, corpus_id, snapshot_id))


@router.get("/corpora/{corpus_id}/tone/follow-ups")
def tone_follow_ups(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _read_ready(session, corpus_id, snapshot_id, request)
    return _envelope(
        corpus_id, snapshot_id, after_act_outcomes(session, corpus_id, snapshot_id)
    )


@router.get("/corpora/{corpus_id}/tone/change")
def tone_change(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    cue_name: str = Query(min_length=1, max_length=40),
    before_start: datetime = Query(),
    before_end: datetime = Query(),
    after_start: datetime = Query(),
    after_end: datetime = Query(),
    stratum: str = Query(default="person", max_length=16),
    event_at: datetime | None = Query(default=None),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _read_ready(session, corpus_id, snapshot_id, request)
    try:
        result = _run_tone_change(
            session,
            corpus_id,
            snapshot_id,
            cue_name=cue_name,
            before_start=before_start,
            before_end=before_end,
            after_start=after_start,
            after_end=after_end,
            stratum=stratum,
            event_at=event_at,
        )
    except Exception as error:
        raise _map_error(error) from error
    return _envelope(corpus_id, snapshot_id, result)


@router.post("/corpora/{corpus_id}/tone/change")
def tone_change_post(
    corpus_id: str,
    payload: ToneChangeRequest,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _read_ready(session, corpus_id, payload.snapshot_id, request)
    try:
        result = _run_tone_change(
            session,
            corpus_id,
            payload.snapshot_id,
            cue_name=payload.cue_name,
            before_start=payload.before_start,
            before_end=payload.before_end,
            after_start=payload.after_start,
            after_end=payload.after_end,
            stratum=payload.stratum,
            event_at=payload.event_at,
            label=payload.label,
            task=payload.task,
        )
    except Exception as error:
        raise _map_error(error) from error
    return _envelope(corpus_id, payload.snapshot_id, result)


@router.get("/corpora/{corpus_id}/tone/lsm")
def tone_lsm(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _read_ready(session, corpus_id, snapshot_id, request)
    return _envelope(
        corpus_id, snapshot_id, linguistic_style_matching(session, corpus_id, snapshot_id)
    )


@router.get("/corpora/{corpus_id}/tone/reactions")
def tone_reactions(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _read_ready(session, corpus_id, snapshot_id, request)
    try:
        cards = community_reaction_cards(session, corpus_id, snapshot_id)
    except Exception as error:
        raise _map_error(error) from error
    return _envelope(corpus_id, snapshot_id, cards)


@router.get("/corpora/{corpus_id}/tone/reactions/{reaction_key}")
def tone_reaction_card(
    corpus_id: str,
    reaction_key: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    person: str | None = Query(default=None, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _read_ready(session, corpus_id, snapshot_id, request)
    if not reaction_key.strip():
        raise HTTPException(422, "invalid reaction key")
    try:
        cards = community_reaction_cards(
            session, corpus_id, snapshot_id, reaction_key=reaction_key
        )
        person_payload = None
        if person is not None:
            _require_participant(session, corpus_id, person)
            person_payload = person_reactions(session, corpus_id, snapshot_id, person)
    except Exception as error:
        raise _map_error(error) from error
    return _envelope(
        corpus_id,
        snapshot_id,
        {"community": cards, "person": person_payload, "reaction_key": reaction_key},
    )


def _gloss_row(row: ReactionGlossEntry) -> dict[str, Any]:
    return {
        "id": row.id,
        "sign_key": row.sign_key,
        "gloss": row.gloss,
        "participant_id": row.participant_id,
        "ironic_flag": row.ironic_flag,
        "evidence": row.evidence,
        "supersedes_id": row.supersedes_id,
        "status": row.status,
    }


@router.post("/corpora/{corpus_id}/tone/reaction-glosses")
def write_reaction_gloss(
    corpus_id: str,
    payload: ToneReactionGlossWrite,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _refuse_person_ranking(request)
    _require_snapshot(session, corpus_id, payload.snapshot_id)
    if payload.participant_id is not None:
        _require_participant(session, corpus_id, payload.participant_id)
    _validate_evidence_spans(
        session,
        corpus_id,
        payload.snapshot_id,
        [span.model_dump() for span in payload.evidence],
    )
    try:
        row = create_reaction_gloss(
            session,
            corpus_id,
            sign_key=payload.sign_key,
            gloss=payload.gloss,
            evidence=[span.model_dump() for span in payload.evidence],
            participant_id=payload.participant_id,
            ironic_flag=payload.ironic_flag,
        )
        _commit(session)
    except Exception as error:
        session.rollback()
        raise _map_error(error) from error
    return {"corpus_id": corpus_id, "snapshot_id": payload.snapshot_id, **_gloss_row(row)}


@router.get("/corpora/{corpus_id}/tone/reaction-glosses")
def read_reaction_glosses(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    sign_key: str | None = Query(default=None, max_length=120),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _refuse_person_ranking(request)
    _require_snapshot(session, corpus_id, snapshot_id)
    query = select(ReactionGlossEntry).where(ReactionGlossEntry.corpus_id == corpus_id)
    if sign_key is not None:
        query = query.where(ReactionGlossEntry.sign_key == sign_key)
    rows = list(
        session.scalars(query.order_by(ReactionGlossEntry.sign_key, ReactionGlossEntry.id))
    )
    return {
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "items": _visible_glosses(
            [_gloss_row(row) for row in rows],
            _hidden_person_ids(session, corpus_id, snapshot_id),
        ),
    }


@router.post("/corpora/{corpus_id}/tone/play-cues")
def tone_play_cues(
    corpus_id: str,
    payload: TonePlayCuesRequest,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _refuse_person_ranking(request)
    _require_snapshot(session, corpus_id, payload.snapshot_id)
    _require_facts(session, corpus_id, payload.snapshot_id)
    _require_snapshot_messages(
        session, corpus_id, payload.snapshot_id, payload.message_ids
    )
    bits = play_cues(session, corpus_id, payload.snapshot_id, payload.message_ids)
    return {
        "corpus_id": corpus_id,
        "snapshot_id": payload.snapshot_id,
        "cues": bits,
    }


@router.get("/corpora/{corpus_id}/tone/voices")
def tone_voices(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _read_ready(session, corpus_id, snapshot_id, request)
    if not _derived_rows_exist(session, SnapshotVoiceFact, corpus_id, snapshot_id):
        snapshot_voice_facts(session, corpus_id, snapshot_id)
        _commit(session)
    rows = session.execute(
        select(SnapshotVoiceFact.voice_kind, func.count())
        .where(
            SnapshotVoiceFact.corpus_id == corpus_id,
            SnapshotVoiceFact.snapshot_id == snapshot_id,
        )
        .group_by(SnapshotVoiceFact.voice_kind)
        .order_by(SnapshotVoiceFact.voice_kind)
    )
    counts = {kind: int(count) for kind, count in rows}
    total = sum(counts.values())
    owner_rows = session.scalar(
        select(func.count())
        .select_from(SnapshotVoiceFact)
        .where(
            SnapshotVoiceFact.corpus_id == corpus_id,
            SnapshotVoiceFact.snapshot_id == snapshot_id,
            SnapshotVoiceFact.voice_basis == "owner",
        )
    )
    enriched = int(owner_rows or 0) > 0
    shares = {
        kind: (count / total if total else 0.0) for kind, count in counts.items()
    }
    return _envelope(
        corpus_id,
        snapshot_id,
        {
            "counts": counts,
            "shares": shares,
            "form": "FORM-22",
            "measurement_basis": (
                "census_enriched_form03" if enriched else "cue_counts"
            ),
            "published_as_census_share": False if not enriched else None,
        },
    )


@router.get("/corpora/{corpus_id}/tone/irony-pairs")
def tone_irony_pairs(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    limit: int | None = Query(default=None, ge=1, le=5000),
    cursor: str | None = None,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _read_ready(session, corpus_id, snapshot_id, request)
    if not _derived_rows_exist(session, SnapshotIronyPair, corpus_id, snapshot_id):
        snapshot_irony_pairs(session, corpus_id, snapshot_id)
        _commit(session)
    hidden = _hidden_person_ids(session, corpus_id, snapshot_id)
    rows = list(
        session.scalars(
            select(SnapshotIronyPair)
            .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotIronyPair.snapshot_id)
            .where(
                SnapshotIronyPair.corpus_id == corpus_id,
                SnapshotIronyPair.snapshot_id == snapshot_id,
                CorpusSnapshot.corpus_id == corpus_id,
            )
            .order_by(SnapshotIronyPair.message_id, SnapshotIronyPair.next_message_id)
        )
    )
    senders = {
        message_id: sender_id
        for message_id, sender_id in session.execute(
            select(Message.id, Message.sender_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(
                SnapshotMessageRevision,
                SnapshotMessageRevision.message_id == Message.id,
            )
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot_id,
                SnapshotMessageRevision.message_id == Message.id,
                Conversation.corpus_id == corpus_id,
            )
        )
    }
    items: list[dict[str, Any]] = []
    confirmed = 0
    owner_read_count = 0
    unread_candidate_count = 0
    for row in rows:
        first_sender = senders.get(row.message_id)
        next_sender = senders.get(row.next_message_id)
        if first_sender in hidden or next_sender in hidden:
            continue
        if row.owner_collision is None:
            unread_candidate_count += 1
        else:
            owner_read_count += 1
            if row.owner_collision is True:
                confirmed += 1
        items.append(
            {
                "message_id": row.message_id,
                "next_message_id": row.next_message_id,
                "revision_id": row.revision_id,
                "candidate": row.candidate,
                "owner_collision": row.owner_collision,
                "repair_outcome": row.repair_outcome,
                "state": row.state,
            }
        )
    total = len(items)
    page, next_cursor, has_more = _page_after_cursor(
        items,
        keys=("message_id", "next_message_id"),
        cursor=cursor,
        limit=limit,
    )
    return _envelope(
        corpus_id,
        snapshot_id,
        {
            "items": page,
            "candidate_count": total,
            "owner_confirmed_count": confirmed,
            "owner_read_count": owner_read_count,
            "unread_candidate_count": unread_candidate_count,
            "owner_confirmed_rate": (
                None if owner_read_count == 0 else confirmed / owner_read_count
            ),
            "form": "FORM-23",
            "next_cursor": next_cursor,
            "has_more": has_more,
        },
    )


@router.get("/corpora/{corpus_id}/tone/frames")
def tone_frames(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _read_ready(session, corpus_id, snapshot_id, request)
    frames = topic_frames(session, corpus_id, snapshot_id)
    _commit(session)
    owner_frames = session.scalar(
        select(func.count())
        .select_from(SnapshotFrameFact)
        .where(
            SnapshotFrameFact.corpus_id == corpus_id,
            SnapshotFrameFact.snapshot_id == snapshot_id,
            SnapshotFrameFact.frame_basis == "owner",
        )
    )
    enriched = int(owner_frames or 0) > 0
    return _envelope(
        corpus_id,
        snapshot_id,
        {
            "topics": frames,
            "form": "FORM-24",
            "measurement_basis": (
                "census_enriched_form03" if enriched else "cue_counts"
            ),
            "published_as_census_share": False if not enriched else None,
        },
    )


@router.get("/corpora/{corpus_id}/tone/chills")
def tone_chills(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _read_ready(session, corpus_id, snapshot_id, request)
    if not _derived_rows_exist(session, SnapshotReplyOpportunity, corpus_id, snapshot_id):
        snapshot_reply_opportunities(session, corpus_id, snapshot_id)
        _commit(session)
    items = talk_chills(session, corpus_id, snapshot_id)
    return _envelope(
        corpus_id,
        snapshot_id,
        {
            "items": items,
            "candidate_count": len(items),
            "form": "FORM-29",
            "calibration_status": "uncalibrated_candidates",
            "threshold_calibrated": False,
            "published_as_rate": False,
        },
    )


@router.get("/corpora/{corpus_id}/tone/shapes")
def tone_shapes(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _read_ready(session, corpus_id, snapshot_id, request)
    items = talk_shapes(session, corpus_id, snapshot_id)
    _commit(session)
    return _envelope(corpus_id, snapshot_id, {"items": items, "form": "FORM-26"})


@router.get("/corpora/{corpus_id}/tone/shifts")
def tone_shifts(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    encoder_enabled: bool = Query(default=False),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _read_ready(session, corpus_id, snapshot_id, request)
    items = lemma_shifts(
        session, corpus_id, snapshot_id, encoder_enabled=encoder_enabled
    )
    _commit(session)
    return _envelope(corpus_id, snapshot_id, {"items": items, "form": "FORM-25"})


@router.get("/corpora/{corpus_id}/tone/stickers")
def tone_stickers(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _read_ready(session, corpus_id, snapshot_id, request)
    payload = {**sticker_cards(session, corpus_id, snapshot_id), "form": "FORM-31"}
    return _envelope(corpus_id, snapshot_id, payload)


@router.get("/corpora/{corpus_id}/tone/cascades")
def tone_cascades(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _read_ready(session, corpus_id, snapshot_id, request)
    if not _derived_rows_exist(session, SnapshotReactionCascade, corpus_id, snapshot_id):
        snapshot_reaction_cascades(session, corpus_id, snapshot_id)
        _commit(session)
    rows = list(
        session.scalars(
            select(SnapshotReactionCascade).where(
                SnapshotReactionCascade.corpus_id == corpus_id,
                SnapshotReactionCascade.snapshot_id == snapshot_id,
            )
        )
    )
    counts = Counter()
    for row in rows:
        counts["messages"] += 1
        counts["named_reactions"] += int(row.named_reactions or 0)
        if row.cascade:
            counts["cascades"] += 1
        if row.reaction_then_text:
            counts["reaction_then_text"] += 1
        if row.reaction_then_edit:
            counts["reaction_then_edit"] += 1
    return _envelope(
        corpus_id,
        snapshot_id,
        {"counts": dict(counts), "form": "FORM-32"},
    )


@router.get("/corpora/{corpus_id}/tone/stance")
def tone_stance(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    src: str | None = Query(default=None, max_length=36),
    dst: str | None = Query(default=None, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _read_ready(session, corpus_id, snapshot_id, request)
    if (src is None) != (dst is None):
        raise HTTPException(422, "stance requires both src and dst")
    if src is None or dst is None:
        return _envelope(
            corpus_id,
            snapshot_id,
            {"state": "unavailable", "reason": "pair_required"},
        )
    _require_participant(session, corpus_id, src)
    _require_participant(session, corpus_id, dst)
    hidden = _hidden_person_ids(session, corpus_id, snapshot_id)
    if src in hidden or dst in hidden:
        excluded = set(excluded_participants(session, corpus_id))
        off_ids = set(profile_off_ids(session, corpus_id))
        reserved = set(reserved_ids(session, corpus_id, snapshot_id))
        reason = "reserved"
        if src in excluded or dst in excluded:
            reason = "excluded"
        elif src in off_ids or dst in off_ids:
            reason = "profile_off"
        elif src in reserved or dst in reserved:
            reason = "reserved"
        return _envelope(
            corpus_id,
            snapshot_id,
            {
                "state": "suppressed",
                "reason": reason,
                "hard_pos": 0,
                "hard_neg": 0,
                "weak_pos": 0,
                "weak_neg": 0,
                "unresolved": 0,
            },
        )
    return _envelope(
        corpus_id, snapshot_id, pair_signs(session, corpus_id, snapshot_id, src, dst)
    )


@router.get("/corpora/{corpus_id}/tone/compute/status")
def tone_compute_status(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    limit: int | None = Query(default=None, ge=1, le=5000),
    jobs_limit: int | None = Query(default=None, ge=1, le=5000),
    cursor: str | None = None,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _refuse_person_ranking(request)
    _require_snapshot(session, corpus_id, snapshot_id)
    try:
        watermark = get_watermark(
            session, corpus_id, snapshot_id, "tone_facts", RULES_VERSION_TONE_FACTS
        )
    except Exception as error:
        raise _map_error(error) from error
    status_rows = session.execute(
        select(LlmJobQueue.status, func.count())
        .where(
            LlmJobQueue.corpus_id == corpus_id,
            LlmJobQueue.snapshot_id == snapshot_id,
        )
        .group_by(LlmJobQueue.status)
        .order_by(LlmJobQueue.status)
    )
    by_status = {str(status): int(count) for status, count in status_rows}
    total = sum(by_status.values())
    page_limit = jobs_limit if jobs_limit is not None else limit
    jobs_payload: list[dict[str, Any]] | None = None
    next_cursor = None
    has_more = False
    if page_limit is not None or cursor is not None:
        job_rows = list(
            session.scalars(
                select(LlmJobQueue)
                .where(
                    LlmJobQueue.corpus_id == corpus_id,
                    LlmJobQueue.snapshot_id == snapshot_id,
                )
                .order_by(LlmJobQueue.created_at, LlmJobQueue.id)
            )
        )
        serialized = [
            {
                "id": job.id,
                "lane": job.lane,
                "message_id": job.message_id,
                "revision_id": job.revision_id,
                "status": job.status,
                "attempt": job.attempt,
                "created_at": _as_utc(job.created_at).isoformat(),
            }
            for job in job_rows
        ]
        jobs_payload, next_cursor, has_more = _page_after_cursor(
            serialized,
            keys=("created_at", "id"),
            cursor=cursor,
            limit=page_limit,
        )
        if page_limit is None:
            next_cursor = None
            has_more = False
    queue_payload: dict[str, Any] = {
        "total": total,
        "by_status": by_status,
    }
    if jobs_payload is not None:
        queue_payload["jobs"] = jobs_payload
    return {
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "facts_ready": snapshot_tone_facts_ready(session, corpus_id, snapshot_id),
        "watermark": None
        if watermark is None
        else {
            "id": watermark.id,
            "lane": watermark.lane,
            "status": watermark.status,
            "rules_version": watermark.rules_version,
            "hardware_tier": watermark.hardware_tier,
        },
        "llm_queue": queue_payload,
        "model_lane": lane_status(own_07_enabled=False),
        "next_cursor": next_cursor,
        "has_more": has_more,
    }


@router.post("/corpora/{corpus_id}/tone/model-lane/run")
def tone_model_lane_run(
    corpus_id: str,
    payload: ToneModelLaneRequest,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _refuse_person_ranking(request)
    _require_snapshot(session, corpus_id, payload.snapshot_id)
    if not payload.own_07_enabled:
        raise HTTPException(409, "model lane is off")
    try:
        refuse_weight_download(payload.model_id)
        assert_loopback_endpoint(payload.endpoint)
    except ValueError as error:
        raise HTTPException(422, "invalid model lane request") from error
    _require_facts(session, corpus_id, payload.snapshot_id)
    rows = session.execute(
        select(Message.id, MessageRevision.text)
        .join(
            SnapshotMessageRevision,
            SnapshotMessageRevision.message_id == Message.id,
        )
        .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
        .where(
            SnapshotMessageRevision.snapshot_id == payload.snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
            SnapshotMessageRevision.message_id == Message.id,
        )
    )
    messages = [{"message_id": message_id, "text": text} for message_id, text in rows]
    gold = load_census_gold_readings(session, corpus_id, payload.snapshot_id)
    try:
        result = run_model_lane(
            messages,
            own_07_enabled=True,
            endpoint=payload.endpoint,
            census_readings=gold,
            seed=payload.seed,
            model_id=payload.model_id,
            session=session,
            corpus_id=corpus_id,
            snapshot_id=payload.snapshot_id,
        )
        _commit(session)
    except Exception as error:
        session.rollback()
        if isinstance(error, (ModelLaneUnavailable, httpx.HTTPError, OSError, TimeoutError)):
            raise HTTPException(409, "model lane unavailable") from error
        mapped = _map_error(error)
        if mapped.status_code == 422 and not isinstance(error, ValueError):
            raise HTTPException(409, "model lane unavailable") from error
        raise mapped from error
    return {
        "corpus_id": corpus_id,
        "snapshot_id": payload.snapshot_id,
        "status": result.get("status"),
        "enabled": result.get("enabled"),
        "aggregate": result.get("aggregate"),
        "message_badges": [],
        "printed_next_to_message": False,
        "guess_count": len(result.get("guesses") or []),
        "census_gold_count": result.get("census_gold_count"),
        "model05_passed": result.get("model05_passed"),
        "range_reduction_pct": result.get("range_reduction_pct"),
        "error_gap_pp": result.get("error_gap_pp"),
        "model05": result.get("model05"),
    }


def _preserve_span_text(raw: Any) -> Any:
    if isinstance(raw, list):
        return [_preserve_span_text(item) for item in raw]
    if not isinstance(raw, dict):
        return raw
    payload = dict(raw)
    if "spans" in payload:
        payload["spans"] = _preserve_span_text(payload.get("spans"))
    if "text" in raw:
        payload["text"] = raw.get("text")
    return payload


def _span_revision_ids(raw: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(raw, list):
        for item in raw:
            found.update(_span_revision_ids(item))
        return found
    if not isinstance(raw, dict):
        return found
    revision_id = raw.get("revision_id")
    if isinstance(revision_id, str) and revision_id:
        found.add(revision_id)
    if "spans" in raw:
        found.update(_span_revision_ids(raw.get("spans")))
    return found


def _snapshot_revision_texts(
    session: Session, corpus_id: str, snapshot_id: str, revision_ids: set[str]
) -> dict[str, str]:
    if not revision_ids:
        return {}
    rows = session.execute(
        select(MessageRevision.id, MessageRevision.text)
        .join(Message, Message.id == MessageRevision.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(
            SnapshotMessageRevision,
            (SnapshotMessageRevision.message_id == Message.id)
            & (SnapshotMessageRevision.revision_id == MessageRevision.id),
        )
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
        .where(
            MessageRevision.id.in_(revision_ids),
            MessageRevision.message_id == Message.id,
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            Conversation.corpus_id == corpus_id,
            CorpusSnapshot.corpus_id == corpus_id,
        )
    )
    return {str(revision_id): text or "" for revision_id, text in rows}


def _hydrate_span_text(raw: Any, texts: dict[str, str], *, suppressed: bool) -> Any:
    if isinstance(raw, list):
        return [_hydrate_span_text(item, texts, suppressed=suppressed) for item in raw]
    if not isinstance(raw, dict):
        return raw
    payload = dict(raw)
    if "spans" in payload:
        payload["spans"] = _hydrate_span_text(
            payload.get("spans"), texts, suppressed=suppressed
        )
    looks_like_span = "revision_id" in payload or "message_id" in payload
    if looks_like_span:
        if suppressed:
            payload["text"] = None
        elif payload.get("text") in {None, ""}:
            revision_id = str(payload.get("revision_id") or "")
            body = texts.get(revision_id)
            start = payload.get("span_start", payload.get("start_codepoint"))
            end = payload.get("span_end", payload.get("end_codepoint"))
            if (
                body is not None
                and type(start) is int
                and type(end) is int
                and 0 <= start < end <= len(body)
            ):
                payload["text"] = body[start:end]
            elif body is not None:
                payload["text"] = body
            else:
                payload["text"] = None
    return payload


def _packet_payload(
    built: dict[str, Any],
    corpus_id: str,
    snapshot_id: str,
    session: Session,
) -> dict[str, Any]:
    suppressed = built.get("state") == "suppressed"
    support = _preserve_span_text(built.get("support"))
    contradict = _preserve_span_text(built.get("contradict"))
    texts = {}
    if not suppressed:
        texts = _snapshot_revision_texts(
            session,
            corpus_id,
            snapshot_id,
            _span_revision_ids(support) | _span_revision_ids(contradict),
        )
    return {
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "packet_id": built.get("packet_id"),
        "claim_id": built.get("claim_id"),
        "claim_table": built.get("claim_table"),
        "support": _hydrate_span_text(support, texts, suppressed=suppressed),
        "contradict": _hydrate_span_text(contradict, texts, suppressed=suppressed),
        "competing": built.get("competing"),
        "barnum_specificity": built.get("barnum_specificity"),
        "split_half": built.get("split_half"),
        "base_rate": built.get("base_rate"),
        "state": built.get("state"),
        "forcing_required": built.get("forcing_required"),
    }


@router.get("/corpora/{corpus_id}/epistemic/challenge-packets/{claim_id}")
def read_challenge_packet(
    corpus_id: str,
    claim_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _refuse_person_ranking(request)
    _require_snapshot(session, corpus_id, snapshot_id)
    try:
        built = build_challenge_packet(session, corpus_id, snapshot_id, claim_id)
        _commit(session)
    except Exception as error:
        session.rollback()
        raise _map_error(error) from error
    return _packet_payload(built, corpus_id, snapshot_id, session)


@router.get("/corpora/{corpus_id}/tone/challenge/{claim_id}")
def tone_challenge_alias(
    corpus_id: str,
    claim_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    return read_challenge_packet(corpus_id, claim_id, request, snapshot_id, session)


@router.post("/corpora/{corpus_id}/epistemic/challenge-packets")
def create_challenge_packet(
    corpus_id: str,
    payload: EpistemicPacketCreate,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _refuse_person_ranking(request)
    _require_snapshot(session, corpus_id, payload.snapshot_id)
    try:
        built = build_challenge_packet(
            session,
            corpus_id,
            payload.snapshot_id,
            payload.claim_id,
            claim_table=payload.claim_table,
        )
        _commit(session)
    except Exception as error:
        session.rollback()
        raise _map_error(error) from error
    return _packet_payload(built, corpus_id, payload.snapshot_id, session)


@router.post("/corpora/{corpus_id}/epistemic/challenge-packets/{packet_id}/reviews")
def write_challenge_review(
    corpus_id: str,
    packet_id: str,
    payload: EpistemicReviewWrite,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _refuse_person_ranking(request)
    _require_snapshot(session, corpus_id, payload.snapshot_id)
    try:
        row = record_review(
            session,
            corpus_id,
            payload.snapshot_id,
            packet_id,
            payload.action,
            contradictions_viewed=payload.contradictions_viewed,
            competing_considered=payload.competing_considered,
            rationale=payload.rationale,
            actor=payload.actor,
        )
        _commit(session)
    except Exception as error:
        session.rollback()
        raise _map_error(error) from error
    return {
        "id": row.id,
        "corpus_id": corpus_id,
        "snapshot_id": payload.snapshot_id,
        "packet_id": packet_id,
        "action": row.action,
        "actor": row.actor,
    }


@router.get("/corpora/{corpus_id}/epistemic/challenge-packets/{packet_id}/reviews")
def read_challenge_reviews(
    corpus_id: str,
    packet_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _refuse_person_ranking(request)
    _require_snapshot(session, corpus_id, snapshot_id)
    try:
        items = review_history(session, corpus_id, snapshot_id, packet_id)
    except Exception as error:
        raise _map_error(error) from error
    return {
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "packet_id": packet_id,
        "items": items,
    }
