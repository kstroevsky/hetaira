"""Day-level observable acts for BFI-2 families and HEXACO Honesty–Humility acts."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import pymorphy3
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from chat_rules.questions import HELP, URL, is_question

from ...models import PersonMessageFact, PsychDayObservable, PsychLexiconManifest, new_id, now_utc
from ...shared_rules.own_words import activity_day, own_text, quietest_hour
from ..gate import KIND_STARTED_TALK, KIND_THANKS
from ..message_facts import own_words_of, talk_ids_for
from ..scan import ArchiveScan, ScanRow, scan_snapshot

PSYCH_RULES_VERSION = "psych-w6-v1"
LEXICON_VERSION = "psych-lex-v1"

BFI2_FAMILIES = (
    "soc_starts",
    "soc_newcomer",
    "assert_direct",
    "energy_rate",
    "comp_help",
    "comp_thanks",
    "respect_repair",
    "trust_recip",
    "org_struct",
    "prod_follow",
    "resp_keep",
    "anx_hedge",
    "vol_withdraw",
    "cur_questions",
    "cur_breadth",
)
HH_FAMILIES = ("hh_credit", "hh_fair", "hh_boast", "hh_exploit")
OFF_FAMILIES = ("anx_depress", "open_aesthetic")
DENSITY_FAMILIES = BFI2_FAMILIES + HH_FAMILIES

_MORPH: pymorphy3.MorphAnalyzer | None = None
_WORD = re.compile(r"[A-Za-zА-Яа-яЁё]+", re.UNICODE)
_THANKS = re.compile(r"\b(спасибо|благодар\w*|thanks|thank you)\b", re.IGNORECASE)
_HEDGE = re.compile(
    r"\b(кажется|возможно|наверное|может быть|пожалуй|извини\w*|прости\w*)\b",
    re.IGNORECASE,
)
_CERTAIN = re.compile(r"\b(точно|уверен\w*|безусловно|конечно|несомненно)\b", re.IGNORECASE)
_REPAIR = re.compile(
    r"\b(извини\w*|прости\w*|я был неправ|давай разбер\w*|не хотел обидеть)\b",
    re.IGNORECASE,
)
_WITHDRAW = re.compile(r"\b(ладно|неважно|проехали|не буду спорить|молчу)\b", re.IGNORECASE)
_ESCALATE = re.compile(r"\b(ты всегда|хватит|бред|ерунда|заткнись)\b", re.IGNORECASE)
_DISCLOSE = re.compile(
    r"\b(я чувствую|мне страшно|мне грустно|расскажу|признаюсь|честно говоря)\b",
    re.IGNORECASE,
)
_WARM = re.compile(r"\b(понимаю|согласен|согласна|хорошо что|рад что|рада что)\b", re.IGNORECASE)
_COLD = re.compile(r"\b(не согласен|не согласна|ерунда|нет уж)\b", re.IGNORECASE)
_DIRECT = re.compile(r"\b(сделай|нужно чтобы|прошу|давай|требую)\b", re.IGNORECASE)
_PROMISE = re.compile(r"\b(обещаю|сделаю|пришлю|напишу завтра|к вечеру)\b", re.IGNORECASE)
_CREDIT = re.compile(r"\b(идея|автор|спасибо .+ за|это предложил)\b", re.IGNORECASE)
_FAIR = re.compile(r"\b(справедливо|поровну|по очереди|честно раздел)\b", re.IGNORECASE)
_BOAST = re.compile(r"\b(я лучший|я гений|я всегда прав|мне нет равных)\b", re.IGNORECASE)
_EXPLOIT = re.compile(r"\b(использую|заставлю|выгодно мне|пусть другие)\b", re.IGNORECASE)
_CONFLICT = re.compile(r"\b(не согласен|спор|ошибка|неправ|конфликт)\b", re.IGNORECASE)
_HELP = HELP
_HUMOUR_AFFIL = re.compile(r"\b(хаха|ахах|шучу|смешно)\b", re.IGNORECASE)
_HUMOUR_AGGR = re.compile(r"\b(смешно что ты|ну ты и)\b", re.IGNORECASE)


def _pattern_items(*patterns: re.Pattern[str]) -> tuple[str, ...]:
    items: list[str] = []
    for pattern in patterns:
        items.append(pattern.pattern)
    return tuple(items)


def live_lexicons() -> dict[str, tuple[str, ...]]:
    """Canonical coding dictionaries actually matched at run time. No chat text."""
    from .cognitive import _ANALYTIC, _CONCESSION, _DIFFERENTIATE, _INTEGRATE, _SOURCE
    from .conflict import _AVOID, _COMPROMISE, _DOMINATE, _OBLIGE, _PLEASE
    from .conflict import _INTEGRATE as _CONF_INTEGRATE
    from .discourse import SCHEMES
    from .relational import _REASSURE, FUNCTION_LEMMAS

    schemes: dict[str, tuple[str, ...]] = {
        "bfi2_acts": _pattern_items(
            _THANKS,
            _HEDGE,
            _CERTAIN,
            _REPAIR,
            _WITHDRAW,
            _ESCALATE,
            _DISCLOSE,
            _WARM,
            _COLD,
            _DIRECT,
            _PROMISE,
            _CONFLICT,
            _HELP,
        ),
        "hh_acts": _pattern_items(_CREDIT, _FAIR, _BOAST, _EXPLOIT),
        "cognitive": _pattern_items(_ANALYTIC, _CONCESSION, _SOURCE, _DIFFERENTIATE, _INTEGRATE),
        "humour": _pattern_items(_HUMOUR_AFFIL, _HUMOUR_AGGR),
        "conflict": _pattern_items(
            _PLEASE, _CONF_INTEGRATE, _OBLIGE, _DOMINATE, _AVOID, _COMPROMISE
        ),
        "relational": tuple(sorted(FUNCTION_LEMMAS)) + (_REASSURE.pattern,),
    }
    for scheme, labels in SCHEMES.items():
        stems: list[str] = []
        for label in sorted(labels):
            stems.extend(nfc(stem) for stem in labels[label])
        schemes[scheme] = tuple(stems)
    return schemes


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def morph() -> pymorphy3.MorphAnalyzer:
    global _MORPH
    if _MORPH is None:
        _MORPH = pymorphy3.MorphAnalyzer()
    return _MORPH


def lemmas_of(text: str) -> tuple[str, ...]:
    analyzer = morph()
    found: list[str] = []
    for match in _WORD.finditer(nfc(text)):
        token = match.group(0)
        parsed = analyzer.parse(token)
        lemma = parsed[0].normal_form if parsed else token.lower()
        found.append(lemma)
    return tuple(found)


def yo_distinct(left: str, right: str) -> bool:
    """NFC keeps Russian е and ё distinct."""
    return nfc(left) != nfc(right) or ("ё" in nfc(left)) == ("ё" in nfc(right))


def lexicon_digest(scheme: str) -> tuple[str, int]:
    items = live_lexicons()[scheme]
    payload = json.dumps(list(items), ensure_ascii=False, separators=(",", ":"))
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return digest, len(items)


def write_lexicon_manifests(session: Session, corpus_id: str) -> int:
    session.execute(
        delete(PsychLexiconManifest).where(
            PsychLexiconManifest.corpus_id == corpus_id,
            PsychLexiconManifest.lexicon_version == LEXICON_VERSION,
        )
    )
    written = 0
    stamp = now_utc()
    catalog = live_lexicons()
    for scheme in sorted(catalog):
        digest, count = lexicon_digest(scheme)
        session.add(
            PsychLexiconManifest(
                id=new_id(),
                corpus_id=corpus_id,
                created_at=stamp,
                lexicon_version=LEXICON_VERSION,
                scheme=scheme[:24],
                sha256=digest,
                item_count=count,
            )
        )
        written += 1
    session.flush()
    return written


@dataclass
class CodedTurn:
    message_id: str
    revision_id: str
    participant_id: str
    conversation_id: str
    external_id: str
    reply_to_external_id: str | None
    sent_at: datetime
    day: int
    text: str
    own: str
    talk_id: str
    kinds: int
    acts: frozenset[str]
    nouns: tuple[str, ...]
    word_count: int
    is_question: bool
    unresolved_nearby: int = 0


@dataclass
class SnapshotCoding:
    corpus_id: str
    snapshot_id: str
    h0: int
    turns: tuple[CodedTurn, ...]
    unresolved: tuple[ScanRow, ...]
    by_person: dict[str, list[CodedTurn]] = field(default_factory=dict)
    first_day: dict[str, int] = field(default_factory=dict)


def _own_of(row: ScanRow) -> str:
    return nfc(own_words_of(row) if row.spans else own_text(row.text, forwarded=row.is_forwarded))


def _acts_for(own: str) -> frozenset[str]:
    text = nfc(own)
    found: set[str] = set()
    if _THANKS.search(text):
        found.add("thanks")
    if is_question(text) or "?" in URL.sub(" ", text):
        found.add("question")
    if _HELP.search(text):
        found.add("help_question")
    if _HEDGE.search(text):
        found.add("hedge")
    if _CERTAIN.search(text):
        found.add("certain")
    if _REPAIR.search(text):
        found.add("repair")
    if _WITHDRAW.search(text):
        found.add("withdraw")
    if _ESCALATE.search(text):
        found.add("escalate")
    if _DISCLOSE.search(text):
        found.add("disclose")
    if _WARM.search(text):
        found.add("warm_reply")
    if _COLD.search(text):
        found.add("cold_reply")
    if _DIRECT.search(text):
        found.add("direct")
    if _PROMISE.search(text):
        found.add("promise")
    if _CREDIT.search(text):
        found.add("hh_credit")
    if _FAIR.search(text):
        found.add("hh_fair")
    if _BOAST.search(text):
        found.add("hh_boast")
    if _EXPLOIT.search(text):
        found.add("hh_exploit")
    if _CONFLICT.search(text) or "escalate" in found:
        found.add("conflict")
    if _HUMOUR_AFFIL.search(text):
        found.add("humour_affiliative")
    if _HUMOUR_AGGR.search(text):
        found.add("humour_aggressive")
    return frozenset(found)


def _nouns(own: str) -> tuple[str, ...]:
    analyzer = morph()
    nouns: list[str] = []
    seen: set[str] = set()
    for match in _WORD.finditer(nfc(own)):
        token = match.group(0)
        parsed = analyzer.parse(token)
        if not parsed:
            continue
        tag = parsed[0].tag
        if "NOUN" not in tag:
            continue
        lemma = parsed[0].normal_form
        if lemma not in seen:
            seen.add(lemma)
            nouns.append(lemma)
    return tuple(nouns)


def _word_count(own: str) -> int:
    return len(_WORD.findall(own))


def code_snapshot(session: Session, corpus_id: str, snapshot_id: str) -> SnapshotCoding:
    scan = scan_snapshot(session, corpus_id, snapshot_id)
    return code_scan(session, scan)


def code_scan(session: Session, scan: ArchiveScan) -> SnapshotCoding:
    hour_counts = [0] * 24
    for row in scan.rows:
        if row.sender_id is None:
            continue
        hour_counts[row.sent_at.hour] += 1
    h0 = quietest_hour(hour_counts)
    facts = {
        (row.message_id): row
        for row in session.execute(
            select(PersonMessageFact).where(
                PersonMessageFact.corpus_id == scan.corpus_id,
                PersonMessageFact.snapshot_id == scan.snapshot_id,
            )
        ).scalars()
    }
    talk_ids = talk_ids_for(scan.rows)
    turns: list[CodedTurn] = []
    unresolved: list[ScanRow] = []
    first_day: dict[str, int] = {}
    by_person: dict[str, list[CodedTurn]] = defaultdict(list)
    unresolved_by_day: dict[int, int] = defaultdict(int)
    for row in scan.rows:
        day = activity_day(row.sent_at, h0)
        if row.sender_id is None:
            unresolved.append(row)
            unresolved_by_day[day] += 1
            continue
        own = _own_of(row)
        fact = facts.get(row.message_id)
        talk_id = fact.talk_id if fact is not None else talk_ids.get(row.message_id, row.message_id)
        kinds = int(fact.kinds) if fact is not None else 0
        turn = CodedTurn(
            message_id=row.message_id,
            revision_id=row.revision_id,
            participant_id=row.sender_id,
            conversation_id=row.conversation_id,
            external_id=row.external_id,
            reply_to_external_id=row.reply_to_external_id,
            sent_at=row.sent_at,
            day=day,
            text=nfc(row.text),
            own=own,
            talk_id=talk_id,
            kinds=kinds,
            acts=_acts_for(own),
            nouns=_nouns(own),
            word_count=_word_count(own),
            is_question=bool(row.is_question or "question" in _acts_for(own)),
        )
        turns.append(turn)
        by_person[row.sender_id].append(turn)
        if row.sender_id not in first_day:
            first_day[row.sender_id] = day
    for turn in turns:
        turn.unresolved_nearby = unresolved_by_day.get(turn.day, 0)
    return SnapshotCoding(
        corpus_id=scan.corpus_id,
        snapshot_id=scan.snapshot_id,
        h0=h0,
        turns=tuple(turns),
        unresolved=tuple(unresolved),
        by_person=dict(by_person),
        first_day=first_day,
    )


def extract_day_observables(coding: SnapshotCoding) -> list[dict[str, Any]]:
    """Return Ψ-D2 rows. Unresolved senders never enter k or n."""
    people = sorted(coding.by_person)
    newcomers_by_day: dict[int, list[str]] = defaultdict(list)
    for person_id, day in coding.first_day.items():
        newcomers_by_day[day].append(person_id)
    replies_to: dict[str, CodedTurn] = {}
    by_external = {(turn.conversation_id, turn.external_id): turn for turn in coding.turns}
    for turn in coding.turns:
        if turn.reply_to_external_id:
            parent = by_external.get((turn.conversation_id, turn.reply_to_external_id))
            if parent is not None:
                replies_to[parent.message_id] = turn

    rows: list[dict[str, Any]] = []
    for person_id in people:
        person_turns = coding.by_person[person_id]
        days = sorted({turn.day for turn in person_turns})
        by_day: dict[int, list[CodedTurn]] = defaultdict(list)
        for turn in person_turns:
            by_day[turn.day].append(turn)
        talks_started: dict[int, set[str]] = defaultdict(set)
        talks_all: dict[int, set[str]] = defaultdict(set)
        for turn in person_turns:
            talks_all[turn.day].add(turn.talk_id)
            started = bool(turn.kinds & KIND_STARTED_TALK) or turn.reply_to_external_id is None
            if started:
                talks_started[turn.day].add(turn.talk_id)

        help_addressed: dict[int, list[CodedTurn]] = defaultdict(list)
        requests_open: dict[int, list[CodedTurn]] = defaultdict(list)
        partner_disclose: dict[int, list[CodedTurn]] = defaultdict(list)
        conflict_turns: dict[int, list[CodedTurn]] = defaultdict(list)
        promises: list[CodedTurn] = [turn for turn in person_turns if "promise" in turn.acts]
        for turn in coding.turns:
            parent = None
            if turn.reply_to_external_id:
                parent = by_external.get((turn.conversation_id, turn.reply_to_external_id))
            addressed = parent is not None and parent.participant_id == person_id
            if (
                addressed
                and turn.participant_id != person_id
                and "help_question" in turn.acts
            ):
                help_addressed[turn.day].append(turn)
            if addressed and "direct" in turn.acts:
                requests_open[turn.day].append(turn)
            if addressed and "disclose" in turn.acts:
                partner_disclose[turn.day].append(turn)
            if "conflict" in turn.acts and (
                turn.participant_id == person_id or addressed
            ):
                conflict_turns[turn.day].append(turn)

        for day in days:
            day_turns = by_day[day]
            n_unresolved = day_turns[0].unresolved_nearby if day_turns else 0
            messages = len(day_turns)
            questions = sum(1 for turn in day_turns if turn.is_question or "question" in turn.acts)
            thanks = sum(
                1
                for turn in day_turns
                if "thanks" in turn.acts or (turn.kinds & KIND_THANKS)
            )
            hedges = sum(1 for turn in day_turns if "hedge" in turn.acts)
            directs = sum(1 for turn in day_turns if "direct" in turn.acts)
            explains = sum(
                1
                for turn in day_turns
                if turn.word_count >= 30 and turn.reply_to_external_id is not None
            )
            question_replies = sum(
                1 for turn in day_turns if turn.reply_to_external_id is not None
            )
            repairs = sum(1 for turn in day_turns if "repair" in turn.acts)
            withdraws = sum(1 for turn in day_turns if "withdraw" in turn.acts)
            follow = 0
            for request in requests_open.get(day, []):
                reply = replies_to.get(request.message_id)
                if reply is not None and reply.participant_id == person_id:
                    follow += 1
            help_answers = 0
            for help_turn in help_addressed.get(day, []):
                reply = replies_to.get(help_turn.message_id)
                if reply is not None and reply.participant_id == person_id:
                    help_answers += 1
            recip = 0
            for other in partner_disclose.get(day, []):
                reply = replies_to.get(other.message_id)
                if (
                    reply is not None
                    and reply.participant_id == person_id
                    and "disclose" in reply.acts
                ):
                    recip += 1
            kept = 0
            due = 0
            for promise in promises:
                if promise.day <= day <= promise.day + 2:
                    due += 1
                    later = [
                        turn
                        for turn in person_turns
                        if promise.day < turn.day <= promise.day + 2
                    ]
                    if later:
                        kept += 1
            newcomer_ids = [
                other for other in newcomers_by_day.get(day, []) if other != person_id
            ]
            newcomer_hits = 0
            for other in newcomer_ids:
                first_turns = [
                    turn
                    for turn in coding.by_person.get(other, [])
                    if turn.day == day
                ]
                if not first_turns:
                    continue
                first = first_turns[0]
                reply = replies_to.get(first.message_id)
                if reply is not None and reply.participant_id == person_id:
                    newcomer_hits += 1
            nouns = {noun for turn in day_turns for noun in turn.nouns}
            families = {
                "soc_starts": (len(talks_started[day]), max(len(talks_all[day]), 1)),
                "soc_newcomer": (newcomer_hits, len(newcomer_ids)),
                "assert_direct": (directs, messages),
                "energy_rate": (messages, 1),
                "comp_help": (help_answers, len(help_addressed.get(day, []))),
                "comp_thanks": (thanks, messages),
                "respect_repair": (repairs, len(conflict_turns.get(day, []))),
                "trust_recip": (recip, len(partner_disclose.get(day, []))),
                "org_struct": (explains, question_replies),
                "prod_follow": (follow, len(requests_open.get(day, []))),
                "resp_keep": (kept, due),
                "anx_hedge": (hedges, messages),
                "vol_withdraw": (withdraws, len(conflict_turns.get(day, []))),
                "cur_questions": (questions, messages),
                "cur_breadth": (len(nouns), messages),
                "hh_credit": (sum(1 for turn in day_turns if "hh_credit" in turn.acts), messages),
                "hh_fair": (sum(1 for turn in day_turns if "hh_fair" in turn.acts), messages),
                "hh_boast": (sum(1 for turn in day_turns if "hh_boast" in turn.acts), messages),
                "hh_exploit": (sum(1 for turn in day_turns if "hh_exploit" in turn.acts), messages),
            }
            for family_id, (k, n) in families.items():
                value = (k / n) if n else None
                rows.append(
                    {
                        "participant_id": person_id,
                        "family_id": family_id,
                        "day": day,
                        "k": int(k),
                        "n": int(n),
                        "n_unresolved": int(n_unresolved),
                        "value": value,
                    }
                )
    rows.sort(key=lambda item: (item["participant_id"], item["family_id"], item["day"]))
    return rows


def replace_day_observables(
    session: Session,
    *,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    rows: list[dict[str, Any]],
) -> int:
    session.execute(
        delete(PsychDayObservable).where(
            PsychDayObservable.corpus_id == corpus_id,
            PsychDayObservable.run_id == run_id,
        )
    )
    stamp = now_utc()
    for row in rows:
        session.add(
            PsychDayObservable(
                id=new_id(),
                corpus_id=corpus_id,
                created_at=stamp,
                run_id=run_id,
                snapshot_id=snapshot_id,
                participant_id=row["participant_id"],
                family_id=row["family_id"],
                day=row["day"],
                k=row["k"],
                n=row["n"],
                n_unresolved=row["n_unresolved"],
                value=row["value"],
            )
        )
    session.flush()
    return len(rows)
