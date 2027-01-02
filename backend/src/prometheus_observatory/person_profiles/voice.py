"""P-8 own words and signs, plus the P-9 tone seam helper."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import defaultdict
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..excluded_people import excluded_participants
from ..models import (
    Participant,
    PersonFinding,
    PersonMessageFact,
    SnapshotToneFact,
    new_id,
)
from ..person_rules.harmless import is_harmless
from ..tone.reactions import (
    _person_reactions_from_named,
    build_reaction_pair_context,
    person_reactions,
)
from ..tone.signs import SignSnapshotIndex, build_sign_snapshot_index, person_expression
from ._common import canonical_map, join_facts, profile_off_ids
from .gate import (
    EvidenceRef,
    PersonActivity,
    chat_level_icc,
    comparison_group,
    daily_rates,
    differs_from_group,
    evaluate_day_series,
    quartile_summary,
    select_counterexamples,
)
from .message_facts import own_words_of
from .scan import ArchiveScan, ScanRow, as_utc
from .topics import noun_tokens

KIND_OWN_WORD = "own_word"
KIND_P9 = "p9_jokes"
P8_MIN_DAYS = 10
P8_MAX_ITEMS = 8
P8_Z = 3.0
P8_ALPHA0 = 500.0
_TOKEN = re.compile(r"[0-9A-Za-zА-Яа-яЁё]+", re.UNICODE)
_PUNCT = re.compile(r"\){1,3}|\({1,3}|\.{3}|…+|!{1,3}|\?{1,3}")
_PROF05_DROP = frozenset(
    {
        "person_share",
        "chat_share",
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


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text or "")


def _canonical_map(session: Session, corpus_id: str) -> dict[str, str]:
    return canonical_map(session, corpus_id)


def _profile_off_ids(session: Session, corpus_id: str) -> set[str]:
    return profile_off_ids(session, corpus_id)


def _member_names(session: Session, corpus_id: str) -> set[str]:
    names: set[str] = set()
    for display, pseudo in session.execute(
        select(Participant.display_name, Participant.pseudonym).where(
            Participant.corpus_id == corpus_id
        )
    ).all():
        for raw in (display, pseudo):
            for token in _TOKEN.findall(_nfc(raw or "").casefold()):
                if len(token) >= 2:
                    names.add(token)
    return names


def _join_facts(
    session: Session, scan: ArchiveScan
) -> list[tuple[PersonMessageFact, ScanRow]]:
    return join_facts(session, scan.corpus_id, scan.snapshot_id, scan)


def _voice_tokens(text: str, banned: set[str]) -> set[str]:
    found: set[str] = set()
    normalized = _nfc(text)
    for token in _TOKEN.findall(normalized.casefold()):
        if len(token) < 2 or token in banned:
            continue
        found.add(token)
    for mark in _PUNCT.findall(normalized):
        found.add(mark)
    return found


def _month_key(row: ScanRow) -> str:
    utc = as_utc(row.sent_at)
    return f"{utc.year:04d}-{utc.month:02d}"


def _log_odds_z(
    y_i: float,
    n_i: float,
    y_j: float,
    n_j: float,
    y_all: float,
    n_all: float,
) -> float:
    prior = (y_all + 0.5) / (n_all + 1.0)
    alpha_0 = min(P8_ALPHA0, max(5.0, 0.25 * n_all))
    alpha_w = max(alpha_0 * prior, 0.01)
    left = (y_i + alpha_w) / max(n_i + alpha_0 - y_i - alpha_w, 1e-9)
    right = (y_j + alpha_w) / max(n_j + alpha_0 - y_j - alpha_w, 1e-9)
    delta = math.log(left) - math.log(right)
    var = 1.0 / (y_i + alpha_w) + 1.0 / (y_j + alpha_w)
    if var <= 0.0:
        return 0.0
    return delta / math.sqrt(var)


def _half_days(days: list[int]) -> tuple[set[int], set[int]]:
    ordered = sorted(days)
    cut = max(1, len(ordered) // 2)
    return set(ordered[:cut]), set(ordered[cut:] or ordered[:cut])


def tone_facts_exist(session: Session, corpus_id: str, snapshot_id: str) -> bool:
    count = session.execute(
        select(func.count())
        .select_from(SnapshotToneFact)
        .where(
            SnapshotToneFact.corpus_id == corpus_id,
            SnapshotToneFact.snapshot_id == snapshot_id,
        )
    ).scalar_one()
    return int(count or 0) > 0


def _strip_prof05(item: dict[str, Any]) -> dict[str, Any]:
    cleaned = {key: value for key, value in item.items() if key not in _PROF05_DROP}
    evidence = []
    for ref in cleaned.get("evidence") or []:
        if not isinstance(ref, dict):
            continue
        message_id = ref.get("message_id")
        revision_id = ref.get("revision_id")
        if message_id and revision_id:
            evidence.append({"message_id": message_id, "revision_id": revision_id})
        elif message_id:
            evidence.append({"message_id": message_id})
    if "evidence" in cleaned:
        cleaned["evidence"] = evidence
    return cleaned


def _p9_payload(expression: dict[str, Any], reactions: dict[str, Any]) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for raw in expression.get("items") or []:
        if not isinstance(raw, dict):
            continue
        sign_key = str(raw.get("sign_key") or "")
        if sign_key and not is_harmless(sign_key):
            continue
        items.append(_strip_prof05(raw))
    reaction_items: list[dict[str, Any]] = []
    for raw in reactions.get("items") or []:
        if not isinstance(raw, dict):
            continue
        reaction_items.append(_strip_prof05(raw))
    state = "shown" if items or reaction_items else "off"
    reason = None
    if state == "off":
        reason = expression.get("reason") or reactions.get("reason") or "no_difference_visible"
    return {
        "state": state,
        "reason": reason,
        "items": items,
        "reactions": reaction_items,
        "expression_reason": expression.get("reason"),
        "reactions_reason": reactions.get("reason"),
    }


def person_p9(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    participant_id: str,
    *,
    index: SignSnapshotIndex | None = None,
) -> dict[str, Any]:
    """P-9: tone signs only. Off when tone facts are absent. PROF-05 strips shares."""
    participant = session.get(Participant, participant_id)
    if participant is None or participant.corpus_id != corpus_id:
        return {"state": "off", "reason": "not_found", "items": []}
    if participant_id in _profile_off_ids(session, corpus_id):
        return {"state": "off", "reason": "profile_off", "items": []}
    if not tone_facts_exist(session, corpus_id, snapshot_id):
        return {"state": "off", "reason": "tone_absent", "items": []}
    expression = person_expression(
        session, corpus_id, snapshot_id, participant_id, index=index
    )
    reactions = person_reactions(session, corpus_id, snapshot_id, participant_id)
    return _p9_payload(expression, reactions)


def compute_voice_findings(
    session: Session,
    scan: ArchiveScan,
    *,
    run_id: str,
    owner_participant_id: str | None = None,
) -> list[dict[str, Any]]:
    """P-8 distinctive words/signs and P-9 tone helper findings."""
    canonical = _canonical_map(session, scan.corpus_id)
    off_ids = _profile_off_ids(session, scan.corpus_id)
    excluded = excluded_participants(session, scan.corpus_id)
    banned = _member_names(session, scan.corpus_id)
    joined = _join_facts(session, scan)
    findings: list[dict[str, Any]] = []

    people_days: dict[str, set[int]] = defaultdict(set)
    people_months: dict[str, set[str]] = defaultdict(set)
    people_messages: dict[str, int] = defaultdict(int)
    day_tokens: dict[str, dict[int, set[str]]] = defaultdict(lambda: defaultdict(set))
    refs: dict[tuple[str, str], list[EvidenceRef]] = defaultdict(list)
    chat_day_uses: dict[str, int] = defaultdict(int)
    chat_days = 0
    seen_chat_days: set[tuple[str, int]] = set()

    html_off = bool(scan.html_without_spans or scan.fact_tracks_off)
    noun_text_cache: dict[str, frozenset[str]] = {}
    noun_lemma_cache: dict[str, str | None] = {}
    noun_name_cache: dict[str, bool] = {}

    for fact, row in joined:
        if row.sender_id is None:
            continue
        person = canonical.get(row.sender_id, row.sender_id)
        if person in off_ids or person in excluded:
            continue
        people_days[person].add(fact.day)
        people_months[person].add(_month_key(row))
        people_messages[person] += 1
        own = own_words_of(row)
        tokens = _voice_tokens(
            own,
            banned
            | noun_tokens(
                own,
                cache=noun_text_cache,
                lemma_cache=noun_lemma_cache,
                name_cache=noun_name_cache,
            ),
        )
        day_tokens[person][fact.day].update(tokens)
        key = (person, fact.day)
        if key not in seen_chat_days:
            seen_chat_days.add(key)
            chat_days += 1
            for token in tokens:
                chat_day_uses[token] += 1
        for token in tokens:
            refs[(person, token)].append(
                EvidenceRef(
                    message_id=row.message_id,
                    revision_id=row.revision_id,
                    day=fact.day,
                    sent_at=as_utc(row.sent_at),
                    fits=True,
                    length=len(own),
                    situation="own",
                )
            )

    visible = sorted(people_days)
    activities = [
        PersonActivity(
            participant_id=person,
            messages=people_messages[person],
            months=frozenset(people_months[person]),
        )
        for person in visible
    ]
    activity_by_id = {item.participant_id: item for item in activities}

    token_person_days: dict[str, dict[str, set[int]]] = defaultdict(lambda: defaultdict(set))
    for person, days_map in day_tokens.items():
        for day, tokens in days_map.items():
            for token in tokens:
                token_person_days[token][person].add(day)
    day_total = {person: float(len(people_days[person])) for person in visible}
    icc_by_token: dict[str, float] = {}
    noun_token_cache: dict[str, set[str]] = {}
    joined_by_person_day: dict[tuple[str, int], list[tuple[Any, ScanRow]]] = defaultdict(list)
    for fact, row in joined:
        if row.sender_id is None:
            continue
        mapped = canonical.get(row.sender_id, row.sender_id)
        joined_by_person_day[(mapped, fact.day)].append((fact, row))

    def _nouns(token: str) -> set[str]:
        cached = noun_token_cache.get(token)
        if cached is None:
            cached = noun_tokens(
                token,
                cache=noun_text_cache,
                lemma_cache=noun_lemma_cache,
                name_cache=noun_name_cache,
            )
            noun_token_cache[token] = cached
        return cached

    def _icc(token: str) -> float:
        cached = icc_by_token.get(token)
        if cached is None:
            cached = chat_level_icc(
                {
                    other: daily_rates(
                        [
                            (
                                1.0 if day in token_person_days[token].get(other, ()) else 0.0,
                                1.0,
                            )
                            for day in sorted(people_days[other])
                        ]
                    )
                    for other in visible
                }
            )
            icc_by_token[token] = cached
        return cached

    participant_ids = {
        row[0]
        for row in session.execute(
            select(Participant.id).where(Participant.corpus_id == scan.corpus_id)
        ).all()
    }
    tone_on = tone_facts_exist(session, scan.corpus_id, scan.snapshot_id)
    sign_index = None
    reaction_ctx = None
    if tone_on:
        sign_index = build_sign_snapshot_index(session, scan.corpus_id, scan.snapshot_id)
        reaction_ctx = build_reaction_pair_context(
            session, scan.corpus_id, scan.snapshot_id
        )
    p9_by_person: dict[str, dict[str, Any]] = {}
    for person in visible:
        if person not in participant_ids:
            p9_by_person[person] = {"state": "off", "reason": "not_found", "items": []}
            continue
        if person in off_ids:
            p9_by_person[person] = {"state": "off", "reason": "profile_off", "items": []}
            continue
        if not tone_on or reaction_ctx is None:
            p9_by_person[person] = {"state": "off", "reason": "tone_absent", "items": []}
            continue
        expression = person_expression(
            session, scan.corpus_id, scan.snapshot_id, person, index=sign_index
        )
        if person in reaction_ctx.profile_off_ids:
            reactions = {"reason": "profile_off", "items": []}
        else:
            reactions = _person_reactions_from_named(
                reaction_ctx.named,
                reaction_ctx.coverage,
                scan.corpus_id,
                scan.snapshot_id,
                person,
            )
        p9_by_person[person] = _p9_payload(expression, reactions)

    for person in visible:
        p9 = p9_by_person[person]
        findings.append(
            {
                "corpus_id": scan.corpus_id,
                "run_id": run_id,
                "snapshot_id": scan.snapshot_id,
                "participant_id": person,
                "about_participant_id": None,
                "kind": KIND_P9,
                "subject_key": "tone_signs",
                "payload": {
                    "reason": p9.get("reason"),
                    "items": p9.get("items") or [],
                    "reactions": p9.get("reactions") or [],
                },
                "state": p9.get("state") or "off",
                "evidence": [],
                "counter": [],
            }
        )
        if html_off:
            findings.append(
                {
                    "corpus_id": scan.corpus_id,
                    "run_id": run_id,
                    "snapshot_id": scan.snapshot_id,
                    "participant_id": person,
                    "about_participant_id": None,
                    "kind": KIND_OWN_WORD,
                    "subject_key": "p8_html_off",
                    "payload": {"reason": "html_without_spans"},
                    "state": "off",
                    "evidence": [],
                    "counter": [],
                }
            )
            continue

        days = sorted(people_days[person])
        if len(days) < P8_MIN_DAYS:
            findings.append(
                {
                    "corpus_id": scan.corpus_id,
                    "run_id": run_id,
                    "snapshot_id": scan.snapshot_id,
                    "participant_id": person,
                    "about_participant_id": None,
                    "kind": KIND_OWN_WORD,
                    "subject_key": "p8_little_data",
                    "payload": {"days": len(days)},
                    "state": "little_data",
                    "evidence": [],
                    "counter": [],
                }
            )
            continue

        first_half, second_half = _half_days(days)
        token_days: dict[str, set[int]] = defaultdict(set)
        for day, tokens in day_tokens[person].items():
            for token in tokens:
                token_days[token].add(day)

        others = [item for item in visible if item != person]
        n_j = float(sum(day_total[other] for other in others))
        scored: list[tuple[float, str, dict[str, Any]]] = []
        for token, used_days in token_days.items():
            if len(used_days) < P8_MIN_DAYS:
                continue
            if _nouns(token):
                continue
            owner_ok = owner_participant_id is not None and person == owner_participant_id
            if not owner_ok and not is_harmless(token):
                continue
            y_i = float(len(used_days))
            n_i = float(len(days))
            y_j = float(
                sum(len(token_person_days[token].get(other, ())) for other in others)
            )
            y_all = float(chat_day_uses.get(token, 0))
            n_all = float(max(chat_days, 1))
            z_all = _log_odds_z(y_i, n_i, y_j, n_j, y_all, n_all)
            y_i_a = float(len(used_days & first_half))
            n_i_a = float(len(first_half))
            y_i_b = float(len(used_days & second_half))
            n_i_b = float(len(second_half))
            z_a = _log_odds_z(y_i_a, n_i_a, y_j, n_j, y_all, n_all)
            z_b = _log_odds_z(y_i_b, n_i_b, y_j, n_j, y_all, n_all)
            if z_all < P8_Z or z_a < P8_Z or z_b < P8_Z:
                continue
            series = [(1.0 if day in used_days else 0.0, 1.0) for day in days]
            gate = evaluate_day_series(
                series,
                run_id=run_id,
                person_id=person,
                measure=f"p8:{token}",
                share=y_i / max(n_i, 1.0),
                extra_floor=P8_MIN_DAYS,
                rho1=_icc(token),
            )
            target = activity_by_id[person]
            members, band = comparison_group(
                target, [item for item in activities if item.participant_id != person]
            )
            group_values = []
            for member in members:
                member_days = people_days.get(member) or set()
                if not member_days:
                    continue
                hits = len(token_person_days[token].get(member, set()) & member_days)
                group_values.append(hits / len(member_days))
            summary = quartile_summary(group_values)
            differs = False
            if summary is not None and band != "no_group":
                median, q1, q3 = summary
                differs = differs_from_group(
                    gate2=gate.gate2,
                    low_99=gate.low_99,
                    high_99=gate.high_99,
                    value=gate.value,
                    group_median=median,
                    group_q1=q1,
                    group_q3=q3,
                )
            evidence, counter = select_counterexamples(refs[(person, token)])
            miss_refs = []
            for day in days:
                if day in used_days:
                    continue
                for fact, row in joined_by_person_day.get((person, day), ()):
                    miss_refs.append(
                        EvidenceRef(
                            message_id=row.message_id,
                            revision_id=row.revision_id,
                            day=fact.day,
                            sent_at=as_utc(row.sent_at),
                            fits=False,
                            length=len(own_words_of(row)),
                            situation="own",
                        )
                    )
                    break
            if miss_refs:
                _, counter = select_counterexamples(refs[(person, token)] + miss_refs)
            scored.append(
                (
                    z_all,
                    token,
                    {
                        "token": token,
                        "days": len(used_days),
                        "z": z_all,
                        "z_first": z_a,
                        "z_second": z_b,
                        "value": gate.value,
                        "low": gate.low,
                        "high": gate.high,
                        "state": gate.state,
                        "differs": bool(differs and gate.state == "shown"),
                        "group_people": len(group_values),
                        "evidence": evidence,
                        "counter": counter,
                    },
                )
            )
        scored.sort(key=lambda item: (-item[0], item[1]))
        kept = scored[:P8_MAX_ITEMS]
        if not kept:
            findings.append(
                {
                    "corpus_id": scan.corpus_id,
                    "run_id": run_id,
                    "snapshot_id": scan.snapshot_id,
                    "participant_id": person,
                    "about_participant_id": None,
                    "kind": KIND_OWN_WORD,
                    "subject_key": "p8_none",
                    "payload": {"reason": "no_difference_visible"},
                    "state": "off",
                    "evidence": [],
                    "counter": [],
                }
            )
            continue
        for _z, token, payload in kept:
            findings.append(
                {
                    "corpus_id": scan.corpus_id,
                    "run_id": run_id,
                    "snapshot_id": scan.snapshot_id,
                    "participant_id": person,
                    "about_participant_id": None,
                    "kind": KIND_OWN_WORD,
                    "subject_key": token[:120],
                    "payload": payload,
                    "state": payload["state"],
                    "evidence": payload["evidence"],
                    "counter": payload["counter"],
                }
            )

    findings.sort(key=lambda item: (item["participant_id"], item["kind"], item["subject_key"]))
    return findings


def persist_findings(session: Session, findings: list[dict[str, Any]]) -> int:
    written = 0
    for row in findings:
        session.add(
            PersonFinding(
                id=new_id(),
                corpus_id=row["corpus_id"],
                run_id=row["run_id"],
                snapshot_id=row["snapshot_id"],
                participant_id=row["participant_id"],
                about_participant_id=row.get("about_participant_id"),
                kind=row["kind"],
                subject_key=row["subject_key"],
                payload=row.get("payload"),
                state=row["state"],
                evidence=row.get("evidence"),
                counter=row.get("counter"),
            )
        )
        written += 1
    session.flush()
    return written
