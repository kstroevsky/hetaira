"""Thin FastAPI router for participant profiles, facts, CPIE, multiplex, and culture.

Existing portrait, compare, and identity routes stay on ``api.router``. This
module never writes tone tables and never ranks people on default reads.
"""

from __future__ import annotations

import base64
import json
import math
import unicodedata
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .culture.service import (
    CultureNotFoundError,
    list_lore_moments,
    list_norm_events,
    list_phrase_lineages,
    run_culture_memory,
)
from .database import get_session
from .excluded_people import excluded_participants
from .models import (
    Corpus,
    CorpusSnapshot,
    IdentityMergeCandidate,
    MultiplexPairEdge,
    MultiplexRoleSignature,
    Participant,
    ParticipantIdentity,
    PersonFinding,
    PersonProfileRun,
    PersonProfileSettings,
    PortraitTrial,
    ProfileAliasDiscovery,
    ProfileCommunityAttribute,
    ProfileDisambiguationQueue,
    ProfileFactReconciliationLink,
    ProfileNilCluster,
    ProfilePeerFactClaim,
    ProfileSelfFactClaim,
)
from .person_profiles.community_attrs import compute_community_attributes
from .person_profiles.fact_extract import PROVENANCE_PEER, PROVENANCE_SELF, run_fact_extraction
from .person_profiles.fact_reconcile import FactReviewError, reconcile_run, record_fact_review
from .person_profiles.if_then import (
    KIND_IF_THEN,
    KIND_PAIR,
    build_if_then_tables,
    compute_dyad_findings,
    compute_if_then_findings,
    persist_if_then_findings,
)
from .person_profiles.person_resolver import (
    CpieConflictError,
    CpieScopeError,
    resolve_disambiguation_item,
    review_merge_candidate,
    run_person_resolve,
)
from .person_profiles.portrait_templates_ru import synthesize_narrative_portrait
from .person_profiles.recognition import (
    RecognitionError,
    generate_recognition_trials,
    recognition_accuracy,
    submit_recognition_guess,
)
from .person_profiles.scan import ScanScopeError, scan_snapshot
from .person_profiles.schema_extract import (
    SchemaExtractError,
    portrait_loopback_adapter,
    run_schema_extract,
)
from .person_profiles.service import (
    ProfileConflictError,
    ProfileNotFoundError,
    get_person_profile,
    get_profile_settings,
    latest_run,
    record_correction,
    run_profile_f1,
    update_profile_settings,
)
from .person_profiles.stories import StoriesScopeError, compute_f5_profile
from .person_profiles.topics import KIND_TOPIC, compute_topic_findings, persist_topic_findings
from .person_profiles.visibility import (
    VisibilityError,
    domain_visible,
    filter_claims_for_read,
    get_visibility_policy,
    hidden_person_ids,
    update_visibility_policy,
)
from .person_profiles.voice import KIND_OWN_WORD, KIND_P9, compute_voice_findings, persist_findings
from .schemas_profiles import (
    ALLOWED_PROVENANCE,
    FORBIDDEN_RANKING_QUERY,
    CpieDecisionRequest,
    CpieResolveCreate,
    CpieRunCreate,
    CultureNormEventCreate,
    CultureRunCreate,
    FactReviewCreate,
    MultiplexRunCreate,
    ProfileCorrectionCreate,
    ProfileF2Create,
    ProfileFactRunCreate,
    ProfileRunCreate,
    ProfileSettingsUpdate,
    RecognitionSubmit,
    VisibilityPolicyUpdate,
)

router = APIRouter(prefix="/api", tags=["profiles"])

_F2_KINDS = frozenset({KIND_OWN_WORD, KIND_P9, KIND_TOPIC, KIND_IF_THEN, KIND_PAIR})
_PROF05_DROP = frozenset(
    {
        "person_share",
        "chat_share",
        "tone_share",
        "posterior",
        "named_counts",
        "feeling",
        "feeling_whose",
        "feeling_negated",
        "heated",
        "owner_reads",
        "owner_iron",
        "coverage",
        "named",
        "total",
    }
)
_CPIE_CONFLICT = frozenset(
    {"queue_item_decided", "discovery_decided", "merge_candidate_decided"}
)
_NOT_FOUND = (
    ProfileNotFoundError,
    StoriesScopeError,
    ScanScopeError,
    CpieScopeError,
    CultureNotFoundError,
    LookupError,
)
_UNPROCESSABLE = (
    VisibilityError,
    RecognitionError,
    FactReviewError,
    ValueError,
    TypeError,
    KeyError,
    OverflowError,
)


def _reject_ranking(request: Request) -> None:
    for key in request.query_params:
        if key in FORBIDDEN_RANKING_QUERY:
            raise HTTPException(422, "sort_forbidden")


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
        start = 0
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


def _map_error(error: Exception) -> None:
    if isinstance(error, HTTPException):
        raise error
    if isinstance(error, ProfileConflictError):
        raise HTTPException(409, error.message) from error
    if isinstance(error, IntegrityError):
        raise HTTPException(409, "integrity_conflict") from error
    if isinstance(error, CpieConflictError):
        code = str(error)
        status = 409 if code in _CPIE_CONFLICT else 422
        raise HTTPException(status, code) from error
    if isinstance(error, FactReviewError) and str(error) == "claim_not_found":
        raise HTTPException(404, str(error)) from error
    if isinstance(error, SchemaExtractError) and str(error) == "fact_run_not_found":
        raise HTTPException(404, str(error)) from error
    if isinstance(error, _NOT_FOUND):
        raise HTTPException(404, str(error)) from error
    if isinstance(error, _UNPROCESSABLE):
        raise HTTPException(422, str(error)) from error
    raise error


def _require_corpus(session: Session, corpus_id: str) -> Corpus:
    corpus = session.get(Corpus, corpus_id)
    if corpus is None:
        raise HTTPException(404, "corpus_not_found")
    return corpus


def _require_snapshot(session: Session, corpus_id: str, snapshot_id: str) -> CorpusSnapshot:
    _require_corpus(session, corpus_id)
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        raise HTTPException(404, "snapshot_not_found")
    return snapshot


def _require_participant(session: Session, corpus_id: str, participant_id: str) -> Participant:
    _require_corpus(session, corpus_id)
    participant = session.get(Participant, participant_id)
    if participant is None or participant.corpus_id != corpus_id:
        raise HTTPException(404, "participant_not_found")
    return participant


def _iso(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _jsonable(payload: Any) -> Any:
    if isinstance(payload, dict):
        return {key: _jsonable(value) for key, value in payload.items()}
    if isinstance(payload, list):
        return [_jsonable(item) for item in payload]
    return _iso(payload)


def _strip_prof05(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _strip_prof05(item)
            for key, item in value.items()
            if key not in _PROF05_DROP
        }
    if isinstance(value, list):
        return [_strip_prof05(item) for item in value]
    return value


def _profile_off(session: Session, corpus_id: str, participant_id: str) -> bool:
    row = session.execute(
        select(PersonProfileSettings.profile_off).where(
            PersonProfileSettings.corpus_id == corpus_id,
            PersonProfileSettings.participant_id == participant_id,
        )
    ).first()
    return bool(row is not None and row[0])


def _reserved(session: Session, corpus_id: str, snapshot_id: str, participant_id: str) -> bool:
    row = session.execute(
        select(PortraitTrial.id).where(
            PortraitTrial.corpus_id == corpus_id,
            PortraitTrial.snapshot_id == snapshot_id,
            PortraitTrial.participant_id == participant_id,
            PortraitTrial.state == "reserved",
        )
    ).first()
    return row is not None


def _suppressed_person(
    session: Session, corpus_id: str, snapshot_id: str, participant_id: str
) -> dict[str, Any] | None:
    if _profile_off(session, corpus_id, participant_id):
        return {
            "participant_id": participant_id,
            "profile_off": True,
            "reason": "profile_off",
            "items": [],
        }
    if participant_id in excluded_participants(session, corpus_id):
        return {
            "participant_id": participant_id,
            "profile_off": False,
            "reason": "excluded",
            "items": [],
        }
    if _reserved(session, corpus_id, snapshot_id, participant_id):
        return {
            "participant_id": participant_id,
            "profile_off": False,
            "reason": "reserved",
            "items": [],
        }
    return None


def _hidden_person_ids(session: Session, corpus_id: str, snapshot_id: str) -> set[str]:
    return set(hidden_person_ids(session, corpus_id, snapshot_id))


def _nfc_fold(text: str) -> str:
    return unicodedata.normalize("NFC", text or "").casefold()


def _hidden_person_labels(
    session: Session, corpus_id: str, hidden_ids: set[str]
) -> set[str]:
    labels: set[str] = set()
    if not hidden_ids:
        return labels
    people = session.execute(
        select(Participant.display_name, Participant.pseudonym).where(
            Participant.corpus_id == corpus_id,
            Participant.id.in_(hidden_ids),
        )
    )
    for display_name, pseudonym in people:
        if display_name:
            labels.add(_nfc_fold(display_name))
        if pseudonym:
            labels.add(_nfc_fold(pseudonym))
    identities = session.scalars(
        select(ParticipantIdentity.display_name).where(
            ParticipantIdentity.corpus_id == corpus_id,
            ParticipantIdentity.participant_id.in_(hidden_ids),
        )
    )
    for display_name in identities:
        if display_name:
            labels.add(_nfc_fold(display_name))
    return labels


def _run_payload(run: PersonProfileRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "corpus_id": run.corpus_id,
        "snapshot_id": run.snapshot_id,
        "rules_version": run.rules_version,
        "config_hash": run.config_hash,
        "status": run.status,
        "summary": run.summary,
        "error_code": run.error_code,
    }


def _public_candidates(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    options = []
    for item in raw.get("options") or []:
        if not isinstance(item, dict):
            continue
        options.append(
            {
                "candidate_id": item.get("candidate_id"),
                "lines": list(item.get("lines") or []),
            }
        )
    return {"with_topics": bool(raw.get("with_topics")), "options": options}


def _rounds_finished(session: Session, corpus_id: str, snapshot_id: str, run_id: str) -> bool:
    rows = list(
        session.scalars(
            select(PortraitTrial).where(
                PortraitTrial.corpus_id == corpus_id,
                PortraitTrial.snapshot_id == snapshot_id,
                PortraitTrial.run_id == run_id,
            )
        )
    )
    if not rows:
        return False
    has_plain = any(not row.with_topics for row in rows)
    has_topics = any(row.with_topics for row in rows)
    if not (has_plain and has_topics):
        return False
    return all(row.state == "completed" for row in rows)


def _public_trial(session: Session, trial: PortraitTrial) -> dict[str, Any]:
    reveal = trial.state == "completed" and _rounds_finished(
        session, trial.corpus_id, trial.snapshot_id, trial.run_id
    )
    payload: dict[str, Any] = {
        "id": trial.id,
        "corpus_id": trial.corpus_id,
        "snapshot_id": trial.snapshot_id,
        "run_id": trial.run_id,
        "state": trial.state,
        "with_topics": bool(trial.with_topics),
        "candidates": _public_candidates(trial.candidates),
    }
    if reveal:
        payload["participant_id"] = trial.participant_id
        payload["chosen_id"] = trial.chosen_id
        payload["correct"] = trial.correct
    return payload


def _commit(session: Session) -> None:
    session.commit()


def _attach_resolution_methods(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    payload: dict[str, Any],
) -> None:
    track_b = payload.get("track_b") if isinstance(payload.get("track_b"), dict) else {}
    items = list(track_b.get("items") or [])
    if not items:
        return
    ids = [str(item.get("id")) for item in items if item.get("id")]
    if not ids:
        return
    rows = session.execute(
        select(ProfilePeerFactClaim.id, ProfilePeerFactClaim.resolution_method).where(
            ProfilePeerFactClaim.corpus_id == corpus_id,
            ProfilePeerFactClaim.snapshot_id == snapshot_id,
            ProfilePeerFactClaim.id.in_(ids),
        )
    ).all()
    methods = {row_id: method for row_id, method in rows}
    for item in items:
        item["resolution_method"] = methods.get(str(item.get("id")))
    track_b["items"] = items
    payload["track_b"] = track_b


_Z_95 = 1.959963984540054
_RECOGNITION_PASS = 8
_RECOGNITION_TOTAL = 20


def _wilson_95(successes: int, n: int) -> tuple[float | None, float | None]:
    if n <= 0:
        return None, None
    phat = successes / n
    z2 = _Z_95 * _Z_95
    denom = 1.0 + z2 / n
    center = (phat + z2 / (2.0 * n)) / denom
    margin = _Z_95 * math.sqrt((phat * (1.0 - phat) / n) + z2 / (4.0 * n * n)) / denom
    return max(0.0, center - margin), min(1.0, center + margin)


def _binom_cdf(k: int, n: int, p: float) -> float:
    if p <= 0.0:
        return 1.0
    if p >= 1.0:
        return 1.0 if k >= n else 0.0
    total = 0.0
    log_term = n * math.log(1.0 - p)
    total += math.exp(log_term)
    for i in range(1, k + 1):
        log_term += math.log(n - i + 1) - math.log(i) + math.log(p) - math.log(1.0 - p)
        total += math.exp(log_term)
    return min(1.0, max(0.0, total))


def _clopper_pearson_95(successes: int, n: int) -> tuple[float | None, float | None]:
    if n <= 0:
        return None, None
    alpha = 0.05
    if successes <= 0:
        low = 0.0
    else:
        lo, hi = 0.0, 1.0
        for _ in range(60):
            mid = (lo + hi) / 2.0
            tail = 1.0 - _binom_cdf(successes - 1, n, mid)
            if tail > alpha / 2.0:
                hi = mid
            else:
                lo = mid
        low = (lo + hi) / 2.0
    if successes >= n:
        high = 1.0
    else:
        lo, hi = 0.0, 1.0
        for _ in range(60):
            mid = (lo + hi) / 2.0
            tail = _binom_cdf(successes, n, mid)
            if tail > alpha / 2.0:
                lo = mid
            else:
                hi = mid
        high = (lo + hi) / 2.0
    return low, high


def _public_recognition_accuracy(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
) -> dict[str, Any]:
    raw = recognition_accuracy(session, corpus_id, snapshot_id, run_id)
    reveal = bool(raw.get("rounds_finished"))
    n_total = int(raw.get("n") or 0)
    n_correct = raw.get("successes")
    accuracy = raw.get("accuracy")
    payload: dict[str, Any] = {
        "n_total": n_total if reveal else None,
        "n_correct": n_correct if reveal else None,
        "accuracy": accuracy if reveal else None,
        "point_estimate": accuracy if reveal else None,
        "wilson_95": {"low": None, "high": None},
        "clopper_pearson_95": {"low": None, "high": None},
        "meets_threshold": None,
        "rounds_finished": reveal,
        "threshold": {"correct": _RECOGNITION_PASS, "total": _RECOGNITION_TOTAL},
    }
    if reveal and n_total > 0 and n_correct is not None:
        wilson = _wilson_95(int(n_correct), n_total)
        clopper = _clopper_pearson_95(int(n_correct), n_total)
        payload["wilson_95"] = {"low": wilson[0], "high": wilson[1]}
        payload["clopper_pearson_95"] = {"low": clopper[0], "high": clopper[1]}
        payload["meets_threshold"] = bool(
            int(n_correct) >= _RECOGNITION_PASS and n_total >= _RECOGNITION_TOTAL
        )
    return payload


def _reconciliation_read(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    participant_id: str,
) -> dict[str, Any]:
    suppressed = _suppressed_person(session, corpus_id, snapshot_id, participant_id)
    if suppressed is not None:
        return {
            "participant_id": participant_id,
            "reason": suppressed["reason"],
            "items": [],
        }
    policy = get_visibility_policy(session, corpus_id)
    rows = list(
        session.scalars(
            select(ProfileFactReconciliationLink)
            .where(
                ProfileFactReconciliationLink.corpus_id == corpus_id,
                ProfileFactReconciliationLink.snapshot_id == snapshot_id,
                ProfileFactReconciliationLink.target_id == participant_id,
            )
            .order_by(
                ProfileFactReconciliationLink.domain,
                ProfileFactReconciliationLink.slot,
                ProfileFactReconciliationLink.id,
            )
        )
    )
    items = []
    for row in rows:
        if not domain_visible(policy, row.domain):
            continue
        items.append(
            {
                "id": row.id,
                "domain": row.domain,
                "slot": row.slot,
                "thing_norm": row.thing_norm,
                "state": row.state,
                "self_claim_ids": list(row.self_claim_ids or []),
                "peer_claim_ids": list(row.peer_claim_ids or []),
                "independent_peer_sources": row.independent_peer_sources,
            }
        )
    return {"participant_id": participant_id, "reason": None, "items": items}


@router.post("/corpora/{corpus_id}/profile-runs", status_code=201)
def create_profile_run(
    corpus_id: str,
    payload: ProfileRunCreate,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, payload.snapshot_id)
        if payload.owner_participant_id is not None:
            _require_participant(session, corpus_id, payload.owner_participant_id)
        result = run_profile_f1(
            session,
            corpus_id,
            payload.snapshot_id,
            owner_participant_id=payload.owner_participant_id,
        )
        _commit(session)
        return result
    except Exception as error:
        session.rollback()
        _map_error(error)
        raise


@router.get("/corpora/{corpus_id}/profile-runs")
def list_profile_runs(
    corpus_id: str,
    request: Request,
    snapshot_id: str | None = None,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_corpus(session, corpus_id)
        stmt = select(PersonProfileRun).where(PersonProfileRun.corpus_id == corpus_id)
        if snapshot_id is not None:
            _require_snapshot(session, corpus_id, snapshot_id)
            stmt = stmt.where(PersonProfileRun.snapshot_id == snapshot_id)
        rows = list(
            session.scalars(
                stmt.order_by(PersonProfileRun.created_at.desc(), PersonProfileRun.id.desc())
            )
        )
        latest = None
        if snapshot_id is not None:
            try:
                latest = latest_run(session, corpus_id, snapshot_id)
            except ProfileNotFoundError:
                latest = None
        return {"corpus_id": corpus_id, "snapshot_id": snapshot_id, "latest": latest, "runs": [
            _run_payload(row) for row in rows
        ]}
    except Exception as error:
        _map_error(error)
        raise


@router.get("/corpora/{corpus_id}/participants/{participant_id}/profile")
def read_person_profile(
    corpus_id: str,
    participant_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    compare_with: str | None = Query(default=None, min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, snapshot_id)
        _require_participant(session, corpus_id, participant_id)
        if compare_with is not None:
            _require_participant(session, corpus_id, compare_with)
            if compare_with == participant_id:
                raise HTTPException(422, "compare_with_must_differ")
        suppressed = _suppressed_person(session, corpus_id, snapshot_id, participant_id)
        if suppressed is not None:
            return {
                "corpus_id": corpus_id,
                "snapshot_id": snapshot_id,
                "participant_id": participant_id,
                "profile_off": suppressed.get("profile_off", False),
                "reason": suppressed["reason"],
                "measures": [],
                "findings": [],
            }
        if compare_with is not None:
            compare_hidden = _suppressed_person(
                session, corpus_id, snapshot_id, compare_with
            )
            if compare_hidden is not None:
                payload = get_person_profile(
                    session,
                    corpus_id,
                    snapshot_id,
                    participant_id,
                    compare_with=None,
                )
                payload["compare_with"] = compare_with
                payload["compare_reason"] = compare_hidden["reason"]
                payload["compare_profile_off"] = compare_hidden.get("profile_off", False)
                return _strip_prof05(payload)
        payload = get_person_profile(
            session,
            corpus_id,
            snapshot_id,
            participant_id,
            compare_with=compare_with,
        )
        return _strip_prof05(payload)
    except Exception as error:
        _map_error(error)
        raise


def _write_profile_settings(
    session: Session,
    corpus_id: str,
    participant_id: str,
    payload: ProfileSettingsUpdate,
) -> dict[str, Any]:
    _require_participant(session, corpus_id, participant_id)
    result = update_profile_settings(
        session,
        corpus_id,
        participant_id,
        profile_off=payload.profile_off,
        local_portrait_llm=payload.local_portrait_llm,
    )
    _commit(session)
    return result


@router.put("/corpora/{corpus_id}/participants/{participant_id}/profile-settings")
def put_profile_settings_scoped(
    corpus_id: str,
    participant_id: str,
    payload: ProfileSettingsUpdate,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        return _write_profile_settings(session, corpus_id, participant_id, payload)
    except Exception as error:
        session.rollback()
        _map_error(error)
        raise


@router.get("/corpora/{corpus_id}/participants/{participant_id}/profile-settings")
def read_profile_settings(
    corpus_id: str,
    participant_id: str,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_participant(session, corpus_id, participant_id)
        return get_profile_settings(session, corpus_id, participant_id)
    except Exception as error:
        _map_error(error)
        raise


@router.post(
    "/corpora/{corpus_id}/participants/{participant_id}/profile-corrections",
    status_code=201,
)
def create_profile_correction(
    corpus_id: str,
    participant_id: str,
    payload: ProfileCorrectionCreate,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_participant(session, corpus_id, participant_id)
        result = record_correction(
            session,
            corpus_id,
            participant_id,
            kind=payload.kind,
            subject_key=payload.subject_key,
            action=payload.action,
            made_by=payload.made_by,
            note=payload.note,
        )
        _commit(session)
        return result
    except Exception as error:
        session.rollback()
        _map_error(error)
        raise


@router.post("/corpora/{corpus_id}/profile-runs/{run_id}/f2")
def run_profile_f2(
    corpus_id: str,
    run_id: str,
    request: Request,
    payload: ProfileF2Create | None = None,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    body = payload or ProfileF2Create()
    try:
        _require_corpus(session, corpus_id)
        run = session.get(PersonProfileRun, run_id)
        if run is None or run.corpus_id != corpus_id:
            raise HTTPException(404, "profile_run_not_found")
        if run.status != "done":
            raise HTTPException(409, "profile_run_not_done")
        snapshot_id = run.snapshot_id
        _require_snapshot(session, corpus_id, snapshot_id)
        existing = list(
            session.scalars(
                select(PersonFinding).where(
                    PersonFinding.corpus_id == corpus_id,
                    PersonFinding.snapshot_id == snapshot_id,
                    PersonFinding.run_id == run.id,
                    PersonFinding.kind.in_(tuple(_F2_KINDS)),
                )
            )
        )
        for row in existing:
            session.delete(row)
        session.flush()
        scan = scan_snapshot(session, corpus_id, snapshot_id)
        voice = compute_voice_findings(session, scan, run_id=run.id)
        topics = compute_topic_findings(session, scan, run_id=run.id)
        tables = build_if_then_tables(session, scan)
        if_then = compute_if_then_findings(session, scan, run_id=run.id, tables=tables)
        dyads = compute_dyad_findings(session, scan, run_id=run.id, tables=tables)
        persist_findings(session, voice)
        persist_topic_findings(session, topics)
        persist_if_then_findings(session, if_then)
        persist_if_then_findings(session, dyads)
        trials: list[dict[str, Any]] = []
        if body.generate_trials:
            trials = generate_recognition_trials(
                session,
                corpus_id,
                snapshot_id,
                run.id,
                with_topics=body.with_topics,
            )
        _commit(session)
        return {
            "run_id": run.id,
            "corpus_id": corpus_id,
            "snapshot_id": snapshot_id,
            "voice": len(voice),
            "topics": len(topics),
            "if_then": len(if_then),
            "dyads": len(dyads),
            "trials": [
                {key: value for key, value in item.items() if key != "participant_id"}
                for item in trials
            ],
        }
    except Exception as error:
        session.rollback()
        _map_error(error)
        raise


@router.get("/corpora/{corpus_id}/recognition")
def read_recognition_accuracy(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    run_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, snapshot_id)
        run = session.get(PersonProfileRun, run_id)
        if run is None or run.corpus_id != corpus_id or run.snapshot_id != snapshot_id:
            raise HTTPException(404, "profile_run_not_found")
        accuracy = _public_recognition_accuracy(session, corpus_id, snapshot_id, run_id)
        trials = list(
            session.scalars(
                select(PortraitTrial)
                .where(
                    PortraitTrial.corpus_id == corpus_id,
                    PortraitTrial.snapshot_id == snapshot_id,
                    PortraitTrial.run_id == run_id,
                )
                .order_by(PortraitTrial.id.asc())
            )
        )
        body: dict[str, Any] = {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot_id,
            "run_id": run_id,
            "trials": [_public_trial(session, row) for row in trials],
        }
        if accuracy["rounds_finished"]:
            body["recognition_accuracy"] = accuracy
        return body
    except Exception as error:
        _map_error(error)
        raise


@router.post("/corpora/{corpus_id}/recognition/submit")
def submit_recognition_alias(
    corpus_id: str,
    payload: RecognitionSubmit,
    request: Request,
    session: Session = Depends(get_session),
    trial_id: str = Query(min_length=1, max_length=36),
) -> dict[str, Any]:
    return submit_recognition_trial(corpus_id, trial_id, payload, request, session)


@router.get("/corpora/{corpus_id}/recognition-trials")
def list_recognition_trials(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    run_id: str | None = Query(default=None, min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, snapshot_id)
        stmt = select(PortraitTrial).where(
            PortraitTrial.corpus_id == corpus_id,
            PortraitTrial.snapshot_id == snapshot_id,
        )
        if run_id is not None:
            run = session.get(PersonProfileRun, run_id)
            if run is None or run.corpus_id != corpus_id or run.snapshot_id != snapshot_id:
                raise HTTPException(404, "profile_run_not_found")
            stmt = stmt.where(PortraitTrial.run_id == run_id)
        rows = list(session.scalars(stmt.order_by(PortraitTrial.id.asc())))
        body: dict[str, Any] = {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot_id,
            "trials": [_public_trial(session, row) for row in rows],
        }
        if run_id is not None:
            accuracy = _public_recognition_accuracy(
                session, corpus_id, snapshot_id, run_id
            )
            if accuracy["rounds_finished"]:
                body["recognition_accuracy"] = accuracy
        return body
    except Exception as error:
        _map_error(error)
        raise


@router.post("/corpora/{corpus_id}/recognition-trials/{trial_id}/submit")
def submit_recognition_trial(
    corpus_id: str,
    trial_id: str,
    payload: RecognitionSubmit,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, payload.snapshot_id)
        result = submit_recognition_guess(
            session,
            corpus_id,
            payload.snapshot_id,
            trial_id,
            payload.chosen_id,
        )
        _commit(session)
        public = {key: value for key, value in result.items() if key != "profile"}
        run_id = str(result.get("run_id") or "")
        finished = bool(
            run_id
            and _public_recognition_accuracy(
                session, corpus_id, payload.snapshot_id, run_id
            )["rounds_finished"]
        )
        if "participant_id" in public and not finished:
            public.pop("participant_id", None)
            public.pop("chosen_id", None)
            public.pop("correct", None)
        if finished:
            public["recognition_accuracy"] = _public_recognition_accuracy(
                session, corpus_id, payload.snapshot_id, run_id
            )
        return public
    except Exception as error:
        session.rollback()
        _map_error(error)
        raise


@router.post("/corpora/{corpus_id}/profile-fact-runs", status_code=201)
def create_profile_fact_run(
    corpus_id: str,
    payload: ProfileFactRunCreate,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, payload.snapshot_id)
        cpie = run_person_resolve(session, corpus_id, payload.snapshot_id)
        extracted = run_fact_extraction(session, corpus_id, payload.snapshot_id)
        run_id = str(extracted["run_id"])
        schema = run_schema_extract(
            session, corpus_id, payload.snapshot_id, run_id=run_id
        )
        links = reconcile_run(session, corpus_id, payload.snapshot_id, run_id)
        attrs = compute_community_attributes(
            session, corpus_id, payload.snapshot_id, run_id
        )
        _commit(session)
        return {
            "run_id": run_id,
            "status": extracted.get("status"),
            "summary": extracted.get("summary"),
            "cpie_run_id": cpie.get("run_id"),
            "reconciliation_links": len(links),
            "community_attributes": len(attrs),
            "schema_extract": schema,
        }
    except Exception as error:
        session.rollback()
        _map_error(error)
        raise


@router.get("/corpora/{corpus_id}/participants/{participant_id}/facts")
def read_person_facts(
    corpus_id: str,
    participant_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    provenance: str | None = Query(default=None, min_length=1, max_length=32),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, snapshot_id)
        _require_participant(session, corpus_id, participant_id)
        if provenance is not None and (
            provenance == "all" or provenance not in ALLOWED_PROVENANCE
        ):
            raise HTTPException(422, "provenance_required")
        track_a = filter_claims_for_read(
            session,
            corpus_id,
            snapshot_id,
            participant_id,
            provenance=PROVENANCE_SELF,
        )
        track_b = filter_claims_for_read(
            session,
            corpus_id,
            snapshot_id,
            participant_id,
            provenance=PROVENANCE_PEER,
        )
        reconciliation = _reconciliation_read(
            session, corpus_id, snapshot_id, participant_id
        )
        payload = {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot_id,
            "participant_id": participant_id,
            "track_a": {"heading": "Сказано о себе", **track_a},
            "track_b": {"heading": "Сказано другими", **track_b},
            "reconciliation": {"heading": "Сверка", **reconciliation},
        }
        _attach_resolution_methods(session, corpus_id, snapshot_id, payload)
        if provenance == PROVENANCE_SELF:
            payload["items"] = track_a.get("items") or []
            payload["provenance"] = provenance
        elif provenance == PROVENANCE_PEER:
            payload["items"] = track_b.get("items") or []
            payload["provenance"] = provenance
        return payload
    except Exception as error:
        _map_error(error)
        raise


@router.get("/corpora/{corpus_id}/profile-facts/review-queue")
def read_fact_review_queue(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, snapshot_id)
        items: list[dict[str, Any]] = []
        for table, model, provenance in (
            ("self", ProfileSelfFactClaim, PROVENANCE_SELF),
            ("peer", ProfilePeerFactClaim, PROVENANCE_PEER),
        ):
            rows = session.scalars(
                select(model).where(
                    model.corpus_id == corpus_id,
                    model.snapshot_id == snapshot_id,
                    model.state == "queued",
                )
            )
            hidden = _hidden_person_ids(session, corpus_id, snapshot_id)
            for row in rows:
                if row.target_id in hidden or (
                    row.speaker_id is not None and row.speaker_id in hidden
                ):
                    continue
                items.append(
                    {
                        "claim_table": table,
                        "claim_id": row.id,
                        "provenance": provenance,
                        "target_id": row.target_id,
                        "speaker_id": row.speaker_id,
                        "domain": row.domain,
                        "slot": row.slot,
                        "thing_norm": row.thing_norm,
                        "state": row.state,
                        "message_id": row.message_id,
                        "revision_id": row.revision_id,
                        "span_start": row.span_start,
                        "span_end": row.span_end,
                    }
                )
        items.sort(key=lambda item: (item["domain"], item["claim_table"], item["claim_id"]))
        return {"corpus_id": corpus_id, "snapshot_id": snapshot_id, "items": items}
    except Exception as error:
        _map_error(error)
        raise


@router.post("/corpora/{corpus_id}/profile-facts/reviews", status_code=201)
def create_fact_review(
    corpus_id: str,
    payload: FactReviewCreate,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, payload.snapshot_id)
        model = ProfileSelfFactClaim if payload.claim_table == "self" else ProfilePeerFactClaim
        claim = session.get(model, payload.claim_id)
        if (
            claim is None
            or claim.corpus_id != corpus_id
            or claim.snapshot_id != payload.snapshot_id
        ):
            raise HTTPException(404, "claim_not_found")
        hidden = _hidden_person_ids(session, corpus_id, payload.snapshot_id)
        if claim.target_id in hidden or (
            claim.speaker_id is not None and claim.speaker_id in hidden
        ):
            raise HTTPException(409, "claim_suppressed")
        review = record_fact_review(
            session,
            corpus_id,
            payload.snapshot_id,
            claim_table=payload.claim_table,
            claim_id=payload.claim_id,
            action=payload.action,
            note=payload.note,
        )
        _commit(session)
        return {
            "id": review.id,
            "corpus_id": review.corpus_id,
            "snapshot_id": review.snapshot_id,
            "claim_table": review.claim_table,
            "claim_id": review.claim_id,
            "action": review.action,
            "note": review.note,
        }
    except Exception as error:
        session.rollback()
        _map_error(error)
        raise


@router.get("/corpora/{corpus_id}/visibility-policy")
def read_visibility_policy(
    corpus_id: str,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_corpus(session, corpus_id)
        return _jsonable(get_visibility_policy(session, corpus_id))
    except Exception as error:
        _map_error(error)
        raise


@router.put("/corpora/{corpus_id}/visibility-policy")
def put_visibility_policy(
    corpus_id: str,
    payload: VisibilityPolicyUpdate,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_corpus(session, corpus_id)
        result = update_visibility_policy(
            session,
            corpus_id,
            domains_visible=payload.domains_visible,
            public_safe_view=payload.public_safe_view,
            hours_visible=payload.hours_visible,
            local_schema_extract=payload.local_schema_extract,
        )
        _commit(session)
        return _jsonable(result)
    except Exception as error:
        session.rollback()
        _map_error(error)
        raise


@router.get("/corpora/{corpus_id}/participants/{participant_id}/community-attributes")
def read_community_attributes(
    corpus_id: str,
    participant_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, snapshot_id)
        _require_participant(session, corpus_id, participant_id)
        suppressed = _suppressed_person(session, corpus_id, snapshot_id, participant_id)
        if suppressed is not None:
            return {
                "corpus_id": corpus_id,
                "snapshot_id": snapshot_id,
                **suppressed,
            }
        rows = list(
            session.scalars(
                select(ProfileCommunityAttribute)
                .where(
                    ProfileCommunityAttribute.corpus_id == corpus_id,
                    ProfileCommunityAttribute.snapshot_id == snapshot_id,
                    ProfileCommunityAttribute.participant_id == participant_id,
                )
                .order_by(
                    ProfileCommunityAttribute.measure,
                    ProfileCommunityAttribute.period,
                    ProfileCommunityAttribute.id,
                )
            )
        )
        hidden = _hidden_person_ids(session, corpus_id, snapshot_id)
        items = []
        for row in rows:
            blob = str(row.payload or "")
            if any(person_id in blob for person_id in hidden):
                continue
            items.append(
                {
                    "id": row.id,
                    "measure": row.measure,
                    "period": row.period,
                    "value": row.value,
                    "low": row.low,
                    "high": row.high,
                    "cases": row.cases,
                    "days": row.days,
                    "state": row.state,
                    "payload": row.payload,
                    "evidence": row.evidence,
                    "counter": row.counter,
                }
            )
        return {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot_id,
            "participant_id": participant_id,
            "items": items,
        }
    except Exception as error:
        _map_error(error)
        raise


@router.get("/corpora/{corpus_id}/participants/{participant_id}/stories")
def read_person_stories(
    corpus_id: str,
    participant_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, snapshot_id)
        _require_participant(session, corpus_id, participant_id)
        return compute_f5_profile(session, corpus_id, snapshot_id, participant_id)
    except Exception as error:
        _map_error(error)
        raise


@router.get("/corpora/{corpus_id}/participants/{participant_id}/narrative-portrait")
def read_narrative_portrait(
    corpus_id: str,
    participant_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, snapshot_id)
        _require_participant(session, corpus_id, participant_id)
        settings = session.scalar(
            select(PersonProfileSettings).where(
                PersonProfileSettings.corpus_id == corpus_id,
                PersonProfileSettings.participant_id == participant_id,
            )
        )
        llm_adapter = None
        if settings is not None and settings.local_portrait_llm:
            llm_adapter = portrait_loopback_adapter()
        return synthesize_narrative_portrait(
            session,
            corpus_id,
            snapshot_id,
            participant_id,
            llm_adapter=llm_adapter,
        )
    except Exception as error:
        _map_error(error)
        raise


@router.post("/corpora/{corpus_id}/cpie/runs", status_code=201)
def create_cpie_run(
    corpus_id: str,
    payload: CpieRunCreate,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, payload.snapshot_id)
        result = run_person_resolve(session, corpus_id, payload.snapshot_id)
        _commit(session)
        return result
    except Exception as error:
        session.rollback()
        _map_error(error)
        raise


@router.get("/corpora/{corpus_id}/cpie/disambiguation-queue")
def list_disambiguation_queue(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, snapshot_id)
        hidden = _hidden_person_ids(session, corpus_id, snapshot_id)
        rows = list(
            session.scalars(
                select(ProfileDisambiguationQueue)
                .where(
                    ProfileDisambiguationQueue.corpus_id == corpus_id,
                    ProfileDisambiguationQueue.snapshot_id == snapshot_id,
                )
                .order_by(
                    ProfileDisambiguationQueue.leverage.desc(),
                    ProfileDisambiguationQueue.id.asc(),
                )
            )
        )
        items = [
            {
                "id": row.id,
                "surface_nfc": row.surface_nfc,
                "speaker_id": row.speaker_id,
                "mention_count": row.mention_count,
                "entropy": row.entropy,
                "leverage": row.leverage,
                "status": row.status,
                "decided_kind": row.decided_kind,
                "decided_target_id": row.decided_target_id,
            }
            for row in rows
            if (row.speaker_id is None or row.speaker_id not in hidden)
            and (row.decided_target_id is None or row.decided_target_id not in hidden)
        ]
        return {"corpus_id": corpus_id, "snapshot_id": snapshot_id, "items": items}
    except Exception as error:
        _map_error(error)
        raise


@router.post("/corpora/{corpus_id}/cpie/disambiguation-queue/{item_id}/resolve")
def resolve_disambiguation_queue_item(
    corpus_id: str,
    item_id: str,
    payload: CpieResolveCreate,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, payload.snapshot_id)
        result = resolve_disambiguation_item(
            session,
            corpus_id,
            payload.snapshot_id,
            item_id,
            kind=payload.kind,
            target_id=payload.target_id,
            actor=payload.actor,
            reason=payload.reason,
        )
        _commit(session)
        return result
    except Exception as error:
        session.rollback()
        _map_error(error)
        raise


@router.get("/corpora/{corpus_id}/cpie/alias-discoveries")
def list_alias_discoveries(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, snapshot_id)
        hidden = _hidden_person_ids(session, corpus_id, snapshot_id)
        rows = list(
            session.scalars(
                select(ProfileAliasDiscovery)
                .where(
                    ProfileAliasDiscovery.corpus_id == corpus_id,
                    ProfileAliasDiscovery.snapshot_id == snapshot_id,
                )
                .order_by(ProfileAliasDiscovery.surface_nfc, ProfileAliasDiscovery.id)
            )
        )
        items = []
        for row in rows:
            speakers = row.speaker_ids if isinstance(row.speaker_ids, list) else []
            if row.proposed_participant_id in hidden:
                continue
            if any(isinstance(item, str) and item in hidden for item in speakers):
                continue
            items.append(
                {
                    "id": row.id,
                    "surface_nfc": row.surface_nfc,
                    "proposed_participant_id": row.proposed_participant_id,
                    "miner": row.miner,
                    "day_count": row.day_count,
                    "status": row.status,
                }
            )
        return {"corpus_id": corpus_id, "snapshot_id": snapshot_id, "items": items}
    except Exception as error:
        _map_error(error)
        raise


@router.get("/corpora/{corpus_id}/cpie/merge-candidates")
def list_merge_candidates(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, snapshot_id)
        hidden = _hidden_person_ids(session, corpus_id, snapshot_id)
        rows = list(
            session.scalars(
                select(IdentityMergeCandidate)
                .where(
                    IdentityMergeCandidate.corpus_id == corpus_id,
                    IdentityMergeCandidate.snapshot_id == snapshot_id,
                )
                .order_by(IdentityMergeCandidate.id)
            )
        )
        items = [
            {
                "id": row.id,
                "participant_a_id": row.participant_a_id,
                "participant_b_id": row.participant_b_id,
                "score": row.score,
                "status": row.status,
            }
            for row in rows
            if row.participant_a_id not in hidden and row.participant_b_id not in hidden
        ]
        return {"corpus_id": corpus_id, "snapshot_id": snapshot_id, "items": items}
    except Exception as error:
        _map_error(error)
        raise


def _speaker_ids(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def _decision_status(action: str) -> str:
    return "confirmed" if action == "confirm" else "rejected"


@router.post("/corpora/{corpus_id}/cpie/aliases/{discovery_id}/resolve")
def resolve_alias_discovery(
    corpus_id: str,
    discovery_id: str,
    payload: CpieDecisionRequest,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_corpus(session, corpus_id)
        row = session.scalar(
            select(ProfileAliasDiscovery).where(
                ProfileAliasDiscovery.id == discovery_id,
                ProfileAliasDiscovery.corpus_id == corpus_id,
            )
        )
        if row is None:
            raise HTTPException(404, "alias_discovery_not_found")
        hidden = _hidden_person_ids(session, corpus_id, row.snapshot_id)
        speakers = _speaker_ids(row.speaker_ids)
        proposed_hidden = (
            row.proposed_participant_id is not None
            and row.proposed_participant_id in hidden
        )
        if proposed_hidden or any(item in hidden for item in speakers):
            raise HTTPException(409, "hidden_person")
        if row.status != "pending":
            raise HTTPException(409, "alias_discovery_decided")
        row.status = _decision_status(payload.action)
        _commit(session)
        return {
            "corpus_id": corpus_id,
            "id": row.id,
            "status": row.status,
            "surface_nfc": row.surface_nfc,
            "kind": "alias",
        }
    except Exception as error:
        session.rollback()
        _map_error(error)
        raise


@router.post("/corpora/{corpus_id}/cpie/merges/{proposal_id}/resolve")
def resolve_merge_proposal(
    corpus_id: str,
    proposal_id: str,
    payload: CpieDecisionRequest,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_corpus(session, corpus_id)
        row = session.scalar(
            select(IdentityMergeCandidate).where(
                IdentityMergeCandidate.id == proposal_id,
                IdentityMergeCandidate.corpus_id == corpus_id,
            )
        )
        if row is None:
            raise HTTPException(404, "merge_proposal_not_found")
        hidden = _hidden_person_ids(session, corpus_id, row.snapshot_id)
        if row.participant_a_id in hidden or row.participant_b_id in hidden:
            raise HTTPException(409, "hidden_person")
        reviewed = review_merge_candidate(
            session,
            corpus_id,
            row.snapshot_id,
            proposal_id,
            confirm=payload.action == "confirm",
        )
        _commit(session)
        return {
            "corpus_id": corpus_id,
            "id": reviewed["id"],
            "status": reviewed["status"],
            "kind": "merge",
        }
    except Exception as error:
        session.rollback()
        _map_error(error)
        raise


@router.get("/corpora/{corpus_id}/cpie/nil-clusters")
def list_nil_clusters(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, snapshot_id)
        hidden = _hidden_person_ids(session, corpus_id, snapshot_id)
        hidden_labels = _hidden_person_labels(session, corpus_id, hidden)
        rows = list(
            session.scalars(
                select(ProfileNilCluster)
                .where(
                    ProfileNilCluster.corpus_id == corpus_id,
                    ProfileNilCluster.snapshot_id == snapshot_id,
                )
                .order_by(ProfileNilCluster.label_nfc, ProfileNilCluster.id)
            )
        )
        items = [
            {
                "id": row.id,
                "nil_kind": row.nil_kind,
                "label_nfc": row.label_nfc,
                "speaker_id": row.speaker_id,
            }
            for row in rows
            if (row.speaker_id is None or row.speaker_id not in hidden)
            and not (
                row.speaker_id is None and _nfc_fold(row.label_nfc) in hidden_labels
            )
        ]
        return {"corpus_id": corpus_id, "snapshot_id": snapshot_id, "items": items}
    except Exception as error:
        _map_error(error)
        raise


def _run_multiplex_engine(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, Any]:
    try:
        from .person_profiles import multiplex as multiplex_mod
    except ImportError as error:
        raise HTTPException(409, "multiplex_engine_unavailable") from error
    runner = None
    for name in ("build_multiplex", "run_multiplex", "run_multiplex_graph", "compute_multiplex"):
        candidate = getattr(multiplex_mod, name, None)
        if callable(candidate):
            runner = candidate
            break
    if runner is None:
        raise HTTPException(409, "multiplex_engine_unavailable")
    result = runner(session, corpus_id, snapshot_id)
    if isinstance(result, dict):
        return result
    return {"corpus_id": corpus_id, "snapshot_id": snapshot_id, "result": result}


@router.post("/corpora/{corpus_id}/multiplex/runs", status_code=201)
def create_multiplex_run(
    corpus_id: str,
    payload: MultiplexRunCreate,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, payload.snapshot_id)
        result = _run_multiplex_engine(session, corpus_id, payload.snapshot_id)
        _commit(session)
        return result
    except Exception as error:
        session.rollback()
        _map_error(error)
        raise


@router.get("/corpora/{corpus_id}/multiplex/edges")
def list_multiplex_edges(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    participant_id: str | None = Query(default=None, min_length=1, max_length=36),
    limit: int | None = Query(default=None, ge=1, le=5000),
    cursor: str | None = None,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, snapshot_id)
        if participant_id is not None:
            _require_participant(session, corpus_id, participant_id)
        hidden = _hidden_person_ids(session, corpus_id, snapshot_id)
        stmt = select(MultiplexPairEdge).where(
            MultiplexPairEdge.corpus_id == corpus_id,
            MultiplexPairEdge.snapshot_id == snapshot_id,
        )
        if participant_id is not None:
            stmt = stmt.where(
                (MultiplexPairEdge.src_id == participant_id)
                | (MultiplexPairEdge.dst_id == participant_id)
            )
        rows = list(
            session.scalars(
                stmt.order_by(
                    MultiplexPairEdge.layer,
                    MultiplexPairEdge.src_id,
                    MultiplexPairEdge.dst_id,
                    MultiplexPairEdge.id,
                )
            )
        )
        items = []
        for row in rows:
            if row.src_id in hidden or row.dst_id in hidden:
                continue
            items.append(
                {
                    "id": row.id,
                    "src_id": row.src_id,
                    "dst_id": row.dst_id,
                    "layer": row.layer,
                    "weight": row.weight,
                    "n_events": row.n_events,
                    "n_days": row.n_days,
                    "unresolved_mass": row.unresolved_mass,
                    "sign": row.sign,
                    "sign_basis": row.sign_basis,
                    "state": row.state,
                }
            )
        page, next_cursor, has_more = _page_after_cursor(
            items,
            keys=("layer", "src_id", "dst_id", "id"),
            cursor=cursor,
            limit=limit,
        )
        return {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot_id,
            "items": page,
            "next_cursor": next_cursor,
            "has_more": has_more,
        }
    except Exception as error:
        _map_error(error)
        raise


@router.get("/corpora/{corpus_id}/multiplex/role-signatures")
def list_multiplex_role_signatures(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    participant_id: str | None = Query(default=None, min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, snapshot_id)
        if participant_id is not None:
            _require_participant(session, corpus_id, participant_id)
        hidden = _hidden_person_ids(session, corpus_id, snapshot_id)
        stmt = select(MultiplexRoleSignature).where(
            MultiplexRoleSignature.corpus_id == corpus_id,
            MultiplexRoleSignature.snapshot_id == snapshot_id,
        )
        if participant_id is not None:
            stmt = stmt.where(MultiplexRoleSignature.participant_id == participant_id)
        rows = list(
            session.scalars(
                stmt.order_by(
                    MultiplexRoleSignature.participant_id,
                    MultiplexRoleSignature.signature_key,
                    MultiplexRoleSignature.id,
                )
            )
        )
        items = []
        for row in rows:
            if row.participant_id in hidden:
                continue
            items.append(
                {
                    "id": row.id,
                    "participant_id": row.participant_id,
                    "signature_key": row.signature_key,
                    "value": row.value,
                    "low": row.low,
                    "high": row.high,
                    "days": row.days,
                    "state": row.state,
                    "evidence": row.evidence,
                    "counter": row.counter,
                }
            )
        return {"corpus_id": corpus_id, "snapshot_id": snapshot_id, "items": items}
    except Exception as error:
        _map_error(error)
        raise


@router.post("/corpora/{corpus_id}/culture/runs", status_code=201)
def create_culture_run(
    corpus_id: str,
    payload: CultureRunCreate,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, payload.snapshot_id)
        result = run_culture_memory(
            session,
            corpus_id,
            payload.snapshot_id,
            declared_events=payload.declared_events,
        )
        _commit(session)
        return result
    except Exception as error:
        session.rollback()
        _map_error(error)
        raise


@router.get("/corpora/{corpus_id}/culture/lineages")
def read_culture_lineages(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, snapshot_id)
        items = list_phrase_lineages(session, corpus_id, snapshot_id)
        return {"corpus_id": corpus_id, "snapshot_id": snapshot_id, "items": items}
    except Exception as error:
        _map_error(error)
        raise


@router.get("/corpora/{corpus_id}/culture/lore")
def read_culture_lore(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, snapshot_id)
        items = list_lore_moments(session, corpus_id, snapshot_id)
        return {"corpus_id": corpus_id, "snapshot_id": snapshot_id, "items": items}
    except Exception as error:
        _map_error(error)
        raise


@router.post("/corpora/{corpus_id}/culture/norm-events", status_code=201)
def create_culture_norm_event(
    corpus_id: str,
    payload: CultureNormEventCreate,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, payload.snapshot_id)
        declared = {
            "talk_id": payload.talk_id,
            "behaviour_key": payload.behaviour_key,
        }
        if payload.t0_day is not None:
            declared["t0_day"] = payload.t0_day
        if payload.pattern_hits is not None:
            declared["pattern_hits"] = payload.pattern_hits
        result = run_culture_memory(
            session,
            corpus_id,
            payload.snapshot_id,
            declared_events=[declared],
        )
        _commit(session)
        return result
    except Exception as error:
        session.rollback()
        _map_error(error)
        raise


@router.get("/corpora/{corpus_id}/culture/norm-its")
def read_culture_norm_its(
    corpus_id: str,
    request: Request,
    snapshot_id: str = Query(min_length=1, max_length=36),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    _reject_ranking(request)
    try:
        _require_snapshot(session, corpus_id, snapshot_id)
        items = list_norm_events(session, corpus_id, snapshot_id)
        return {"corpus_id": corpus_id, "snapshot_id": snapshot_id, "items": items}
    except Exception as error:
        _map_error(error)
        raise
