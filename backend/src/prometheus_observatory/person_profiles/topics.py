"""P-11 snapshot-scoped topic engagement and topical shift."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import defaultdict
from collections.abc import Collection
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..excluded_people import excluded_participants
from ..identity import CONFIRMED_LINKS, active_linked_clusters
from ..models import (
    AnalysisRun,
    ConceptCluster,
    ConceptClusterMembership,
    ConceptMention,
    Conversation,
    Message,
    Participant,
    ParticipantIdentity,
    PersonFinding,
    PersonMessageFact,
    PersonProfileSettings,
    new_id,
)
from ..person_rules.harmless import is_harmless
from ..shared_rules.morphology import get_morph_analyzer
from .gate import PersonActivity, comparison_group
from .message_facts import own_words_of
from .scan import ArchiveScan, ScanRow, as_utc

KIND_TOPIC = "topic"
P11_MIN_TALKS = 20
P11_MIN_HALF_TALKS = 2
P11_MAX_TOPICS = 5
P11_FADE_DAYS = 180
_TOKEN = re.compile(r"[0-9A-Za-zА-Яа-яЁё]+", re.UNICODE)


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text or "")


def _canonical_map(session: Session, corpus_id: str) -> dict[str, str]:
    clusters = active_linked_clusters(session, corpus_id, kinds=CONFIRMED_LINKS)
    mapping: dict[str, str] = {}
    for participant_id, accounts in clusters.items():
        mapping[participant_id] = min(accounts)
    return mapping


def _profile_off_ids(session: Session, corpus_id: str) -> set[str]:
    rows = session.execute(
        select(PersonProfileSettings.participant_id).where(
            PersonProfileSettings.corpus_id == corpus_id,
            PersonProfileSettings.profile_off.is_(True),
        )
    ).all()
    return {row[0] for row in rows}


_NAME_TAGS = ("Name", "Surn", "Patr")


def corpus_name_tokens(session: Session, corpus_id: str) -> set[str]:
    """Display names, handles, and identity labels for one corpus."""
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
    for display, external in session.execute(
        select(ParticipantIdentity.display_name, ParticipantIdentity.external_id).where(
            ParticipantIdentity.corpus_id == corpus_id
        )
    ).all():
        for raw in (display, external):
            for token in _TOKEN.findall(_nfc(raw or "").casefold()):
                if len(token) >= 2:
                    names.add(token)
    return names


def _morph():
    return get_morph_analyzer()


def _has_name_tag(token: str) -> bool:
    for parsed in _morph().parse(token):
        tag = str(parsed.tag)
        if any(marker in tag for marker in _NAME_TAGS):
            return True
    return False


def _is_proper_name(token: str, skip: Collection[str]) -> bool:
    folded = token.casefold()
    skip_folded = {item.casefold() for item in skip}
    if folded in skip_folded:
        return True
    capitalized = bool(token) and token[0].isupper()
    return capitalized and (_has_name_tag(token) or _has_name_tag(folded))


def noun_tokens(text: str, *, skip: Collection[str] = frozenset()) -> set[str]:
    """Noun lemmas and matching surface forms. Names and non-nouns are dropped."""
    found: set[str] = set()
    for token in _TOKEN.findall(_nfc(text)):
        lemma = _lemma(token, skip=skip)
        if lemma is None:
            continue
        found.add(token.casefold())
        found.add(lemma)
    return found


def _lemma(token: str, *, skip: Collection[str] = frozenset()) -> str | None:
    if _is_proper_name(token, skip):
        return None
    folded = token.casefold()
    if len(folded) < 3:
        return None
    if folded in {item.casefold() for item in skip}:
        return None
    from ..mcp_observatory.topics import topic_words

    words = topic_words(folded)
    if not words:
        return None
    lemma = sorted(words)[0]
    if lemma in {item.casefold() for item in skip}:
        return None
    return lemma


def _tokens(text: str, *, skip: Collection[str] = frozenset()) -> list[str]:
    lemmas: list[str] = []
    for token in _TOKEN.findall(_nfc(text)):
        lemma = _lemma(token, skip=skip)
        if lemma is None:
            continue
        lemmas.append(lemma)
    return lemmas


def _join_facts(
    session: Session, scan: ArchiveScan
) -> list[tuple[PersonMessageFact, ScanRow]]:
    facts = {
        fact.message_id: fact
        for fact in session.execute(
            select(PersonMessageFact).where(
                PersonMessageFact.corpus_id == scan.corpus_id,
                PersonMessageFact.snapshot_id == scan.snapshot_id,
            )
        ).scalars()
    }
    joined: list[tuple[PersonMessageFact, ScanRow]] = []
    for row in scan.rows:
        fact = facts.get(row.message_id)
        if fact is None:
            continue
        joined.append((fact, row))
    joined.sort(key=lambda item: (as_utc(item[1].sent_at), item[1].message_id))
    return joined


def _cluster_topics(session: Session, corpus_id: str, snapshot_id: str) -> dict[str, str]:
    """Snapshot-scoped cluster keys joined through mentions to message_id."""
    rows = session.execute(
        select(ConceptCluster.cluster_key, ConceptMention.message_id)
        .select_from(ConceptCluster)
        .join(AnalysisRun, AnalysisRun.id == ConceptCluster.run_id)
        .join(
            ConceptClusterMembership,
            ConceptClusterMembership.cluster_id == ConceptCluster.id,
        )
        .join(ConceptMention, ConceptMention.id == ConceptClusterMembership.mention_id)
        .join(Message, Message.id == ConceptMention.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            AnalysisRun.snapshot_id == snapshot_id,
            ConceptMention.snapshot_id == snapshot_id,
            Conversation.corpus_id == corpus_id,
        )
    ).all()
    mapping: dict[str, str] = {}
    for cluster_key, message_id in rows:
        if cluster_key and message_id:
            mapping[str(message_id)] = str(cluster_key)
    return mapping


def _tfidf_profile(
    person_talks: set[str],
    talk_tokens: dict[str, set[str]],
    corpus_df: dict[str, int],
    talk_count: int,
) -> list[tuple[float, str]]:
    tf: dict[str, int] = defaultdict(int)
    for talk_id in person_talks:
        for token in talk_tokens.get(talk_id, set()):
            tf[token] += 1
    scored: list[tuple[float, str]] = []
    n_talks = max(len(person_talks), 1)
    for token, count in tf.items():
        df = max(corpus_df.get(token, 1), 1)
        idf = math.log((talk_count + 1.0) / df)
        scored.append(((count / n_talks) * idf, token))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return scored


def compute_topic_findings(
    session: Session,
    scan: ArchiveScan,
    *,
    run_id: str,
) -> list[dict[str, Any]]:
    canonical = _canonical_map(session, scan.corpus_id)
    off_ids = _profile_off_ids(session, scan.corpus_id)
    excluded = excluded_participants(session, scan.corpus_id)
    joined = _join_facts(session, scan)
    cluster_map = _cluster_topics(session, scan.corpus_id, scan.snapshot_id)
    skip_names = corpus_name_tokens(session, scan.corpus_id)

    talk_tokens: dict[str, set[str]] = defaultdict(set)
    person_talks: dict[str, set[str]] = defaultdict(set)
    person_days: dict[str, set[int]] = defaultdict(set)
    person_months: dict[str, set[str]] = defaultdict(set)
    person_messages: dict[str, int] = defaultdict(int)
    talk_day: dict[str, int] = {}
    person_topic_talks: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    person_topic_days: dict[str, dict[str, set[int]]] = defaultdict(lambda: defaultdict(set))
    person_topic_months: dict[str, dict[str, dict[str, int]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(int))
    )
    evidence_rows: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    last_day = 0

    for fact, row in joined:
        last_day = max(last_day, fact.day)
        if row.sender_id is None:
            continue
        person = canonical.get(row.sender_id, row.sender_id)
        if person in off_ids or person in excluded:
            continue
        own = own_words_of(row)
        tokens = set(_tokens(own, skip=skip_names))
        if cluster_map:
            cluster_key = cluster_map.get(row.message_id)
            if cluster_key:
                tokens.add(cluster_key)
        talk_tokens[fact.talk_id].update(tokens)
        person_talks[person].add(fact.talk_id)
        person_days[person].add(fact.day)
        utc = as_utc(row.sent_at)
        month = f"{utc.year:04d}-{utc.month:02d}"
        person_months[person].add(month)
        person_messages[person] += 1
        talk_day[fact.talk_id] = fact.day
        for token in tokens:
            if not is_harmless(token):
                continue
            person_topic_talks[person][token].add(fact.talk_id)
            person_topic_days[person][token].add(fact.day)
            person_topic_months[person][token][month] += 1
            if len(evidence_rows[(person, token)]) < 6:
                evidence_rows[(person, token)].append(
                    {"message_id": row.message_id, "revision_id": row.revision_id}
                )

    corpus_df: dict[str, int] = defaultdict(int)
    for tokens in talk_tokens.values():
        for token in tokens:
            corpus_df[token] += 1
    talk_count = max(len(talk_tokens), 1)

    visible = sorted(person_talks)
    activities = [
        PersonActivity(
            participant_id=person,
            messages=person_messages[person],
            months=frozenset(person_months[person]),
        )
        for person in visible
    ]
    findings: list[dict[str, Any]] = []
    source = "clusters" if cluster_map else "tfidf"

    for person in visible:
        talks = person_talks[person]
        days = sorted(person_days[person])
        if len(talks) < P11_MIN_TALKS or len(days) < 20:
            findings.append(
                {
                    "corpus_id": scan.corpus_id,
                    "run_id": run_id,
                    "snapshot_id": scan.snapshot_id,
                    "participant_id": person,
                    "about_participant_id": None,
                    "kind": KIND_TOPIC,
                    "subject_key": "p11_little_data",
                    "payload": {"talks": len(talks), "days": len(days), "source": source},
                    "state": "little_data",
                    "evidence": [],
                    "counter": [],
                }
            )
            continue
        cut = max(1, len(days) // 2)
        first_days = set(days[:cut])
        second_days = set(days[cut:] or days[:cut])
        tfidf = {
            token: score
            for score, token in _tfidf_profile(
                talks, talk_tokens, corpus_df, talk_count
            )
        }
        by_talks = sorted(
            person_topic_talks[person].items(),
            key=lambda item: (-len(item[1]), -tfidf.get(item[0], 0.0), item[0]),
        )
        chosen: list[str] = []
        seen: set[str] = set()
        for token, talk_ids in by_talks:
            if token in seen or not is_harmless(token):
                continue
            first_talks = {talk_id for talk_id in talk_ids if talk_day.get(talk_id) in first_days}
            second_talks = {talk_id for talk_id in talk_ids if talk_day.get(talk_id) in second_days}
            if len(first_talks) < P11_MIN_HALF_TALKS or len(second_talks) < P11_MIN_HALF_TALKS:
                continue
            chosen.append(token)
            seen.add(token)
            if len(chosen) == P11_MAX_TOPICS:
                break
        target = next(item for item in activities if item.participant_id == person)
        members, band = comparison_group(
            target, [item for item in activities if item.participant_id != person]
        )
        if not chosen:
            findings.append(
                {
                    "corpus_id": scan.corpus_id,
                    "run_id": run_id,
                    "snapshot_id": scan.snapshot_id,
                    "participant_id": person,
                    "about_participant_id": None,
                    "kind": KIND_TOPIC,
                    "subject_key": "p11_none",
                    "payload": {"source": source, "group_people": len(members), "band": band},
                    "state": "no_group" if band == "no_group" else "off",
                    "evidence": [],
                    "counter": [],
                }
            )
            continue
        for token in chosen:
            topic_days = person_topic_days[person][token]
            faded = bool(topic_days) and (last_day - max(topic_days) >= P11_FADE_DAYS)
            months = dict(sorted(person_topic_months[person][token].items()))
            first_count = sum(
                1
                for talk_id in person_topic_talks[person][token]
                if talk_day.get(talk_id) in first_days
            )
            second_count = sum(
                1
                for talk_id in person_topic_talks[person][token]
                if talk_day.get(talk_id) in second_days
            )
            shift = "stable"
            if second_count > first_count:
                shift = "rising"
            elif second_count < first_count:
                shift = "fading"
            findings.append(
                {
                    "corpus_id": scan.corpus_id,
                    "run_id": run_id,
                    "snapshot_id": scan.snapshot_id,
                    "participant_id": person,
                    "about_participant_id": None,
                    "kind": KIND_TOPIC,
                    "subject_key": token[:120],
                    "payload": {
                        "topic": token,
                        "talks": len(person_topic_talks[person][token]),
                        "days": len(topic_days),
                        "months": months,
                        "shift": shift,
                        "earlier": faded,
                        "source": source,
                        "group_people": len(members),
                        "band": band,
                    },
                    "state": "shown",
                    "evidence": evidence_rows[(person, token)][:3],
                    "counter": [],
                }
            )

    findings.sort(key=lambda item: (item["participant_id"], item["kind"], item["subject_key"]))
    return findings


def persist_topic_findings(session: Session, findings: list[dict[str, Any]]) -> int:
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
