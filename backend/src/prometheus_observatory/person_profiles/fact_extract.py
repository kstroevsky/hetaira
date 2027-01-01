"""Dual-provenance personal-fact extraction for Track A and Track B.

Spans are Unicode codepoint offsets on NFC ``MessageRevision.text``. Only
``own_text()`` is eligible. HTML archives keep both tracks off (M-1). Play-cue
veto reads ``tone.facts.play_cues`` single bits and never confirms seriousness
from a missing cue. Track A and Track B stay in separate ledgers.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import (
    CorpusSnapshot,
    ProfileFactRun,
    ProfileMentionResolution,
    ProfilePeerFactClaim,
    ProfileSelfFactClaim,
    new_id,
    now_utc,
)
from ..shared_rules.own_words import own_text
from ..text import text_hash
from ..tone.facts import play_cues
from .alias_resolver import Resolution, ensure_bindings, resolve_track_b_target
from .scan import ArchiveScan, ScanRow, scan_snapshot

RULES_VERSION = "profile-facts-f3@0.1.0"
PROVENANCE_SELF = "self_disclosed"
PROVENANCE_PEER = "peer_attributed"

DOMAINS = (
    "identity",
    "work",
    "interest",
    "health",
    "substance",
    "relation",
    "faith",
    "politics",
    "lore",
)

PLAY_BITS = ("laugh", "echo", "play_words", "deadpan")

_FIRST_PERSON = re.compile(
    r"\b(?:я|мне|меня|мой|моя|моё|мои|у меня|мы)\b",
    re.IGNORECASE | re.UNICODE,
)
_SECOND_PERSON = re.compile(
    r"\b(?:ты|вы|тебя|вас|тебе|вам|твой|твоя|твоё|твои)\b",
    re.IGNORECASE | re.UNICODE,
)
# Closed deterministic patterns. Group 1 is thing_norm when present.
_PATTERNS: tuple[tuple[str, str, str, re.Pattern[str]], ...] = (
    (
        "identity",
        "city",
        "track_a_city",
        re.compile(
            r"\b(?:я живу в|живу в|я из|переехал(?:а)? в)\s+([А-ЯЁA-Z][А-Яа-яЁёA-Za-z\-]+)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "identity",
        "age_stated",
        "track_a_age",
        re.compile(r"\bмне\s+(\d{1,3})\s+(?:год|года|лет)\b", re.IGNORECASE | re.UNICODE),
    ),
    (
        "identity",
        "language",
        "track_a_lang",
        re.compile(
            r"\b(?:я говорю на|мой родной язык)\s+([А-Яа-яЁёA-Za-z\-]+)",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "work",
        "profession",
        "track_a_job",
        re.compile(
            r"\b(?:я работаю|работаю)\s+([А-Яа-яЁёA-Za-z\- ]{2,40})",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "work",
        "education",
        "track_a_study",
        re.compile(
            r"\b(?:я учусь|учусь)\s+(?:на |в )?([А-Яа-яЁёA-Za-z\- ]{2,40})",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "interest",
        "hobby",
        "track_a_hobby",
        re.compile(
            r"\b(?:я играю на|играю на|я играю в|играю в)\s+([А-Яа-яЁёA-Za-z\- ]{2,40})",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "interest",
        "taste",
        "track_a_like",
        re.compile(
            r"\b(?:мне нравится|я люблю|люблю)\s+([А-Яа-яЁёA-Za-z\- ]{2,40})",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "health",
        "condition_mentioned",
        "track_a_health",
        re.compile(
            r"\b(?:я болею|болею|у меня болит)\s*([А-Яа-яЁёA-Za-z\- ]{0,40})",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "substance",
        "alcohol",
        "track_a_alcohol",
        re.compile(
            r"\b(?:я пью|пью|я не пью|не пью)\s*([А-Яа-яЁёA-Za-z\- ]{0,40})",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "substance",
        "nicotine",
        "track_a_smoke",
        re.compile(
            r"\b(?:я курю|курю|я не курю|бросил(?:а)? курить)\b",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "relation",
        "relationship_status",
        "track_a_rel",
        re.compile(
            r"\b(?:моя жена|мой муж|мой партнёр|моя партнёрша|я женат|я замужем)\b",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "relation",
        "pets",
        "track_a_pet",
        re.compile(
            r"\b(?:у меня есть|мой|моя)\s+(кот|кошка|собака|пёс)\b",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "faith",
        "confession_stated",
        "track_a_faith",
        re.compile(
            r"\b(?:я верю в|я атеист|я православн\w*|я мусульман\w*)\b",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "politics",
        "stance_stated",
        "track_a_politics",
        re.compile(
            r"\b(?:я голосую за|я голосовал(?:а)? за|моя позиция)\s*([А-Яа-яЁёA-Za-z\- ]{0,40})",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "lore",
        "housing",
        "track_a_housing",
        re.compile(
            r"\b(?:я живу в квартире|снимаю квартиру|моя квартира)\b",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "lore",
        "money_talk",
        "track_a_money",
        re.compile(
            r"\b(?:моя зарплата|я зарабатываю|мне платят)\b",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "lore",
        "nickname",
        "track_a_nick",
        re.compile(
            r"\b(?:меня зовут|мой ник)\s+([А-ЯЁA-Z][А-Яа-яЁёA-Za-z0-9_\-]+)",
            re.UNICODE,
        ),
    ),
)

_PEER_PATTERNS: tuple[tuple[str, str, str, re.Pattern[str]], ...] = (
    (
        "identity",
        "city",
        "track_b_city",
        re.compile(
            r"\b(?:живёт в|живет в|из)\s+([А-ЯЁA-Z][А-Яа-яЁёA-Za-z\-]+)",
            re.UNICODE,
        ),
    ),
    (
        "work",
        "profession",
        "track_b_job",
        re.compile(
            r"\b(?:работает|работаешь)\s+([А-Яа-яЁёA-Za-z\- ]{2,40})",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "interest",
        "hobby",
        "track_b_hobby",
        re.compile(
            r"\b(?:играет на|играешь на|играет в|играешь в)\s+([А-Яа-яЁёA-Za-z\- ]{2,40})",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "health",
        "condition_mentioned",
        "track_b_health",
        re.compile(r"\b(?:болеет|болеешь)\b", re.IGNORECASE | re.UNICODE),
    ),
    (
        "substance",
        "alcohol",
        "track_b_alcohol",
        re.compile(r"\b(?:пьёт|пьет|пьешь|не пьёт|не пьет)\b", re.IGNORECASE | re.UNICODE),
    ),
    (
        "relation",
        "relationship_status",
        "track_b_rel",
        re.compile(
            r"\b(?:его жена|её муж|ее муж|женат|замужем)\b",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "faith",
        "confession_stated",
        "track_b_faith",
        re.compile(r"\b(?:верит в|атеист|православн\w*)\b", re.IGNORECASE | re.UNICODE),
    ),
    (
        "politics",
        "stance_stated",
        "track_b_politics",
        re.compile(r"\b(?:голосует за|голосовал(?:а)? за)\b", re.IGNORECASE | re.UNICODE),
    ),
    (
        "lore",
        "money_talk",
        "track_b_money",
        re.compile(r"\b(?:его зарплата|её зарплата|ее зарплата)\b", re.IGNORECASE | re.UNICODE),
    ),
    (
        "lore",
        "nickname",
        "track_b_nick",
        re.compile(
            r"\b(?:его зовут|её зовут|ее зовут)\s+([А-ЯЁA-Z][А-Яа-яЁёA-Za-z0-9_\-]+)",
            re.UNICODE,
        ),
    ),
)

_HEDGE = re.compile(
    r"\b(?:кажется|вроде|типа|как бы|наверное|может быть|хз)\b",
    re.IGNORECASE | re.UNICODE,
)
_PAST = re.compile(
    r"\b(?:раньше|когда-то|больше не|уже не|переехал(?:а)?|бросил(?:а)?)\b",
    re.IGNORECASE | re.UNICODE,
)
_HYPO = re.compile(
    r"\b(?:если бы|допустим|представим|я бы)\b",
    re.IGNORECASE | re.UNICODE,
)
_NEG = re.compile(r"\b(?:не|нет|ни)\b", re.IGNORECASE | re.UNICODE)
_QUOTE_LINE = re.compile(r"^[ \t]*>", re.MULTILINE)


@dataclass(frozen=True, slots=True)
class ExtractedClaim:
    span_start: int
    span_end: int
    domain: str
    slot: str
    thing_norm: str
    modality: str
    polarity: str
    speech_act: str
    rule: str


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text or "")


def _config_hash(corpus_id: str, snapshot_id: str) -> str:
    payload = {
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "rules_version": RULES_VERSION,
        "domains": list(DOMAINS),
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _v2_span_metadata_verified(scan_rows: tuple[ScanRow, ...]) -> bool:
    """True when v2 quote/code span metadata is stored and hash-matched."""
    verified = False
    for row in scan_rows:
        if not isinstance(row.spans, list):
            continue
        if row.spans_of != text_hash(row.text or ""):
            return False
        verified = True
    return verified


def _fact_off_reason(scan: ArchiveScan) -> str | None:
    if scan.html_without_spans:
        return "html_fact_off"
    if scan.merged_archive and not _v2_span_metadata_verified(scan.rows):
        return "merged_without_spans"
    return None


def _own_for(row: ScanRow) -> str:
    spans = row.spans if row.spans_of == text_hash(row.text or "") else ()
    return nfc(
        own_text(
            row.text or "",
            forwarded=row.is_forwarded,
            spans=spans if isinstance(spans, list) else (),
        )
    )


def _line_quoted(text: str, start: int) -> bool:
    line_start = text.rfind("\n", 0, start) + 1
    return bool(_QUOTE_LINE.match(text[line_start:]))


def _span_is_own(row: ScanRow, text: str, start: int, end: int, own: str) -> bool:
    if row.is_forwarded or not own:
        return False
    if start < 0 or end > len(text) or start >= end:
        return False
    if _line_quoted(text, start):
        return False
    snippet = text[start:end].strip()
    if not snippet:
        return False
    return snippet in own or nfc(snippet) in own


def _modality_polarity(span: str, window: str) -> tuple[str, str, str]:
    blob = f"{window} {span}"
    polarity = "denied" if _NEG.search(span) or _NEG.search(window[:12]) else "asserted"
    if _HYPO.search(blob):
        return "hypothetical_or_roleplay", polarity, "hypothetical"
    if _HEDGE.search(blob):
        return "hedged", polarity, "hedge"
    if _PAST.search(blob):
        return "past_or_changed", polarity, "assertion"
    if "?" in span:
        return "hedged", "unknown", "question"
    return "literal_assertion", polarity, "assertion"


def _thing_norm(match: re.Match[str], fallback: str) -> str:
    if match.lastindex:
        value = nfc(match.group(1) or "").strip(" .,!;:")
        if value:
            return value.casefold()[:240]
    return nfc(fallback).casefold()[:240]


def _window(text: str, start: int, end: int, radius: int = 24) -> str:
    return text[max(0, start - radius) : min(len(text), end + radius)]


def extract_track_a(row: ScanRow) -> list[ExtractedClaim]:
    text = nfc(row.text or "")
    own = _own_for(row)
    if row.sender_id is None or not own:
        return []
    if not _FIRST_PERSON.search(own):
        return []
    claims: list[ExtractedClaim] = []
    for domain, slot, rule, pattern in _PATTERNS:
        for match in pattern.finditer(text):
            start, end = match.start(), match.end()
            if not _span_is_own(row, text, start, end, own):
                continue
            window = _window(text, start, end)
            if not _FIRST_PERSON.search(window) and not _FIRST_PERSON.search(own):
                continue
            modality, polarity, speech_act = _modality_polarity(match.group(0), window)
            claims.append(
                ExtractedClaim(
                    span_start=start,
                    span_end=end,
                    domain=domain,
                    slot=slot,
                    thing_norm=_thing_norm(match, slot),
                    modality=modality,
                    polarity=polarity,
                    speech_act=speech_act,
                    rule=rule,
                )
            )
    return claims


def extract_track_b_spans(row: ScanRow) -> list[ExtractedClaim]:
    text = nfc(row.text or "")
    own = _own_for(row)
    if row.sender_id is None or not own:
        return []
    claims: list[ExtractedClaim] = []
    for domain, slot, rule, pattern in _PEER_PATTERNS:
        for match in pattern.finditer(text):
            start, end = match.start(), match.end()
            if not _span_is_own(row, text, start, end, own):
                continue
            window = _window(text, start, end)
            modality, polarity, speech_act = _modality_polarity(match.group(0), window)
            claims.append(
                ExtractedClaim(
                    span_start=start,
                    span_end=end,
                    domain=domain,
                    slot=slot,
                    thing_norm=_thing_norm(match, slot),
                    modality=modality,
                    polarity=polarity,
                    speech_act=speech_act,
                    rule=rule,
                )
            )
    return claims


CPIE_DECISION_MEMBER = "resolved_member"
ALIAS_FALLBACK_METHOD = "alias_fallback"


def _cpie_confidence(row: ProfileMentionResolution) -> float:
    payload = row.posterior_json if isinstance(row.posterior_json, dict) else {}
    values: list[float] = []
    for raw in payload.values():
        try:
            values.append(float(raw))
        except (TypeError, ValueError):
            continue
    if values:
        return max(0.0, min(1.0, max(values)))
    return 0.80


def _load_cpie_mentions(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[tuple[str, str], list[ProfileMentionResolution]] | None:
    rows = list(
        session.scalars(
            select(ProfileMentionResolution).where(
                ProfileMentionResolution.corpus_id == corpus_id,
                ProfileMentionResolution.snapshot_id == snapshot_id,
            )
        )
    )
    if not rows:
        return None
    grouped: dict[tuple[str, str], list[ProfileMentionResolution]] = {}
    for row in rows:
        grouped.setdefault((row.message_id, row.revision_id), []).append(row)
    for key in grouped:
        grouped[key].sort(key=lambda item: (item.span_start, item.span_end, item.id))
    return grouped


def _resolve_track_b_from_cpie(
    mentions: list[ProfileMentionResolution],
    *,
    speaker_id: str,
) -> Resolution:
    members = [
        row
        for row in mentions
        if row.decision == CPIE_DECISION_MEMBER
        and row.target_participant_id
        and row.target_participant_id != speaker_id
    ]
    targets = {row.target_participant_id for row in members}
    if len(targets) != 1:
        return Resolution(None, None, 0.0, None, None, None, "cpie_unresolved")
    chosen = members[0]
    method = (chosen.method or CPIE_DECISION_MEMBER)[:24]
    audience = "direct_to_target" if chosen.is_reply_to_target else "about_absent"
    return Resolution(
        target_id=chosen.target_participant_id,
        method=method,
        confidence=_cpie_confidence(chosen),
        address_span_start=chosen.span_start,
        address_span_end=chosen.span_end,
        audience=audience,
        abstain_reason=None,
    )


def _resolve_track_b_for_row(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    row: ScanRow,
    cpie_index: dict[tuple[str, str], list[ProfileMentionResolution]] | None,
) -> Resolution:
    if row.sender_id is None:
        return Resolution(None, None, 0.0, None, None, None, "unresolved_sender")
    if cpie_index is not None:
        return _resolve_track_b_from_cpie(
            cpie_index.get((row.message_id, row.revision_id), []),
            speaker_id=row.sender_id,
        )
    resolution = resolve_track_b_target(
        session,
        corpus_id,
        snapshot_id,
        speaker_id=row.sender_id,
        conversation_id=row.conversation_id,
        reply_to_external_id=row.reply_to_external_id,
        text=nfc(row.text or ""),
    )
    if resolution.target_id is None:
        return resolution
    return Resolution(
        target_id=resolution.target_id,
        method=ALIAS_FALLBACK_METHOD,
        confidence=float(resolution.confidence),
        address_span_start=resolution.address_span_start,
        address_span_end=resolution.address_span_end,
        audience=resolution.audience,
        abstain_reason=resolution.abstain_reason,
    )


def _play_map(
    session: Session, corpus_id: str, snapshot_id: str, message_ids: list[str]
) -> tuple[dict[str, dict[str, bool]], str | None]:
    if not message_ids:
        return {}, None
    try:
        found = play_cues(session, corpus_id, snapshot_id, message_ids)
    except Exception as exc:
        return {}, type(exc).__name__
    return found or {}, None


def _vetoed(bits: dict[str, bool] | None) -> bool:
    if not bits:
        return False
    return any(bool(bits.get(name)) for name in PLAY_BITS)


def _claim_state(modality: str, domain: str, play: bool, track: str, confidence: float) -> str:
    if play:
        return "vetoed_play"
    if modality in {"hypothetical_or_roleplay", "quoted_or_forwarded", "ironic_or_teasing"}:
        return "queued"
    if track == "peer" and confidence < 0.80:
        return "queued"
    if domain in {"health", "substance", "relation", "faith", "politics"}:
        return "queued"
    if modality in {"literal_assertion", "past_or_changed"}:
        return "shown"
    return "queued"


def run_fact_extraction(
    session: Session, corpus_id: str, snapshot_id: str
) -> dict[str, Any]:
    scan = scan_snapshot(session, corpus_id, snapshot_id)
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        raise LookupError("snapshot_not_found")
    run = ProfileFactRun(
        id=new_id(),
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        rules_version=RULES_VERSION,
        config_hash=_config_hash(corpus_id, snapshot_id),
        status="running",
        created_at=now_utc(),
    )
    session.add(run)
    session.flush()

    off_reason = _fact_off_reason(scan)
    if off_reason is not None:
        run.status = "off"
        run.finished_at = now_utc()
        run.summary = {
            "fact_tracks_off": True,
            "html_without_spans": scan.html_without_spans,
            "merged_archive": scan.merged_archive,
            "self_claims": 0,
            "peer_claims": 0,
            "reason": off_reason,
        }
        session.flush()
        return {
            "run_id": run.id,
            "status": run.status,
            "summary": run.summary,
        }

    ensure_bindings(session, corpus_id, snapshot_id)
    session.execute(
        delete(ProfileSelfFactClaim).where(
            ProfileSelfFactClaim.corpus_id == corpus_id,
            ProfileSelfFactClaim.snapshot_id == snapshot_id,
            ProfileSelfFactClaim.run_id == run.id,
        )
    )
    session.execute(
        delete(ProfilePeerFactClaim).where(
            ProfilePeerFactClaim.corpus_id == corpus_id,
            ProfilePeerFactClaim.snapshot_id == snapshot_id,
            ProfilePeerFactClaim.run_id == run.id,
        )
    )

    message_ids = [row.message_id for row in scan.rows]
    play, play_error_type = _play_map(session, corpus_id, snapshot_id, message_ids)
    play_cues_unavailable = play_error_type is not None
    cpie_index = _load_cpie_mentions(session, corpus_id, snapshot_id)
    self_count = 0
    peer_count = 0
    skipped_unresolved = 0

    for row in scan.rows:
        if row.sender_id is None:
            skipped_unresolved += 1
            continue
        bits = play.get(row.message_id)
        play_hit = True if play_cues_unavailable else _vetoed(bits)
        observed = row.sent_at if row.sent_at.tzinfo else row.sent_at.replace(tzinfo=UTC)
        for claim in extract_track_a(row):
            session.add(
                ProfileSelfFactClaim(
                    id=new_id(),
                    corpus_id=corpus_id,
                    run_id=run.id,
                    snapshot_id=snapshot_id,
                    speaker_id=row.sender_id,
                    target_id=row.sender_id,
                    message_id=row.message_id,
                    revision_id=row.revision_id,
                    span_start=claim.span_start,
                    span_end=claim.span_end,
                    domain=claim.domain,
                    slot=claim.slot,
                    thing_norm=claim.thing_norm,
                    modality=claim.modality,
                    polarity=claim.polarity,
                    speech_act=claim.speech_act,
                    observed_at=observed,
                    state=_claim_state(claim.modality, claim.domain, play_hit, "self", 1.0),
                    rule=claim.rule,
                    rules_version=RULES_VERSION,
                )
            )
            self_count += 1
        peer_spans = extract_track_b_spans(row)
        if not peer_spans:
            continue
        resolution = _resolve_track_b_for_row(
            session, corpus_id, snapshot_id, row, cpie_index
        )
        if resolution.target_id is None or resolution.target_id == row.sender_id:
            continue
        audience = resolution.audience
        own = _own_for(row)
        if audience == "about_absent" and _SECOND_PERSON.search(own):
            audience = "group_with_target"
        for claim in peer_spans:
            session.add(
                ProfilePeerFactClaim(
                    id=new_id(),
                    corpus_id=corpus_id,
                    run_id=run.id,
                    snapshot_id=snapshot_id,
                    speaker_id=row.sender_id,
                    target_id=resolution.target_id,
                    message_id=row.message_id,
                    revision_id=row.revision_id,
                    span_start=claim.span_start,
                    span_end=claim.span_end,
                    address_span_start=resolution.address_span_start,
                    address_span_end=resolution.address_span_end,
                    resolution_method=(
                        resolution.method
                        or (
                            ALIAS_FALLBACK_METHOD
                            if cpie_index is None
                            else CPIE_DECISION_MEMBER
                        )
                    )[:24],
                    resolution_confidence=float(resolution.confidence),
                    audience=audience,
                    domain=claim.domain,
                    slot=claim.slot,
                    thing_norm=claim.thing_norm,
                    modality=claim.modality,
                    polarity=claim.polarity,
                    speech_act=claim.speech_act,
                    observed_at=observed,
                    state=_claim_state(
                        claim.modality,
                        claim.domain,
                        play_hit,
                        "peer",
                        float(resolution.confidence),
                    ),
                    rule=claim.rule,
                    rules_version=RULES_VERSION,
                )
            )
            peer_count += 1

    run.status = "finished"
    run.finished_at = now_utc()
    run.summary = {
        "fact_tracks_off": False,
        "self_claims": self_count,
        "peer_claims": peer_count,
        "skipped_unresolved": skipped_unresolved,
        "play_veto": "unavailable" if play_cues_unavailable else ("on" if play else "off"),
        "play_cues_status": (
            "play_cues_unavailable" if play_cues_unavailable else "ok"
        ),
        "play_cues_error_type": play_error_type,
        "track_b_resolution": "cpie" if cpie_index is not None else ALIAS_FALLBACK_METHOD,
    }
    session.flush()
    return {"run_id": run.id, "status": run.status, "summary": run.summary}


__all__ = [
    "ALIAS_FALLBACK_METHOD",
    "CPIE_DECISION_MEMBER",
    "DOMAINS",
    "PROVENANCE_PEER",
    "PROVENANCE_SELF",
    "RULES_VERSION",
    "extract_track_a",
    "extract_track_b_spans",
    "run_fact_extraction",
]
