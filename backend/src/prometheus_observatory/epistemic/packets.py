"""Anti-Barnum challenge packets and the frozen @0.3.0 challenge_packet seam."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..excluded_people import excluded_participants
from ..models import (
    ChatDictionaryEntry,
    ClaimChallengePacket,
    Conversation,
    CultureLoreMoment,
    LabClinicalWindow,
    Message,
    MessageRevision,
    PersonFinding,
    PersonMeasure,
    ProfilePeerFactClaim,
    ProfileSelfFactClaim,
    PsychCapsSignature,
    PsychDensityParam,
    SnapshotMessageRevision,
    SnapshotTurnEmbedding,
    new_id,
)
from ..text import normalize_text
from .barnum import (
    SnapshotTurn,
    barnum_specificity,
    compute_base_rate,
    iqr,
    load_snapshot_turns,
    profile_off_ids,
    require_snapshot,
    reserved_ids,
    split_half_score,
)

SEAM_KEYS = (
    "support",
    "contradict",
    "competing",
    "barnum_specificity",
    "split_half",
    "base_rate",
    "state",
)

COMPETING_CATALOG = (
    {
        "key": "role_topic_context",
        "text": "Роль в разговоре или тема эпизода могли дать тот же рисунок без устойчивой черты.",
    },
    {
        "key": "sampling_missingness",
        "text": "Выборка дней и пропуски могли сделать редкое наблюдение похожим на правило.",
    },
    {
        "key": "irony_play",
        "text": "Ирония, игра или цитата могли породить совпадение без серьёзного утверждения.",
    },
    {
        "key": "life_event_schedule",
        "text": "Разовое событие или расписание могли сдвинуть частоту без изменения привычки.",
    },
)


class EpistemicScopeError(ValueError):
    """Missing or foreign corpus/snapshot/claim. HTTP 404-ready."""


@dataclass(frozen=True, slots=True)
class LoadedClaim:
    claim_table: str
    claim_id: str
    corpus_id: str
    snapshot_id: str | None
    participant_id: str | None
    token: str | None
    value: float | None
    reliability: float | None
    support_refs: tuple[dict[str, Any], ...]
    counter_refs: tuple[dict[str, Any], ...]
    kind: str
    run_id: str | None = None
    metric_key: str | None = None
    period: str | None = None
    group_median: float | None = None
    group_q1: float | None = None
    group_q3: float | None = None
    metric_mode: str = "token"


def _span_ref(
    *,
    message_id: str,
    revision_id: str,
    span_start: int | None = None,
    span_end: int | None = None,
    text: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"message_id": message_id, "revision_id": revision_id}
    if span_start is not None:
        payload["span_start"] = int(span_start)
    if span_end is not None:
        payload["span_end"] = int(span_end)
    if text is not None:
        payload["text"] = text
    return payload


def _pinned_revision_text(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    message_id: str,
    revision_id: str,
) -> str | None:
    row = session.execute(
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
    if row is None:
        return None
    return str(row)


def _sender_excluded(turn: SnapshotTurn, excluded_ids: set[str]) -> bool:
    return turn.sender_id is not None and turn.sender_id in excluded_ids


def _hydrate_span_text(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    spans: list[dict[str, Any]],
    *,
    redacted: bool,
    turns: tuple[SnapshotTurn, ...] = (),
    excluded_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    hidden = excluded_ids or set()
    by_key = {(turn.message_id, turn.revision_id): turn for turn in turns}
    hydrated: list[dict[str, Any]] = []
    for span in spans:
        item = dict(span)
        turn = by_key.get(
            (str(item.get("message_id") or ""), str(item.get("revision_id") or ""))
        )
        if turn is not None and _sender_excluded(turn, hidden):
            continue
        if redacted:
            item["text"] = None
            hydrated.append(item)
            continue
        text = _pinned_revision_text(
            session,
            corpus_id,
            snapshot_id,
            str(item.get("message_id") or ""),
            str(item.get("revision_id") or ""),
        )
        item["text"] = text
        hydrated.append(item)
    return hydrated


def _decode_embedding(blob: bytes, dimensions: int) -> list[float] | None:
    if not blob or dimensions <= 0:
        return None
    expected = dimensions * 4
    if len(blob) < expected:
        return None
    unpacked = struct.unpack("<" + "f" * dimensions, blob[:expected])
    return [float(item) for item in unpacked]


def _cosine(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    left_n = sum(a * a for a in left) ** 0.5
    right_n = sum(b * b for b in right) ** 0.5
    if left_n <= 0.0 or right_n <= 0.0:
        return 0.0
    return dot / (left_n * right_n)


def _dense_counter_spans(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    turns: tuple[SnapshotTurn, ...],
    token: str | None,
    participant_id: str | None,
    support: list[dict[str, Any]],
    excluded_ids: set[str],
    limit: int,
) -> list[dict[str, Any]]:
    rows = list(
        session.scalars(
            select(SnapshotTurnEmbedding).where(
                SnapshotTurnEmbedding.corpus_id == corpus_id,
                SnapshotTurnEmbedding.snapshot_id == snapshot_id,
            )
        )
    )
    if not rows:
        return []
    by_key = {(row.message_id, row.revision_id): row for row in rows}
    support_keys = {(item["message_id"], item["revision_id"]) for item in support}
    query_vecs: list[list[float]] = []
    for key in support_keys:
        stored = by_key.get(key)
        if stored is None:
            continue
        decoded = _decode_embedding(stored.embedding_blob, int(stored.dimensions))
        if decoded:
            query_vecs.append(decoded)
    if not query_vecs:
        return []
    dim = len(query_vecs[0])
    centroid = [
        sum(vec[index] for vec in query_vecs if len(vec) == dim) / len(query_vecs)
        for index in range(dim)
    ]
    scored: list[tuple[float, SnapshotTurn]] = []
    turn_by_key = {(turn.message_id, turn.revision_id): turn for turn in turns}
    for key, stored in by_key.items():
        if key in support_keys:
            continue
        turn = turn_by_key.get(key)
        if turn is None or not turn.text:
            continue
        if turn.sender_id is None or turn.sender_id in excluded_ids:
            continue
        if participant_id is not None and turn.sender_id != participant_id:
            continue
        if token and _turn_fits(turn, token):
            continue
        decoded = _decode_embedding(stored.embedding_blob, int(stored.dimensions))
        if not decoded:
            continue
        scored.append((_cosine(centroid, decoded), turn))
    scored.sort(key=lambda item: (-item[0], item[1].message_id, item[1].revision_id))
    found: list[dict[str, Any]] = []
    for _score, turn in scored:
        found.append(
            _span_ref(
                message_id=turn.message_id,
                revision_id=turn.revision_id,
                span_start=0,
                span_end=min(len(turn.text), 24) if turn.text else 0,
            )
        )
        if len(found) >= limit:
            break
    return found


def _as_refs(raw: Any) -> tuple[dict[str, Any], ...]:
    if not raw:
        return ()
    items = raw if isinstance(raw, list) else [raw]
    refs: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        message_id = item.get("message_id")
        revision_id = item.get("revision_id")
        if not message_id or not revision_id:
            continue
        refs.append(
            _span_ref(
                message_id=str(message_id),
                revision_id=str(revision_id),
                span_start=item.get("span_start", item.get("start_codepoint")),
                span_end=item.get("span_end", item.get("end_codepoint")),
            )
        )
    refs.sort(key=lambda row: (row["message_id"], row["revision_id"], row.get("span_start", -1)))
    return tuple(refs)


def _payload_token(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    for key in ("token", "pattern", "sign_key", "lemma", "thing_norm", "subject_key"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return normalize_text(value.strip())
    return None


def _payload_value(payload: Any, fallback: float | None = None) -> float | None:
    if isinstance(payload, dict) and payload.get("value") is not None:
        try:
            return float(payload["value"])
        except (TypeError, ValueError):
            return fallback
    return fallback


def _load_claim(session: Session, claim_id: str) -> LoadedClaim | None:
    loaders = (
        _load_person_finding,
        _load_person_measure,
        _load_self_fact,
        _load_peer_fact,
        _load_density,
        _load_caps,
        _load_lab_window,
        _load_lore,
        _load_tone_card,
    )
    for loader in loaders:
        loaded = loader(session, claim_id)
        if loaded is not None:
            return loaded
    packet = session.scalar(
        select(ClaimChallengePacket).where(ClaimChallengePacket.claim_id == claim_id)
    )
    if packet is None:
        return None
    return LoadedClaim(
        claim_table=packet.claim_table,
        claim_id=packet.claim_id,
        corpus_id=packet.corpus_id,
        snapshot_id=packet.snapshot_id,
        participant_id=packet.participant_id,
        token=None,
        value=None,
        reliability=None,
        support_refs=_as_refs(packet.support),
        counter_refs=_as_refs(
            packet.contradict.get("spans")
            if isinstance(packet.contradict, dict)
            else packet.contradict
        ),
        kind="packet",
    )


def _load_person_finding(session: Session, claim_id: str) -> LoadedClaim | None:
    row = session.get(PersonFinding, claim_id)
    if row is None:
        return None
    payload = row.payload if isinstance(row.payload, dict) else {}
    token = _payload_token(payload) or (row.subject_key or None)
    return LoadedClaim(
        claim_table="person_findings",
        claim_id=row.id,
        corpus_id=row.corpus_id,
        snapshot_id=row.snapshot_id,
        participant_id=row.participant_id,
        token=token,
        value=_payload_value(payload, 1.0),
        reliability=_payload_value({"value": payload.get("reliability")}),
        support_refs=_as_refs(row.evidence),
        counter_refs=_as_refs(row.counter),
        kind=row.kind,
        run_id=row.run_id,
        metric_key=token,
        metric_mode="token",
    )


def _load_person_measure(session: Session, claim_id: str) -> LoadedClaim | None:
    row = session.get(PersonMeasure, claim_id)
    if row is None:
        return None
    return LoadedClaim(
        claim_table="person_measures",
        claim_id=row.id,
        corpus_id=row.corpus_id,
        snapshot_id=row.snapshot_id,
        participant_id=row.participant_id,
        token=None,
        value=row.value,
        reliability=row.reliability,
        support_refs=_as_refs(row.evidence),
        counter_refs=_as_refs(row.counter),
        kind=row.measure,
        run_id=row.run_id,
        metric_key=row.measure,
        period=row.period,
        group_median=row.group_median,
        group_q1=row.group_q1,
        group_q3=row.group_q3,
        metric_mode="measure",
    )


def _load_self_fact(session: Session, claim_id: str) -> LoadedClaim | None:
    row = session.get(ProfileSelfFactClaim, claim_id)
    if row is None:
        return None
    return LoadedClaim(
        claim_table="profile_self_fact_claims",
        claim_id=row.id,
        corpus_id=row.corpus_id,
        snapshot_id=row.snapshot_id,
        participant_id=row.target_id,
        token=row.thing_norm,
        value=1.0,
        reliability=None,
        support_refs=(
            _span_ref(
                message_id=row.message_id,
                revision_id=row.revision_id,
                span_start=row.span_start,
                span_end=row.span_end,
            ),
        ),
        counter_refs=(),
        kind=row.slot,
        run_id=row.run_id,
        metric_key=row.thing_norm,
        metric_mode="token",
    )


def _load_peer_fact(session: Session, claim_id: str) -> LoadedClaim | None:
    row = session.get(ProfilePeerFactClaim, claim_id)
    if row is None:
        return None
    return LoadedClaim(
        claim_table="profile_peer_fact_claims",
        claim_id=row.id,
        corpus_id=row.corpus_id,
        snapshot_id=row.snapshot_id,
        participant_id=row.target_id,
        token=row.thing_norm,
        value=1.0,
        reliability=None,
        support_refs=(
            _span_ref(
                message_id=row.message_id,
                revision_id=row.revision_id,
                span_start=row.span_start,
                span_end=row.span_end,
            ),
        ),
        counter_refs=(),
        kind=row.slot,
        run_id=row.run_id,
        metric_key=row.thing_norm,
        metric_mode="token",
    )


def _load_density(session: Session, claim_id: str) -> LoadedClaim | None:
    row = session.get(PsychDensityParam, claim_id)
    if row is None:
        return None
    return LoadedClaim(
        claim_table="psych_density_params",
        claim_id=row.id,
        corpus_id=row.corpus_id,
        snapshot_id=row.snapshot_id,
        participant_id=row.participant_id,
        token=None,
        value=row.mu_eb if row.mu_eb is not None else row.mu_raw,
        reliability=row.reliability,
        support_refs=_as_refs(row.evidence),
        counter_refs=_as_refs(row.counter),
        kind=row.family_id,
        run_id=row.run_id,
        metric_key=row.family_id,
        metric_mode="density",
    )


def _load_caps(session: Session, claim_id: str) -> LoadedClaim | None:
    row = session.get(PsychCapsSignature, claim_id)
    if row is None:
        return None
    return LoadedClaim(
        claim_table="psych_caps_signatures",
        claim_id=row.id,
        corpus_id=row.corpus_id,
        snapshot_id=row.snapshot_id,
        participant_id=row.participant_id,
        token=None,
        value=row.e,
        reliability=None,
        support_refs=_as_refs(row.evidence),
        counter_refs=_as_refs(row.counter),
        kind=row.act_id,
        run_id=row.run_id,
        metric_key=row.situation_key,
        period=row.act_id,
        metric_mode="caps",
    )


def _load_lab_window(session: Session, claim_id: str) -> LoadedClaim | None:
    row = session.get(LabClinicalWindow, claim_id)
    if row is None:
        return None
    return LoadedClaim(
        claim_table="lab_clinical_windows",
        claim_id=row.id,
        corpus_id=row.corpus_id,
        snapshot_id=row.snapshot_id,
        participant_id=row.participant_id,
        token=None,
        value=row.effect,
        reliability=None,
        support_refs=_as_refs(row.evidence),
        counter_refs=(),
        kind=row.signal_key,
        run_id=row.run_id,
        metric_key=row.signal_key,
        metric_mode="lab",
    )


def _load_lore(session: Session, claim_id: str) -> LoadedClaim | None:
    row = session.get(CultureLoreMoment, claim_id)
    if row is None:
        return None
    return LoadedClaim(
        claim_table="culture_lore_moments",
        claim_id=row.id,
        corpus_id=row.corpus_id,
        snapshot_id=row.snapshot_id,
        participant_id=None,
        token=None,
        value=row.lore_score,
        reliability=None,
        support_refs=_as_refs(row.evidence)
        or (_span_ref(message_id=row.message_id, revision_id=row.revision_id),),
        counter_refs=(),
        kind="lore",
        metric_key="lore_score",
        metric_mode="lore",
    )


def _load_tone_card(session: Session, claim_id: str) -> LoadedClaim | None:
    row = session.get(ChatDictionaryEntry, claim_id)
    if row is None:
        return None
    return LoadedClaim(
        claim_table="tone_sign_cards",
        claim_id=row.id,
        corpus_id=row.corpus_id,
        snapshot_id=None,
        participant_id=row.participant_id,
        token=row.sign_key,
        value=1.0,
        reliability=None,
        support_refs=_as_refs(row.evidence),
        counter_refs=(),
        kind="sign_card",
        metric_key=row.sign_key,
        metric_mode="token",
    )


def _validate_refs(
    refs: tuple[dict[str, Any], ...],
    turns: tuple[SnapshotTurn, ...],
    *,
    excluded_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    hidden = excluded_ids or set()
    allowed = {(turn.message_id, turn.revision_id): turn for turn in turns}
    kept: list[dict[str, Any]] = []
    for ref in refs:
        turn = allowed.get((ref["message_id"], ref["revision_id"]))
        if turn is None or _sender_excluded(turn, hidden):
            continue
        kept.append(dict(ref))
    kept.sort(key=lambda row: (row["message_id"], row["revision_id"], row.get("span_start", -1)))
    return kept


def _turn_fits(turn: SnapshotTurn, token: str | None) -> bool:
    if not token:
        return False
    needle = normalize_text(token).casefold()
    return bool(needle) and needle in turn.text.casefold()


def _search_spans(
    turns: tuple[SnapshotTurn, ...],
    *,
    token: str | None,
    participant_id: str | None,
    want_fit: bool,
    limit: int,
    excluded_ids: set[str] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    hidden = excluded_ids or set()
    needle = normalize_text(token).casefold() if token else ""
    found: list[dict[str, Any]] = []
    coverage = 0
    seen_days: set[str] = set()
    for turn in turns:
        coverage += 1
        if _sender_excluded(turn, hidden):
            continue
        if participant_id is not None and turn.sender_id != participant_id:
            continue
        hay = turn.text.casefold()
        fits = bool(needle) and needle in hay
        if want_fit and not fits:
            continue
        if not want_fit and (not needle or fits or not hay):
            continue
        if want_fit and turn.day in seen_days and len(found) < limit:
            continue
        start = hay.find(needle) if needle and fits else 0
        end = start + len(needle) if needle and fits else min(len(turn.text), 24)
        found.append(
            _span_ref(
                message_id=turn.message_id,
                revision_id=turn.revision_id,
                span_start=max(0, start),
                span_end=max(0, end),
            )
        )
        if want_fit:
            seen_days.add(turn.day)
        if len(found) >= limit:
            break
    found.sort(key=lambda row: (row["message_id"], row["revision_id"], row.get("span_start", -1)))
    return found, coverage


def _genuine_counter_refs(
    refs: list[dict[str, Any]],
    turns: tuple[SnapshotTurn, ...],
    *,
    token: str | None,
    support: list[dict[str, Any]],
    metric_mode: str,
) -> list[dict[str, Any]]:
    by_key = {(turn.message_id, turn.revision_id): turn for turn in turns}
    support_keys = {(row["message_id"], row["revision_id"]) for row in support}
    kept: list[dict[str, Any]] = []
    for ref in refs:
        key = (ref["message_id"], ref["revision_id"])
        turn = by_key.get(key)
        if turn is None or key in support_keys:
            continue
        if metric_mode == "token" and _turn_fits(turn, token):
            continue
        if not turn.text:
            continue
        kept.append(dict(ref))
    kept.sort(key=lambda row: (row["message_id"], row["revision_id"], row.get("span_start", -1)))
    return kept


def _merge_spans(*groups: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int]] = set()
    for group in groups:
        for row in group:
            key = (row["message_id"], row["revision_id"], int(row.get("span_start", -1)))
            if key in seen:
                continue
            seen.add(key)
            merged.append(dict(row))
            if len(merged) >= limit:
                merged.sort(
                    key=lambda item: (
                        item["message_id"],
                        item["revision_id"],
                        item.get("span_start", -1),
                    )
                )
                return merged
    merged.sort(
        key=lambda item: (item["message_id"], item["revision_id"], item.get("span_start", -1))
    )
    return merged


def _competing_for(kind: str) -> list[dict[str, str]]:
    seed = sum(ord(char) for char in kind) if kind else 0
    first = COMPETING_CATALOG[seed % len(COMPETING_CATALOG)]
    second = COMPETING_CATALOG[(seed + 1) % len(COMPETING_CATALOG)]
    third = COMPETING_CATALOG[(seed + 2) % len(COMPETING_CATALOG)]
    chosen = [first, second, third]
    chosen.sort(key=lambda row: row["key"])
    return [{"key": row["key"], "text": row["text"]} for row in chosen]


def _community_token_values(
    turns: tuple[SnapshotTurn, ...],
    *,
    token: str | None,
    excluded_ids: set[str],
    active: list[str],
) -> list[float]:
    needle = normalize_text(token).casefold() if token else ""
    counts = {pid: 0 for pid in active}
    totals = {pid: 0 for pid in active}
    for turn in turns:
        if turn.sender_id is None or turn.sender_id in excluded_ids:
            continue
        if turn.sender_id not in totals:
            continue
        totals[turn.sender_id] += 1
        if needle and needle in turn.text.casefold():
            counts[turn.sender_id] += 1
    values: list[float] = []
    for pid in active:
        total = totals.get(pid, 0)
        values.append((counts.get(pid, 0) / total) if total else 0.0)
    return values


def _peer_metric_rows(
    session: Session,
    claim: LoadedClaim,
    snapshot_id: str,
    excluded_ids: set[str],
) -> list[tuple[str, float]]:
    rows: list[tuple[str, float]] = []
    if claim.metric_mode == "measure":
        query = select(PersonMeasure.participant_id, PersonMeasure.value).where(
            PersonMeasure.corpus_id == claim.corpus_id,
            PersonMeasure.snapshot_id == snapshot_id,
            PersonMeasure.measure == (claim.metric_key or claim.kind),
        )
        if claim.run_id:
            query = query.where(PersonMeasure.run_id == claim.run_id)
        if claim.period:
            query = query.where(PersonMeasure.period == claim.period)
        fetched = session.execute(query).all()
        rows = [(pid, float(value)) for pid, value in fetched if value is not None]
    elif claim.metric_mode == "density":
        query = select(
            PsychDensityParam.participant_id,
            PsychDensityParam.mu_eb,
            PsychDensityParam.mu_raw,
        ).where(
            PsychDensityParam.corpus_id == claim.corpus_id,
            PsychDensityParam.snapshot_id == snapshot_id,
            PsychDensityParam.family_id == (claim.metric_key or claim.kind),
        )
        if claim.run_id:
            query = query.where(PsychDensityParam.run_id == claim.run_id)
        for pid, mu_eb, mu_raw in session.execute(query).all():
            value = mu_eb if mu_eb is not None else mu_raw
            if value is not None:
                rows.append((pid, float(value)))
    elif claim.metric_mode == "caps":
        query = select(PsychCapsSignature.participant_id, PsychCapsSignature.e).where(
            PsychCapsSignature.corpus_id == claim.corpus_id,
            PsychCapsSignature.snapshot_id == snapshot_id,
            PsychCapsSignature.situation_key == (claim.metric_key or ""),
        )
        if claim.run_id:
            query = query.where(PsychCapsSignature.run_id == claim.run_id)
        if claim.period:
            query = query.where(PsychCapsSignature.act_id == claim.period)
        rows = [
            (pid, float(value))
            for pid, value in session.execute(query).all()
            if value is not None
        ]
    elif claim.metric_mode == "lab":
        query = select(LabClinicalWindow.participant_id, LabClinicalWindow.effect).where(
            LabClinicalWindow.corpus_id == claim.corpus_id,
            LabClinicalWindow.snapshot_id == snapshot_id,
            LabClinicalWindow.signal_key == (claim.metric_key or claim.kind),
        )
        if claim.run_id:
            query = query.where(LabClinicalWindow.run_id == claim.run_id)
        rows = [
            (pid, float(value))
            for pid, value in session.execute(query).all()
            if value is not None
        ]
    elif claim.metric_mode == "lore":
        fetched = session.execute(
            select(CultureLoreMoment.id, CultureLoreMoment.lore_score).where(
                CultureLoreMoment.corpus_id == claim.corpus_id,
                CultureLoreMoment.snapshot_id == snapshot_id,
            )
        ).all()
        rows = [(row_id, float(score)) for row_id, score in fetched]
    kept = [
        (pid, value)
        for pid, value in rows
        if claim.metric_mode == "lore" or pid not in excluded_ids
    ]
    kept.sort(key=lambda item: (item[0], item[1]))
    return kept


def _community_metric_values(
    session: Session,
    claim: LoadedClaim,
    snapshot_id: str,
    excluded_ids: set[str],
) -> list[float]:
    peers = _peer_metric_rows(session, claim, snapshot_id, excluded_ids)
    values = [value for _pid, value in peers]
    if values:
        return values
    fallback: list[float] = []
    if claim.group_q1 is not None:
        fallback.append(float(claim.group_q1))
    if claim.group_median is not None:
        fallback.append(float(claim.group_median))
    if claim.group_q3 is not None:
        fallback.append(float(claim.group_q3))
    return fallback


def _metric_fit_share(
    peers: list[tuple[str, float]],
    claim_value: float,
    community_values: list[float],
) -> tuple[float, list[str]]:
    if not peers:
        return 0.0, []
    spread = iqr(community_values) if community_values else 0.0
    band = max(spread, abs(claim_value) * 0.10, 1e-9)
    fitting = [pid for pid, value in peers if abs(value - claim_value) <= band]
    fitting.sort()
    return (len(fitting) / len(peers)), fitting


def _claim_value_for(
    claim: LoadedClaim,
    turns: tuple[SnapshotTurn, ...],
    excluded_ids: set[str],
) -> float:
    if claim.metric_mode != "token":
        return float(claim.value or 0.0)
    if claim.participant_id is None:
        return float(claim.value or 1.0)
    needle = normalize_text(claim.token).casefold() if claim.token else ""
    hits = 0
    total = 0
    for turn in turns:
        if turn.sender_id != claim.participant_id or turn.sender_id in excluded_ids:
            continue
        total += 1
        if needle and needle in turn.text.casefold():
            hits += 1
    if total == 0:
        return 0.0
    return hits / total


def _redacted_specificity() -> dict[str, Any]:
    return {
        "score": None,
        "is_barnum_generic": False,
        "claim_value": None,
        "community_median": None,
        "community_iqr": None,
        "reliability_gate": 0.0,
        "search_ran": 0.0,
        "fit_share": None,
        "threshold": 0.35,
        "redacted": True,
    }


def _redacted_split_half() -> dict[str, Any]:
    return {
        "score": None,
        "early": None,
        "late": None,
        "n_early": 0,
        "n_late": 0,
        "stable": False,
        "redacted": True,
    }


def _redacted_base_rate(reason: str | None) -> dict[str, Any]:
    payload = {
        "rate": None,
        "n_fit": 0,
        "n_active": 0,
        "fit_share": None,
        "fitting_ids": [],
        "excluded_null_sender": True,
        "excluded_profile_off": True,
        "excluded_reserved": True,
        "is_barnum_generic": False,
        "redacted": True,
    }
    if reason:
        payload["suppress_reason"] = reason
    return payload


def _seam_from_built(built: dict[str, Any]) -> dict[str, Any]:
    return {key: built[key] for key in SEAM_KEYS}


def build_challenge_packet(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    claim_id: str,
    *,
    claim_table: str | None = None,
) -> dict[str, Any]:
    require_snapshot(session, corpus_id, snapshot_id)
    claim = _load_claim(session, claim_id)
    if claim is None:
        raise EpistemicScopeError("claim_not_found")
    if claim.corpus_id != corpus_id:
        raise EpistemicScopeError("claim_foreign_corpus")
    if claim.snapshot_id is not None and claim.snapshot_id != snapshot_id:
        raise EpistemicScopeError("claim_foreign_snapshot")
    if claim_table is not None and claim.claim_table != claim_table:
        raise EpistemicScopeError("claim_table_mismatch")

    turns = load_snapshot_turns(session, corpus_id, snapshot_id)
    off_ids = profile_off_ids(session, corpus_id)
    held_ids = reserved_ids(session, corpus_id, snapshot_id)
    banned_ids = set(excluded_participants(session, corpus_id))
    excluded = set(off_ids) | set(held_ids) | banned_ids
    suppressed = False
    suppress_reason = None
    if claim.participant_id is not None and claim.participant_id in off_ids:
        suppressed = True
        suppress_reason = "profile_off"
    if claim.participant_id is not None and claim.participant_id in banned_ids:
        suppressed = True
        suppress_reason = "excluded"
    if claim.participant_id is not None and claim.participant_id in held_ids:
        suppressed = True
        suppress_reason = "reserved"

    visible_turns = tuple(
        turn for turn in turns if not _sender_excluded(turn, excluded)
    )
    support = _validate_refs(claim.support_refs, visible_turns, excluded_ids=excluded)
    search_coverage = len(visible_turns)
    if not support and claim.metric_mode == "token":
        searched, search_coverage = _search_spans(
            visible_turns,
            token=claim.token,
            participant_id=claim.participant_id,
            want_fit=True,
            limit=3,
            excluded_ids=excluded,
        )
        support = searched
    stored_counters = _genuine_counter_refs(
        _validate_refs(claim.counter_refs, visible_turns, excluded_ids=excluded),
        visible_turns,
        token=claim.token,
        support=support,
        metric_mode=claim.metric_mode,
    )
    searched_against: list[dict[str, Any]] = []
    if claim.metric_mode == "token":
        searched_against, search_coverage = _search_spans(
            visible_turns,
            token=claim.token,
            participant_id=claim.participant_id,
            want_fit=False,
            limit=2,
            excluded_ids=excluded,
        )
    else:
        search_coverage = len(turns)
    dense_against = _dense_counter_spans(
        session,
        corpus_id,
        snapshot_id,
        turns=visible_turns,
        token=claim.token,
        participant_id=claim.participant_id,
        support=support,
        excluded_ids=excluded,
        limit=2,
    )
    contradict_spans = _merge_spans(
        stored_counters, searched_against, dense_against, limit=2
    )
    if contradict_spans:
        contradict: dict[str, Any] = {
            "status": "found",
            "search_coverage": search_coverage,
            "spans": contradict_spans,
        }
    else:
        contradict = {
            "status": "none_found",
            "search_coverage": search_coverage,
            "spans": [],
        }

    competing = _competing_for(claim.kind)
    active = [
        pid
        for pid in sorted(
            {
                turn.sender_id
                for turn in turns
                if turn.sender_id is not None and turn.sender_id not in excluded
            }
        )
    ]
    if claim.metric_mode == "token":
        base = compute_base_rate(
            turns=turns,
            token=claim.token,
            excluded_ids=excluded,
        )
        community_values = _community_token_values(
            turns, token=claim.token, excluded_ids=excluded, active=active
        )
        claim_value = _claim_value_for(claim, turns, excluded)
        fit_share = float(base["rate"])
    else:
        peers = _peer_metric_rows(session, claim, snapshot_id, excluded)
        community_values = _community_metric_values(
            session, claim, snapshot_id, excluded
        )
        claim_value = _claim_value_for(claim, turns, excluded)
        fit_share, fitting_ids = _metric_fit_share(
            peers, claim_value, community_values
        )
        n_active = len(peers) if peers else len(active)
        base = {
            "rate": fit_share,
            "n_fit": len(fitting_ids),
            "n_active": n_active,
            "fit_share": fit_share,
            "fitting_ids": fitting_ids,
            "excluded_null_sender": True,
            "excluded_profile_off": True,
            "excluded_reserved": True,
            "is_barnum_generic": bool(n_active > 0 and fit_share > 0.50),
            "metric_mode": claim.metric_mode,
            "metric_key": claim.metric_key,
        }
    specificity = barnum_specificity(
        claim_value=claim_value,
        community_values=community_values or [0.0],
        reliability=claim.reliability,
        search_ran=True,
        fit_share=fit_share,
    )
    halves = split_half_score(
        turns,
        token=claim.token if claim.metric_mode == "token" else None,
        participant_id=claim.participant_id,
        excluded_ids=excluded,
    )

    if suppressed:
        state = "suppressed"
        support = []
        contradict = {
            "status": "none_found",
            "search_coverage": 0,
            "spans": [],
            "reason": suppress_reason,
        }
        specificity = _redacted_specificity()
        halves = _redacted_split_half()
        base = _redacted_base_rate(suppress_reason)
    else:
        support = _hydrate_span_text(
            session,
            corpus_id,
            snapshot_id,
            support,
            redacted=False,
            turns=turns,
            excluded_ids=excluded,
        )
        contradict["spans"] = _hydrate_span_text(
            session,
            corpus_id,
            snapshot_id,
            list(contradict.get("spans") or []),
            redacted=False,
            turns=turns,
            excluded_ids=excluded,
        )
        if specificity["is_barnum_generic"]:
            state = "barnum_warning"
        elif not support or not halves["stable"]:
            state = "weak_evidence"
        else:
            state = "ready"

    forcing_required = bool(
        (not suppressed)
        and (specificity.get("is_barnum_generic") or contradict.get("status") == "found")
    )
    stored_specificity = (
        None if suppressed or specificity.get("score") is None else float(specificity["score"])
    )
    base_stored = dict(base)
    if not suppressed:
        base_stored["is_barnum_generic"] = bool(specificity["is_barnum_generic"])
        base_stored["excluded_reserved"] = True

    existing = session.scalar(
        select(ClaimChallengePacket).where(
            ClaimChallengePacket.claim_table == claim.claim_table,
            ClaimChallengePacket.claim_id == claim.claim_id,
        )
    )
    if existing is not None and existing.corpus_id != corpus_id:
        raise EpistemicScopeError("packet_foreign_scope")
    packet = existing or ClaimChallengePacket(
        id=new_id(),
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        claim_table=claim.claim_table,
        claim_id=claim.claim_id,
    )
    packet.corpus_id = corpus_id
    packet.snapshot_id = snapshot_id
    packet.participant_id = claim.participant_id
    packet.support = (
        _hydrate_span_text(
            session,
            corpus_id,
            snapshot_id,
            support,
            redacted=True,
            turns=turns,
            excluded_ids=excluded,
        )
        if suppressed
        else support
    )
    packet.contradict = contradict
    packet.competing = competing
    packet.barnum_specificity = stored_specificity
    packet.split_half = halves
    packet.base_rate = base_stored
    packet.forcing_required = forcing_required
    packet.state = state
    session.add(packet)
    session.flush()

    built = {
        "support": support,
        "contradict": contradict,
        "competing": competing,
        "barnum_specificity": specificity,
        "split_half": halves,
        "base_rate": base_stored,
        "state": state,
        "packet_id": packet.id,
        "claim_table": claim.claim_table,
        "claim_id": claim.claim_id,
        "forcing_required": forcing_required,
        "support_n": 0 if suppressed else len(support),
    }
    return built


def challenge_packet(
    session: Session, corpus_id: str, snapshot_id: str, claim_id: str
) -> dict[str, Any]:
    """Frozen @0.3.0 seam. Returns the seven contract keys."""
    try:
        built = build_challenge_packet(session, corpus_id, snapshot_id, claim_id)
    except ValueError as exc:
        if str(exc) == "snapshot_not_found":
            raise EpistemicScopeError("snapshot_not_found") from exc
        raise
    return _seam_from_built(built)


def get_packet(
    session: Session, corpus_id: str, snapshot_id: str, packet_id: str
) -> ClaimChallengePacket:
    require_snapshot(session, corpus_id, snapshot_id)
    packet = session.get(ClaimChallengePacket, packet_id)
    if packet is None or packet.corpus_id != corpus_id or packet.snapshot_id != snapshot_id:
        raise EpistemicScopeError("packet_not_found")
    return packet
