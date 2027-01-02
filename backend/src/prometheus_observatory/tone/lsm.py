"""FORM-20 Russian LSM and accommodation. Form, not feeling. Never rank people."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..excluded_people import excluded_participants
from ..models import (
    Conversation,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageRevision,
)
from ..models_profiles import PersonProfileSettings
from ..models_shared import ComputeWatermark
from ..models_tone import SnapshotToneFact
from ..shared_rules import native_accel
from ..shared_rules.own_words import own_text
from ..snapshot_facts import OWN_WORDS_COLUMNS, _as_utc
from ..text import text_hash
from .compute import RULES_VERSION_TONE_FACTS, degradation_plan
from .tokens import nfc, split_tokens, word_tokens

EPSILON = 1e-6
DAY_FLOOR = 2
SHUFFLE_DRAWS = 200
PRE_REGISTERED_P = 0.05

FUNCTION_CLASSES: dict[str, frozenset[str]] = {
    "prepositions": frozenset(
        {
            "в",
            "во",
            "на",
            "с",
            "со",
            "к",
            "ко",
            "от",
            "ото",
            "из",
            "изо",
            "у",
            "за",
            "по",
            "о",
            "об",
            "обо",
            "про",
            "для",
            "без",
            "до",
            "при",
            "через",
            "над",
            "под",
            "между",
            "перед",
            "около",
        }
    ),
    "conjunctions": frozenset(
        {
            "и",
            "а",
            "но",
            "или",
            "либо",
            "что",
            "чтобы",
            "если",
            "когда",
            "пока",
            "хотя",
            "потому",
            "зато",
            "однако",
        }
    ),
    "particles": frozenset(
        {
            "же",
            "ли",
            "бы",
            "б",
            "ведь",
            "вот",
            "даже",
            "уже",
            "ещё",
            "еще",
            "только",
            "лишь",
            "ну",
            "то",
            "ка",
            "де",
            "мол",
        }
    ),
    "pronouns": frozenset(
        {
            "я",
            "ты",
            "он",
            "она",
            "оно",
            "мы",
            "вы",
            "они",
            "меня",
            "тебя",
            "его",
            "её",
            "ее",
            "нас",
            "вас",
            "их",
            "мне",
            "тебе",
            "ему",
            "ей",
            "нам",
            "вам",
            "им",
            "мой",
            "твой",
            "свой",
            "наш",
            "ваш",
            "этот",
            "тот",
            "кто",
            "что",
            "какой",
            "чей",
        }
    ),
    "negations": frozenset({"не", "нет", "ни", "нельзя"}),
    "auxiliaries": frozenset(
        {"быть", "есть", "был", "была", "было", "были", "буду", "будет", "будем", "будут"}
    ),
    "hedges": frozenset(
        {
            "кажется",
            "наверное",
            "возможно",
            "вроде",
            "пожалуй",
            "может",
            "похоже",
            "видимо",
            "вероятно",
        }
    ),
}
CLASS_KEYS = tuple(FUNCTION_CLASSES)
RateVector = tuple[float, float, float, float, float, float, float]


def _profile_off_ids(session: Session, corpus_id: str) -> set[str]:
    rows = session.scalars(
        select(PersonProfileSettings.participant_id).where(
            PersonProfileSettings.corpus_id == corpus_id,
            PersonProfileSettings.profile_off.is_(True),
        )
    )
    return {str(item) for item in rows} | set(excluded_participants(session, corpus_id))


def class_rates(text: str) -> dict[str, float]:
    tokens = [token.text.casefold() for token in word_tokens(split_tokens(nfc(text)))]
    total = len(tokens)
    rates = {name: 0.0 for name in FUNCTION_CLASSES}
    if total <= 0:
        return rates
    for name, words in FUNCTION_CLASSES.items():
        rates[name] = sum(1 for token in tokens if token in words) / total
    return rates


def lsm_score(prev: str, reply: str) -> float:
    left = class_rates(prev)
    right = class_rates(reply)
    parts = []
    for name in FUNCTION_CLASSES:
        p_c = left[name]
        r_c = right[name]
        parts.append(abs(p_c - r_c) / (p_c + r_c + EPSILON))
    return 1.0 - (sum(parts) / len(parts))


def class_rate_vector(text: str) -> RateVector:
    rates = class_rates(text)
    values = tuple(float(rates[name]) for name in CLASS_KEYS)
    return values  # type: ignore[return-value]


def lsm_from_vectors(left: RateVector, right: RateVector) -> float:
    parts = [abs(p_c - r_c) / (p_c + r_c + EPSILON) for p_c, r_c in zip(left, right, strict=True)]
    return 1.0 - (sum(parts) / len(parts))


def _precompute_rate_cache(rows: list[dict[str, Any]]) -> dict[str, RateVector]:
    cache: dict[str, RateVector] = {}
    for row in rows:
        message_id = str(row["message_id"])
        if message_id not in cache:
            cache[message_id] = class_rate_vector(str(row["text"]))
    return cache


def _rate_matrix(
    message_ids: list[str], rate_cache: dict[str, RateVector]
) -> np.ndarray:
    rates = np.empty((len(message_ids), 7), dtype=np.float64)
    for index, message_id in enumerate(message_ids):
        rates[index] = rate_cache[message_id]
    return rates


def _lsm_scale_plan(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    row_count: int,
    llm_available: bool,
) -> dict[str, Any]:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    count = max(int(row_count), 0)
    watermark_forces_drop = False
    if snapshot is not None and snapshot.corpus_id == corpus_id:
        count = max(count, int(snapshot.message_count or 0))
        watermark = session.scalar(
            select(ComputeWatermark).where(
                ComputeWatermark.corpus_id == corpus_id,
                ComputeWatermark.snapshot_id == snapshot_id,
                ComputeWatermark.lane == "tone_facts",
                ComputeWatermark.rules_version == RULES_VERSION_TONE_FACTS,
            )
        )
        if watermark is not None:
            if watermark.status in {"partial", "bounded"}:
                watermark_forces_drop = True
            checkpoint = watermark.checkpoint
            if isinstance(checkpoint, dict):
                membership = checkpoint.get("membership")
                if isinstance(membership, int):
                    count = max(count, membership)
                stored = checkpoint.get("degradation")
                if isinstance(stored, dict) and stored.get("drop_t1_shuffles") is True:
                    watermark_forces_drop = True
    plan = dict(degradation_plan(count, llm_available=llm_available))
    if watermark_forces_drop and plan["drop_t1_shuffles"] is not True:
        plan["drop_t1_shuffles"] = True
        if plan["status"] == "done":
            plan["status"] = "partial"
    return plan


def _degraded_lsm_envelope(
    *,
    pairs: list[dict[str, Any]],
    days: set[int],
    plan: dict[str, Any],
) -> dict[str, Any]:
    observed = float(sum(item["lsm"] for item in pairs) / len(pairs)) if pairs else None
    return {
        "status": "hidden",
        "shown": False,
        "reason": "shuffle_unavailable",
        "form": "FORM-20",
        "pair_count": len(pairs),
        "day_count": len(days),
        "mean_lsm": observed,
        "observed_mean_unshuffled": observed,
        "unshuffled": True,
        "form20_decision": False,
        "person_ranking": None,
        "emotional_contagion": False,
        "null_senders_excluded": True,
        "profile_off_excluded": True,
        "dyads": [],
        "degradation": plan,
        "function_classes": sorted(FUNCTION_CLASSES),
        "particles_preserved": True,
    }


def _rows(session: Session, corpus_id: str, snapshot_id: str) -> list[dict[str, Any]]:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        return []
    statement = (
        select(
            Message.id,
            Participant.id,
            Message.sent_at,
            MessageRevision.text,
            SnapshotToneFact.talk_id,
            SnapshotToneFact.activity_day,
            SnapshotToneFact.answers_message_id,
            *OWN_WORDS_COLUMNS,
        )
        .select_from(SnapshotMessageRevision)
        .join(Message, Message.id == SnapshotMessageRevision.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(MessageRevision, MessageRevision.id == SnapshotMessageRevision.revision_id)
        .join(CorpusSnapshot, CorpusSnapshot.id == SnapshotMessageRevision.snapshot_id)
        .outerjoin(
            Participant,
            (Participant.id == Message.sender_id) & (Participant.corpus_id == corpus_id),
        )
        .outerjoin(
            SnapshotToneFact,
            (SnapshotToneFact.message_id == Message.id)
            & (SnapshotToneFact.snapshot_id == snapshot_id)
            & (SnapshotToneFact.corpus_id == corpus_id),
        )
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            CorpusSnapshot.corpus_id == corpus_id,
            Conversation.corpus_id == corpus_id,
            MessageRevision.message_id == Message.id,
        )
        .order_by(Message.conversation_id, Message.sent_at, Message.id)
    )
    rows: list[dict[str, Any]] = []
    for item in session.execute(statement):
        (
            message_id,
            sender_id,
            sent_at,
            body,
            talk_id,
            activity_day,
            answers_message_id,
            forwarded_from,
            forwarded_from_id,
            spans,
            spans_of,
        ) = item
        forwarded = bool(forwarded_from or forwarded_from_id)
        if not isinstance(spans, list) or spans_of != text_hash(body or ""):
            spans = ()
        own = nfc(own_text(body or "", forwarded=forwarded, spans=spans))
        rows.append(
            {
                "message_id": message_id,
                "sender_id": sender_id,
                "sent_at": _as_utc(sent_at),
                "text": own,
                "talk_id": talk_id or message_id,
                "activity_day": int(activity_day or 0),
                "answers_message_id": answers_message_id,
            }
        )
    return rows


def _python_within_day_lsm_shuffles(
    by_day: dict[int, list[dict[str, Any]]],
    rate_cache: dict[str, RateVector],
    rng: np.random.Generator,
    draws: int,
) -> list[float]:
    null_means: list[float] = []
    for _ in range(draws):
        scores: list[float] = []
        for day_pairs in by_day.values():
            replies = [item["reply_id"] for item in day_pairs]
            order = rng.permutation(len(replies))
            for item, index in zip(day_pairs, order, strict=True):
                scores.append(
                    lsm_from_vectors(
                        rate_cache[str(item["prev_id"])],
                        rate_cache[str(replies[int(index)])],
                    )
                )
        if scores:
            null_means.append(float(sum(scores) / len(scores)))
    return null_means


def _native_within_day_lsm_shuffles(
    by_day: dict[int, list[dict[str, Any]]],
    rate_cache: dict[str, RateVector],
    observed_mean: float,
    rng: np.random.Generator,
    draws: int,
) -> tuple[list[float], int] | None:
    """Run the same within-day shuffle with the native stats kernel.

    Permutation order matches ``_python_within_day_lsm_shuffles``. Means and the
    exceed count come from one native pass, so FORM-20 skips a second Python score.
    """
    ordered_days = list(by_day.values())
    flat_pairs = [item for day_pairs in ordered_days for item in day_pairs]
    if not flat_pairs:
        return [], 0
    message_ids: list[str] = []
    index_of: dict[str, int] = {}
    for item in flat_pairs:
        for key in (str(item["prev_id"]), str(item["reply_id"])):
            if key not in index_of:
                index_of[key] = len(message_ids)
                message_ids.append(key)
    rates = _rate_matrix(message_ids, rate_cache)
    parent_ids = np.asarray(
        [index_of[str(item["prev_id"])] for item in flat_pairs], dtype=np.uint32
    )
    reply_ids = np.asarray(
        [index_of[str(item["reply_id"])] for item in flat_pairs], dtype=np.uint32
    )
    day_offsets = [0]
    for day_pairs in ordered_days:
        day_offsets.append(day_offsets[-1] + len(day_pairs))
    perms = np.empty((draws, len(flat_pairs)), dtype=np.uint32)
    for shuffle in range(draws):
        cursor = 0
        for day_pairs in ordered_days:
            width = len(day_pairs)
            order = rng.permutation(width)
            perms[shuffle, cursor : cursor + width] = cursor + order.astype(np.uint32)
            cursor += width
    try:
        exceed, means = native_accel.lsm_shuffle_stats(
            rates,
            parent_ids,
            reply_ids,
            day_offsets,
            perms,
            observed_mean,
            EPSILON,
        )
        return [float(value) for value in means.tolist()], int(exceed)
    except (native_accel.NativeAccelError, ValueError):
        null_means: list[float] = []
        for shuffle in range(draws):
            scores: list[float] = []
            cursor = 0
            for day_pairs in ordered_days:
                replies = [item["reply_id"] for item in day_pairs]
                width = len(day_pairs)
                mapped = perms[shuffle, cursor : cursor + width]
                for item, dest in zip(day_pairs, mapped, strict=True):
                    scores.append(
                        lsm_from_vectors(
                            rate_cache[str(item["prev_id"])],
                            rate_cache[str(replies[int(dest) - cursor])],
                        )
                    )
                cursor += width
            if scores:
                null_means.append(float(sum(scores) / len(scores)))
        python_exceed = sum(1 for item in null_means if item >= observed_mean)
        return null_means, python_exceed


def _within_day_lsm_shuffles(
    by_day: dict[int, list[dict[str, Any]]],
    rate_cache: dict[str, RateVector],
    observed_mean: float,
    rng: np.random.Generator,
    draws: int,
) -> tuple[list[float], int]:
    if native_accel.native_available():
        native_result = _native_within_day_lsm_shuffles(
            by_day, rate_cache, observed_mean, rng, draws
        )
        if native_result is not None:
            return native_result
    null_means = _python_within_day_lsm_shuffles(by_day, rate_cache, rng, draws)
    exceed = sum(1 for item in null_means if item >= observed_mean)
    return null_means, exceed


def _eligible_pair(
    prev: dict[str, Any],
    reply: dict[str, Any],
    blocked: set[str],
) -> bool:
    if prev["sender_id"] is None or reply["sender_id"] is None:
        return False
    if prev["sender_id"] in blocked or reply["sender_id"] in blocked:
        return False
    return prev["sender_id"] != reply["sender_id"]


def linguistic_style_matching(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    seed: int = 20,
    drop_t1_shuffles: bool | None = None,
    llm_available: bool = False,
) -> dict[str, Any]:
    rows = _rows(session, corpus_id, snapshot_id)
    by_id = {row["message_id"]: row for row in rows}
    blocked = _profile_off_ids(session, corpus_id)
    rate_cache = _precompute_rate_cache(rows)
    plan = _lsm_scale_plan(
        session,
        corpus_id,
        snapshot_id,
        row_count=len(rows),
        llm_available=llm_available,
    )
    if drop_t1_shuffles is True:
        plan = {**plan, "drop_t1_shuffles": True}
        if plan["status"] == "done":
            plan["status"] = "partial"
    elif drop_t1_shuffles is False:
        plan = {**plan, "drop_t1_shuffles": False}
    pairs: list[dict[str, Any]] = []
    for reply in rows:
        prev_id = reply["answers_message_id"]
        if not prev_id or prev_id not in by_id:
            continue
        prev = by_id[prev_id]
        if not _eligible_pair(prev, reply, blocked):
            continue
        pairs.append(
            {
                "prev_id": prev["message_id"],
                "reply_id": reply["message_id"],
                "prev_sender": prev["sender_id"],
                "reply_sender": reply["sender_id"],
                "activity_day": reply["activity_day"],
                "lsm": lsm_from_vectors(
                    rate_cache[str(prev["message_id"])],
                    rate_cache[str(reply["message_id"])],
                ),
            }
        )
    days = {item["activity_day"] for item in pairs}
    if plan["drop_t1_shuffles"] is True:
        return _degraded_lsm_envelope(pairs=pairs, days=days, plan=plan)
    if len(days) < DAY_FLOOR or not pairs:
        return {
            "status": "hidden",
            "reason": "day_floor" if pairs else "no_eligible_pairs",
            "form": "FORM-20",
            "shown": False,
            "pair_count": len(pairs),
            "day_count": len(days),
            "person_ranking": None,
            "emotional_contagion": False,
            "null_senders_excluded": True,
            "profile_off_excluded": True,
            "dyads": [],
        }
    real_mean = float(sum(item["lsm"] for item in pairs) / len(pairs))
    by_day: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for item in pairs:
        by_day[item["activity_day"]].append(item)
    rng = np.random.default_rng(seed)
    null_means, exceed = _within_day_lsm_shuffles(
        by_day, rate_cache, real_mean, rng, SHUFFLE_DRAWS
    )
    if not null_means:
        return {
            "status": "hidden",
            "reason": "shuffle_unavailable",
            "form": "FORM-20",
            "shown": False,
            "person_ranking": None,
            "null_senders_excluded": True,
            "profile_off_excluded": True,
            "dyads": [],
        }
    p_value = (1 + exceed) / (1 + len(null_means))
    accommodation = real_mean - float(sum(null_means) / len(null_means))
    beaten = p_value <= PRE_REGISTERED_P and accommodation > 0
    dyads: dict[tuple[str, str], list[float]] = defaultdict(list)
    for item in pairs:
        key = tuple(sorted((item["prev_sender"], item["reply_sender"])))
        dyads[key].append(item["lsm"])  # type: ignore[arg-type]
    return {
        "status": "available" if beaten else "hidden",
        "shown": beaten,
        "reason": None if beaten else "shuffle_not_beaten",
        "form": "FORM-20",
        "pair_count": len(pairs),
        "day_count": len(days),
        "mean_lsm": real_mean,
        "shuffle_mean_lsm": float(sum(null_means) / len(null_means)),
        "accommodation": accommodation,
        "p": p_value,
        "dyads": (
            [
                {
                    "pair": list(key),
                    "mean_lsm": float(sum(values) / len(values)),
                    "n": len(values),
                }
                for key, values in sorted(dyads.items())
            ]
            if beaten
            else []
        ),
        "group_mean_lsm": real_mean,
        "person_ranking": None,
        "emotional_contagion": False,
        "null_senders_excluded": True,
        "profile_off_excluded": True,
        "function_classes": sorted(FUNCTION_CLASSES),
        "particles_preserved": True,
    }
