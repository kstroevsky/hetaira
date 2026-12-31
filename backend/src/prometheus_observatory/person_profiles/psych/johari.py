"""Computational Johari display geometry. Not a validated psychometric instrument.

Four-quadrant comparison of Stream A (self-disclosed / questionnaires), Stream B
(observable acts), and Stream C (peer-attributed facts). Cites [HIGG87] with any
[LUFT55] mention. Unknown stays unknown. Never infers unconscious content.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ...models import (
    CorpusVisibilityPolicy,
    ProfilePeerFactClaim,
    ProfileSelfFactClaim,
    PsychJohariCell,
    PsychQuestionnaire,
    new_id,
)
from .narrative import own_codepoint_span, snapshot_own_spans, spans_for_message
from .observables import SnapshotCoding, nfc

JOHARI_CAVEAT = (
    "Вычислительное окно Джохари — геометрия показа, не валидированный "
    "психометрический инструмент. Четыре квадранта следуют [LUFT55] только "
    "со вторичной сверкой; расхождение самомодели опирается на [HIGG87]."
)
QUADRANTS = ("open", "blind", "hidden", "unknown")
PUBLIC_SAFE_HIDDEN = frozenset({"health", "substance", "relation", "faith", "politics"})
COMPETING_JOHARI = (
    "Тема разговора или роль в треде могли сделать признак заметным без устойчивой черты.",
    "Молчание в самоописании не равно отсутствию признака.",
)
STREAM_KNOWN = "known"
STREAM_SILENT = "silent"
STREAM_RARE = "rare"
ACT_PATTERNS: dict[str, re.Pattern[str]] = {
    "warmth": re.compile(
        r"\b(понимаю|согласен|согласна|хорошо что|рад что|рада что)\b",
        re.IGNORECASE,
    ),
    "dominance": re.compile(r"\b(сделай|нужно чтобы|прошу|давай|требую)\b", re.IGNORECASE),
    "disclose": re.compile(
        r"\b(я чувствую|мне страшно|мне грустно|расскажу|признаюсь|честно говоря)\b",
        re.IGNORECASE,
    ),
    "conflict": re.compile(r"\b(не согласен|спор|ошибка|неправ|конфликт)\b", re.IGNORECASE),
    "humour": re.compile(r"\b(хаха|ахах|шучу|смешно)\b", re.IGNORECASE),
    "hedge": re.compile(
        r"\b(кажется|возможно|наверное|может быть|пожалуй|извини\w*|прости\w*)\b",
        re.IGNORECASE,
    ),
    "withdraw": re.compile(
        r"\b(ладно|неважно|проехали|не буду спорить|молчу)\b",
        re.IGNORECASE,
    ),
}
ACT_FROM_TURN = {
    "warm_reply": "warmth",
    "direct": "dominance",
    "disclose": "disclose",
    "conflict": "conflict",
    "humour_affiliative": "humour",
    "hedge": "hedge",
    "withdraw": "withdraw",
}
CONSTRUCT_ALIASES = {
    "warmth": "act:warmth",
    "warm": "act:warmth",
    "dominance": "act:dominance",
    "direct": "act:dominance",
    "disclose": "act:disclose",
    "disclosure": "act:disclose",
    "conflict": "act:conflict",
    "humour": "act:humour",
    "humor": "act:humour",
    "hedge": "act:hedge",
    "withdraw": "act:withdraw",
}


def _policy(session: Session, corpus_id: str) -> tuple[bool, dict[str, bool]]:
    row = session.execute(
        select(CorpusVisibilityPolicy).where(CorpusVisibilityPolicy.corpus_id == corpus_id)
    ).scalar_one_or_none()
    if row is None:
        return False, {}
    domains = row.domains_visible if isinstance(row.domains_visible, dict) else {}
    visible = {str(key): bool(value) for key, value in domains.items()}
    return bool(row.public_safe_view), visible


def _domain_allowed(domain: str, *, public_safe: bool, domains_visible: Mapping[str, bool]) -> bool:
    if public_safe and domain in PUBLIC_SAFE_HIDDEN:
        return False
    return not (domain in domains_visible and not domains_visible[domain])


def _construct_key(domain: str, slot: str, thing_norm: str = "") -> str:
    for token in (slot, thing_norm, domain):
        alias = CONSTRUCT_ALIASES.get(nfc(str(token)).strip().lower())
        if alias:
            return alias
    if domain == "act" and slot:
        return f"act:{slot}"[:40]
    return f"{domain}:{slot}"[:40]


def _self_claims(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    participant_id: str,
    *,
    public_safe: bool,
    domains_visible: Mapping[str, bool],
) -> dict[str, list[dict[str, Any]]]:
    rows = session.execute(
        select(ProfileSelfFactClaim).where(
            ProfileSelfFactClaim.corpus_id == corpus_id,
            ProfileSelfFactClaim.snapshot_id == snapshot_id,
            ProfileSelfFactClaim.target_id == participant_id,
            ProfileSelfFactClaim.speaker_id == participant_id,
        )
    ).scalars()
    found: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if not _domain_allowed(
            row.domain, public_safe=public_safe, domains_visible=domains_visible
        ):
            continue
        key = _construct_key(row.domain, row.slot, row.thing_norm)
        found[key].append(
            {
                "claim_id": row.id,
                "message_id": row.message_id,
                "revision_id": row.revision_id,
                "span_start": row.span_start,
                "span_end": row.span_end,
                "stream": "self_disclosed",
            }
        )
    return found


def _peer_claims(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    participant_id: str,
    *,
    public_safe: bool,
    domains_visible: Mapping[str, bool],
    blocked_speakers: set[str],
) -> dict[str, list[dict[str, Any]]]:
    rows = session.execute(
        select(ProfilePeerFactClaim).where(
            ProfilePeerFactClaim.corpus_id == corpus_id,
            ProfilePeerFactClaim.snapshot_id == snapshot_id,
            ProfilePeerFactClaim.target_id == participant_id,
        )
    ).scalars()
    found: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if row.speaker_id is None or row.speaker_id in blocked_speakers:
            continue
        if row.speaker_id == participant_id:
            continue
        if not _domain_allowed(
            row.domain, public_safe=public_safe, domains_visible=domains_visible
        ):
            continue
        key = _construct_key(row.domain, row.slot, row.thing_norm)
        found[key].append(
            {
                "claim_id": row.id,
                "message_id": row.message_id,
                "revision_id": row.revision_id,
                "span_start": row.span_start,
                "span_end": row.span_end,
                "stream": "peer_attributed",
            }
        )
    return found


def _questionnaire_constructs(
    session: Session, corpus_id: str, participant_id: str
) -> dict[str, list[dict[str, Any]]]:
    rows = session.execute(
        select(PsychQuestionnaire).where(
            PsychQuestionnaire.corpus_id == corpus_id,
            PsychQuestionnaire.participant_id == participant_id,
        )
    ).scalars()
    found: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        bands = row.bands if isinstance(row.bands, dict) else {}
        for facet, band in sorted(bands.items()):
            key = f"q:{row.instrument}:{facet}"[:40]
            found[key].append(
                {
                    "instrument": row.instrument,
                    "facet": str(facet),
                    "band": band,
                    "stream": "self_report",
                }
            )
    return found


def _observed_acts(
    coding: SnapshotCoding,
    participant_id: str,
    spans_by_message: Mapping[str, Sequence[Any]] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    found: dict[str, list[dict[str, Any]]] = defaultdict(list)
    turns = coding.by_person.get(participant_id, [])
    n = max(len(turns), 1)
    counts: dict[str, int] = defaultdict(int)
    for turn in turns:
        for act, construct in ACT_FROM_TURN.items():
            if act not in turn.acts:
                continue
            pattern = ACT_PATTERNS[construct]
            span = own_codepoint_span(
                turn.text, pattern, spans_for_message(spans_by_message, turn.message_id)
            )
            if span is None:
                continue
            key = f"act:{construct}"
            counts[key] += 1
            found[key].append(
                {
                    "message_id": turn.message_id,
                    "revision_id": turn.revision_id,
                    "span_start": span[0],
                    "span_end": span[1],
                    "stream": "observable",
                }
            )
    rare = {key for key, count in counts.items() if count / n < 0.05}
    for key in rare:
        for item in found[key]:
            item["rare"] = True
    return found


def _quadrant(stream_a: str, stream_b: str, stream_c: str) -> str:
    a_known = stream_a == STREAM_KNOWN
    b_known = stream_b == STREAM_KNOWN
    c_known = stream_c == STREAM_KNOWN
    b_rare_or_silent = stream_b in {STREAM_SILENT, STREAM_RARE}
    if a_known and b_known and c_known:
        return "open"
    if b_known and c_known and not a_known:
        return "blind"
    if a_known and b_rare_or_silent:
        return "hidden"
    return "unknown"


def compute_johari_cells(
    session: Session,
    coding: SnapshotCoding,
    participant_id: str,
    *,
    blocked_speakers: set[str] | None = None,
    spans_by_message: Mapping[str, Sequence[Any]] | None = None,
) -> list[dict[str, Any]]:
    public_safe, domains_visible = _policy(session, coding.corpus_id)
    blocked = blocked_speakers or set()
    own_spans = spans_by_message
    if own_spans is None:
        own_spans = snapshot_own_spans(session, coding.corpus_id, coding.snapshot_id)
    stream_a = _self_claims(
        session,
        coding.corpus_id,
        coding.snapshot_id,
        participant_id,
        public_safe=public_safe,
        domains_visible=domains_visible,
    )
    questionnaires = _questionnaire_constructs(session, coding.corpus_id, participant_id)
    for key, items in questionnaires.items():
        stream_a[key].extend(items)
    stream_b = _observed_acts(coding, participant_id, own_spans)
    stream_c = _peer_claims(
        session,
        coding.corpus_id,
        coding.snapshot_id,
        participant_id,
        public_safe=public_safe,
        domains_visible=domains_visible,
        blocked_speakers=blocked,
    )
    keys = sorted(set(stream_a) | set(stream_b) | set(stream_c))
    cells: list[dict[str, Any]] = []
    for key in keys:
        a_items = stream_a.get(key) or []
        b_items = stream_b.get(key) or []
        c_items = stream_c.get(key) or []
        a_state = STREAM_KNOWN if a_items else STREAM_SILENT
        if b_items and all(item.get("rare") for item in b_items):
            b_state = STREAM_RARE
        elif b_items:
            b_state = STREAM_KNOWN
        else:
            b_state = STREAM_SILENT
        c_state = STREAM_KNOWN if c_items else STREAM_SILENT
        quadrant = _quadrant(a_state, b_state if b_state != STREAM_RARE else STREAM_SILENT, c_state)
        evidence = {
            "stream_a": a_items[:6],
            "stream_b": b_items[:6],
            "stream_c": c_items[:6],
            "caveat": JOHARI_CAVEAT,
            "public_safe_view": public_safe,
            "instrument": False,
        }
        cells.append(
            {
                "participant_id": participant_id,
                "construct_key": key,
                "stream_a": a_state,
                "stream_b": b_state,
                "stream_c": c_state,
                "quadrant": quadrant,
                "competing": list(COMPETING_JOHARI),
                "evidence": evidence,
                "state": "kept" if quadrant != "unknown" else "unknown",
            }
        )
    if not cells:
        cells.append(
            {
                "participant_id": participant_id,
                "construct_key": "unknown:none",
                "stream_a": STREAM_SILENT,
                "stream_b": STREAM_SILENT,
                "stream_c": STREAM_SILENT,
                "quadrant": "unknown",
                "competing": list(COMPETING_JOHARI),
                "evidence": {
                    "stream_a": [],
                    "stream_b": [],
                    "stream_c": [],
                    "caveat": JOHARI_CAVEAT,
                    "public_safe_view": public_safe,
                    "instrument": False,
                },
                "state": "unknown",
            }
        )
    return cells


def replace_johari_rows(
    session: Session,
    *,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    rows: Sequence[dict[str, Any]],
) -> int:
    session.execute(
        delete(PsychJohariCell).where(
            PsychJohariCell.corpus_id == corpus_id,
            PsychJohariCell.snapshot_id == snapshot_id,
        )
    )
    written = 0
    seen: set[tuple[str, str]] = set()
    for row in rows:
        key = (str(row["participant_id"]), str(row["construct_key"]))
        if key in seen:
            continue
        seen.add(key)
        session.add(
            PsychJohariCell(
                id=new_id(),
                corpus_id=corpus_id,
                run_id=run_id,
                snapshot_id=snapshot_id,
                participant_id=str(row["participant_id"]),
                construct_key=str(row["construct_key"])[:40],
                stream_a=str(row["stream_a"])[:16],
                stream_b=str(row["stream_b"])[:16],
                stream_c=str(row["stream_c"])[:16],
                quadrant=str(row["quadrant"])[:32],
                competing=list(row["competing"]),
                evidence=dict(row["evidence"]),
                state=str(row["state"])[:16],
            )
        )
        written += 1
    session.flush()
    return written
