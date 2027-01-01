"""FORM-19 four-level reaction semantics, grounding bits, and glosses."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from prometheus_observatory.models import (
    AnalysisRun,
    Annotation,
    Conversation,
    Corpus,
    CorpusSnapshot,
    ExcludedPerson,
    Message,
    MessageRevision,
    Participant,
    ParticipantIdentity,
    SnapshotMessageObservation,
    SnapshotMessageReactor,
    SnapshotMessageRevision,
    new_id,
)
from prometheus_observatory.models_profiles import PersonProfileSettings
from prometheus_observatory.models_tone import (
    ReactionGlossEntry,
    SnapshotReactionEvent,
    SnapshotToneFact,
)
from prometheus_observatory.reactions import reactions_hash
from prometheus_observatory.text import text_hash
from prometheus_observatory.tone.reactions import (
    ALPHA_0,
    ALPHA_SUM,
    BIT_CENSUS_KEY,
    BIT_CENSUS_STANCE,
    BIT_NEXT_AGREE,
    BIT_NEXT_ECHO,
    BIT_NEXT_LAUGH,
    BIT_REPLY_TO_STICKER,
    CUE_BITS,
    MOVES,
    assign_reaction_move,
    build_reaction_pair_context,
    community_reaction_cards,
    create_reaction_gloss,
    pair_semantics,
    pair_semantics_batch,
    person_reactions,
    populate_reaction_grounding_bits,
    supersede_reaction_gloss,
)

START = datetime(2026, 1, 5, 12, 0, tzinfo=UTC)


def _corpus(session: Session, name: str = "Чат") -> Corpus:
    corpus = Corpus(name=name, language="ru")
    session.add(corpus)
    session.flush()
    return corpus


def _person(session: Session, corpus: Corpus, name: str) -> Participant:
    person = Participant(corpus_id=corpus.id, display_name=name, pseudonym=name)
    session.add(person)
    session.flush()
    return person


def _snapshot(session: Session, corpus: Corpus) -> tuple[CorpusSnapshot, Conversation]:
    conversation = Conversation(
        corpus_id=corpus.id,
        platform="telegram",
        source_namespace="telegram",
        external_id="1",
        title="Чат",
    )
    session.add(conversation)
    session.flush()
    snapshot = CorpusSnapshot(
        corpus_id=corpus.id,
        source_hash="a" * 64,
        manifest_hash="b" * 64,
        message_count=0,
        label="t",
    )
    session.add(snapshot)
    session.flush()
    return snapshot, conversation


def _message(
    session: Session,
    snapshot: CorpusSnapshot,
    conversation: Conversation,
    *,
    external_id: str,
    sender: Participant | None,
    sent_at: datetime,
    text: str,
    reactions: list[dict[str, Any]] | None = None,
    reply_to: str | None = None,
    meta: dict[str, Any] | None = None,
) -> tuple[Message, MessageRevision]:
    message = Message(
        conversation_id=conversation.id,
        external_id=external_id,
        sender_id=None if sender is None else sender.id,
        sent_at=sent_at,
        source_local_timestamp=sent_at.isoformat(),
        resolved_timestamp=sent_at,
        reply_to_external_id=reply_to,
        raw_metadata=meta or {},
    )
    session.add(message)
    session.flush()
    revision = MessageRevision(
        message_id=message.id,
        text=text,
        text_hash=text_hash(text),
    )
    session.add(revision)
    session.flush()
    session.add(
        SnapshotMessageRevision(
            snapshot_id=snapshot.id, message_id=message.id, revision_id=revision.id
        )
    )
    rx = reactions or []
    session.add(
        SnapshotMessageObservation(
            snapshot_id=snapshot.id,
            message_id=message.id,
            revision_id=revision.id,
            reactions=rx,
            reactions_hash=reactions_hash(rx),
        )
    )
    session.flush()
    return message, revision


def _event(
    session: Session,
    snapshot: CorpusSnapshot,
    message: Message,
    revision: MessageRevision,
    reaction_key: str,
    *,
    names_listed: int,
    names_total: int,
) -> SnapshotReactionEvent:
    row = SnapshotReactionEvent(
        snapshot_id=snapshot.id,
        message_id=message.id,
        reaction_key=reaction_key,
        corpus_id=snapshot.corpus_id,
        revision_id=revision.id,
        names_listed=names_listed,
        names_total=names_total,
        grounding_bits=0,
        time_slice="all",
    )
    session.add(row)
    session.flush()
    return row


def _reactor(
    session: Session,
    snapshot: CorpusSnapshot,
    message: Message,
    revision: MessageRevision,
    *,
    reaction_key: str,
    external_id: str,
    participant: Participant | None,
    names_listed: int,
    names_total: int,
) -> SnapshotMessageReactor:
    row = SnapshotMessageReactor(
        snapshot_id=snapshot.id,
        message_id=message.id,
        reaction_key=reaction_key,
        reactor_external_id=external_id,
        corpus_id=snapshot.corpus_id,
        revision_id=revision.id,
        participant_id=None if participant is None else participant.id,
        source="json_recent",
        names_listed=names_listed,
        names_total=names_total,
        may_be_withdrawn=False,
    )
    session.add(row)
    session.flush()
    return row


def _run(session: Session, snapshot: CorpusSnapshot) -> AnalysisRun:
    run = AnalysisRun(
        snapshot_id=snapshot.id, run_type="tone", status="completed", configuration={}
    )
    session.add(run)
    session.flush()
    return run


def test_frozen_alpha0_parity() -> None:
    assert ALPHA_0 == (4, 2, 2, 2, 2, 1, 2, 5)
    assert sum(ALPHA_0) == ALPHA_SUM == 20
    assert ALPHA_0[0] > ALPHA_0[5]
    assert MOVES[7] == "unclear"
    prior = [alpha / ALPHA_SUM for alpha in ALPHA_0]
    assert prior[7] == 0.25


def test_zero_static_emoji_valence_same_key_differs_by_community(db_session: Session) -> None:
    def community(laugh: bool) -> dict[str, float]:
        corpus = _corpus(db_session, "смех" if laugh else "ирония")
        snapshot, conversation = _snapshot(db_session, corpus)
        author = _person(db_session, corpus, "Автор")
        reactor = _person(db_session, corpus, "Реактор")
        for index in range(40):
            sent = START + timedelta(days=index)
            target, revision = _message(
                db_session,
                snapshot,
                conversation,
                external_id=str(index + 1),
                sender=author,
                sent_at=sent,
                text=f"Реплика {index}",
                reactions=[{"emoji": "👍", "count": 1, "type": "emoji"}],
            )
            follow = "ахах ну да" if laugh else "спасибо"
            _message(
                db_session,
                snapshot,
                conversation,
                external_id=str(1000 + index),
                sender=reactor,
                sent_at=sent + timedelta(minutes=1),
                text=follow,
            )
            _event(
                db_session,
                snapshot,
                target,
                revision,
                "👍",
                names_listed=1,
                names_total=1,
            )
            _reactor(
                db_session,
                snapshot,
                target,
                revision,
                reaction_key="👍",
                external_id="user-r",
                participant=reactor,
                names_listed=1,
                names_total=1,
            )
        db_session.commit()
        populate_reaction_grounding_bits(db_session, corpus.id, snapshot.id)
        db_session.commit()
        cards = community_reaction_cards(db_session, corpus.id, snapshot.id, "👍")
        return cards["cards"][0]["posterior"]

    warm = community(True)
    thanks = community(False)
    assert warm["laugh_along"] > thanks["laugh_along"]
    assert thanks["support"] > warm["support"]


def test_census_bits_never_assign_move(db_session: Session) -> None:
    corpus = _corpus(db_session)
    snapshot, conversation = _snapshot(db_session, corpus)
    author = _person(db_session, corpus, "Автор")
    reactor = _person(db_session, corpus, "Реактор")
    target, revision = _message(
        db_session,
        snapshot,
        conversation,
        external_id="1",
        sender=author,
        sent_at=START,
        text="Обычная реплика",
        reactions=[{"emoji": "👍", "count": 1}],
    )
    _event(db_session, snapshot, target, revision, "👍", names_listed=1, names_total=1)
    _reactor(
        db_session,
        snapshot,
        target,
        revision,
        reaction_key="👍",
        external_id="user-r",
        participant=reactor,
        names_listed=1,
        names_total=1,
    )
    db_session.commit()
    bits = (1 << BIT_CENSUS_KEY) | (1 << BIT_CENSUS_STANCE)
    event = db_session.scalar(select(SnapshotReactionEvent))
    assert event is not None
    event.grounding_bits = bits
    db_session.commit()
    move = assign_reaction_move(
        db_session,
        corpus.id,
        snapshot.id,
        message_id=target.id,
        reaction_key="👍",
        reactor_external_id="user-r",
        participant_id=reactor.id,
        grounding_bits=bits,
    )
    assert move == "unclear"
    laugh_move = assign_reaction_move(
        db_session,
        corpus.id,
        snapshot.id,
        message_id=target.id,
        reaction_key="👍",
        reactor_external_id="user-r",
        participant_id=reactor.id,
        grounding_bits=bits | (1 << BIT_NEXT_LAUGH),
    )
    assert laugh_move == "laugh_along"


def test_owner_reading_and_ironic_gloss_precede_text_bits(db_session: Session) -> None:
    corpus = _corpus(db_session)
    snapshot, conversation = _snapshot(db_session, corpus)
    author = _person(db_session, corpus, "Автор")
    reactor = _person(db_session, corpus, "Реактор")
    target, revision = _message(
        db_session,
        snapshot,
        conversation,
        external_id="1",
        sender=author,
        sent_at=START,
        text="Реплика",
        reactions=[{"emoji": "👍", "count": 1}],
    )
    _event(db_session, snapshot, target, revision, "👍", names_listed=1, names_total=1)
    _reactor(
        db_session,
        snapshot,
        target,
        revision,
        reaction_key="👍",
        external_id="user-r",
        participant=reactor,
        names_listed=1,
        names_total=1,
    )
    create_reaction_gloss(
        db_session,
        corpus.id,
        sign_key="👍",
        gloss="ironize",
        evidence=[
            {
                "message_id": target.id,
                "revision_id": revision.id,
                "start_codepoint": 0,
                "end_codepoint": 3,
            }
        ],
        participant_id=reactor.id,
        ironic_flag=True,
    )
    run = _run(db_session, snapshot)
    db_session.add(
        Annotation(
            snapshot_id=snapshot.id,
            run_id=run.id,
            object_type="message",
            object_id=target.id,
            kind="tone_reaction_move",
            value={
                "move": "support",
                "message_id": target.id,
                "reaction_key": "👍",
                "reactor_external_id": "user-r",
            },
            evidence=[],
            provenance={},
        )
    )
    db_session.commit()
    assert (
        assign_reaction_move(
            db_session,
            corpus.id,
            snapshot.id,
            message_id=target.id,
            reaction_key="👍",
            reactor_external_id="user-r",
            participant_id=reactor.id,
            grounding_bits=1 << BIT_NEXT_LAUGH,
        )
        == "support"
    )


def test_level0_when_community_has_few_named_events(db_session: Session) -> None:
    corpus = _corpus(db_session)
    snapshot, conversation = _snapshot(db_session, corpus)
    author = _person(db_session, corpus, "Автор")
    reactor = _person(db_session, corpus, "Реактор")
    target, revision = _message(
        db_session,
        snapshot,
        conversation,
        external_id="1",
        sender=author,
        sent_at=START,
        text="Реплика",
        reactions=[{"emoji": "👍", "count": 2}],
    )
    _event(db_session, snapshot, target, revision, "👍", names_listed=1, names_total=2)
    _reactor(
        db_session,
        snapshot,
        target,
        revision,
        reaction_key="👍",
        external_id="user-r",
        participant=reactor,
        names_listed=1,
        names_total=2,
    )
    db_session.commit()
    cards = community_reaction_cards(db_session, corpus.id, snapshot.id)
    assert cards["cards"][0]["level"] == 0
    assert cards["cards"][0]["note"] == "мало данных сообщества"
    assert cards["named"] == 1
    assert cards["total"] == 2
    assert "Telegram назвал" in cards["coverage"]
    assert cards["cards"][0]["posterior"]["unclear"] == pytest.approx(5 / 20)


def test_unresolved_reactors_excluded_from_person_layers(db_session: Session) -> None:
    corpus = _corpus(db_session)
    snapshot, conversation = _snapshot(db_session, corpus)
    author = _person(db_session, corpus, "Автор")
    target, revision = _message(
        db_session,
        snapshot,
        conversation,
        external_id="1",
        sender=author,
        sent_at=START,
        text="Реплика",
        reactions=[{"emoji": "👍", "count": 1}],
    )
    _event(db_session, snapshot, target, revision, "👍", names_listed=1, names_total=1)
    _reactor(
        db_session,
        snapshot,
        target,
        revision,
        reaction_key="👍",
        external_id="deleted",
        participant=None,
        names_listed=1,
        names_total=1,
    )
    db_session.commit()
    ghost = _person(db_session, corpus, "Призрак")
    db_session.commit()
    result = person_reactions(db_session, corpus.id, snapshot.id, ghost.id)
    assert result["reason"] == "too_few_uses"


def test_profile_off_and_names_missing(db_session: Session) -> None:
    corpus = _corpus(db_session)
    snapshot, conversation = _snapshot(db_session, corpus)
    author = _person(db_session, corpus, "Автор")
    reactor = _person(db_session, corpus, "Реактор")
    target, revision = _message(
        db_session,
        snapshot,
        conversation,
        external_id="1",
        sender=author,
        sent_at=START,
        text="Реплика",
        reactions=[{"emoji": "👍", "count": 3}],
    )
    _event(db_session, snapshot, target, revision, "👍", names_listed=0, names_total=3)
    db_session.commit()
    missing = person_reactions(db_session, corpus.id, snapshot.id, reactor.id)
    assert missing["reason"] == "names_missing"
    db_session.add(
        PersonProfileSettings(
            corpus_id=corpus.id,
            participant_id=reactor.id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=START,
        )
    )
    db_session.commit()
    off = person_reactions(db_session, corpus.id, snapshot.id, reactor.id)
    assert off["reason"] == "profile_off"


def _seed_person_archive(
    session: Session,
    *,
    personal_laugh: bool,
) -> tuple[Corpus, CorpusSnapshot, Participant, Participant]:
    corpus = _corpus(session)
    snapshot, conversation = _snapshot(session, corpus)
    author = _person(session, corpus, "Автор")
    reactor = _person(session, corpus, "Реактор")
    other = _person(session, corpus, "Другой")
    for index in range(40):
        sent = START + timedelta(days=index, minutes=index)
        speaker = reactor if index < 24 else other
        follow = "ахах точно" if (personal_laugh and speaker is reactor) or (
            not personal_laugh and speaker is other
        ) else "спасибо"
        if not personal_laugh and speaker is reactor:
            follow = "спасибо"
        target, revision = _message(
            session,
            snapshot,
            conversation,
            external_id=str(index + 1),
            sender=author,
            sent_at=sent,
            text=f"Реплика {index}",
            reactions=[{"emoji": "👍", "count": 1}],
        )
        _message(
            session,
            snapshot,
            conversation,
            external_id=str(2000 + index),
            sender=speaker,
            sent_at=sent + timedelta(minutes=1),
            text=follow,
        )
        _event(session, snapshot, target, revision, "👍", names_listed=1, names_total=1)
        _reactor(
            session,
            snapshot,
            target,
            revision,
            reaction_key="👍",
            external_id=f"user-{speaker.pseudonym}",
            participant=speaker,
            names_listed=1,
            names_total=1,
        )
    session.commit()
    populate_reaction_grounding_bits(session, corpus.id, snapshot.id)
    session.commit()
    return corpus, snapshot, reactor, author


def test_level2_minima_and_person_difference(db_session: Session) -> None:
    corpus, snapshot, reactor, author = _seed_person_archive(db_session, personal_laugh=True)
    cards = community_reaction_cards(db_session, corpus.id, snapshot.id, "👍")
    assert cards["cards"][0]["level"] == 1
    run = _run(db_session, snapshot)
    reactors = list(
        db_session.scalars(
            select(SnapshotMessageReactor).where(
                SnapshotMessageReactor.participant_id == reactor.id
            )
        )
    )
    for row in reactors[:8]:
        db_session.add(
            Annotation(
                snapshot_id=snapshot.id,
                run_id=run.id,
                object_type="message",
                object_id=row.message_id,
                kind="tone_reaction_move",
                value={
                    "move": "ironize",
                    "message_id": row.message_id,
                    "reaction_key": "👍",
                    "reactor_external_id": row.reactor_external_id,
                },
                evidence=[],
                provenance={},
            )
        )
    db_session.commit()
    populate_reaction_grounding_bits(db_session, corpus.id, snapshot.id)
    db_session.commit()
    result = person_reactions(db_session, corpus.id, snapshot.id, reactor.id)
    assert result["reason"] is None
    assert result["items"]
    assert result["items"][0]["level"] == 2
    assert "ironize" in result["items"][0]["live_moves"]
    assert set(result["items"][0]["posterior"]) == set(MOVES)
    pair = pair_semantics(db_session, corpus.id, snapshot.id, reactor.id, author.id)
    assert set(pair) >= {"level", "p_warm", "p_iron", "p_adv", "n_named", "state"}
    assert pair["n_named"] >= 20
    assert pair["level"] == 3
    assert pair["state"] == "dyad"


def test_pair_semantics_pools_below_dyad_minima(db_session: Session) -> None:
    corpus = _corpus(db_session)
    snapshot, conversation = _snapshot(db_session, corpus)
    author = _person(db_session, corpus, "Автор")
    reactor = _person(db_session, corpus, "Реактор")
    target, revision = _message(
        db_session,
        snapshot,
        conversation,
        external_id="1",
        sender=author,
        sent_at=START,
        text="Реплика",
        reactions=[{"emoji": "👍", "count": 1}],
    )
    _event(db_session, snapshot, target, revision, "👍", names_listed=1, names_total=1)
    _reactor(
        db_session,
        snapshot,
        target,
        revision,
        reaction_key="👍",
        external_id="user-r",
        participant=reactor,
        names_listed=1,
        names_total=1,
    )
    db_session.commit()
    pair = pair_semantics(db_session, corpus.id, snapshot.id, reactor.id, author.id)
    assert pair["n_named"] == 1
    assert pair["level"] in {0, 1}
    assert pair["state"] in {"prior", "community", "person"}


def test_gloss_supersede_partial_unique_and_sticker_keys(db_session: Session) -> None:
    corpus = _corpus(db_session)
    snapshot, conversation = _snapshot(db_session, corpus)
    author = _person(db_session, corpus, "Автор")
    target, revision = _message(
        db_session,
        snapshot,
        conversation,
        external_id="1",
        sender=author,
        sent_at=START,
        text="Реплика",
    )
    evidence = [
        {
            "message_id": target.id,
            "revision_id": revision.id,
            "start_codepoint": 0,
            "end_codepoint": 2,
        }
    ]
    first = create_reaction_gloss(
        db_session, corpus.id, sign_key="sticker:abc", gloss="support", evidence=evidence
    )
    second = supersede_reaction_gloss(
        db_session, corpus.id, first.id, gloss="agree", evidence=evidence
    )
    custom = create_reaction_gloss(
        db_session, corpus.id, sign_key="custom:xyz", gloss="close", evidence=evidence
    )
    db_session.commit()
    db_session.refresh(first)
    assert first.status == "superseded"
    assert second.supersedes_id == first.id
    assert second.status == "active"
    assert custom.sign_key == "custom:xyz"
    db_session.add(
        ReactionGlossEntry(
            corpus_id=corpus.id,
            sign_key="sticker:abc",
            gloss="duplicate",
            ironic_flag=False,
            evidence=evidence,
            status="active",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()
    with pytest.raises(ValueError):
        create_reaction_gloss(
            db_session,
            corpus.id,
            sign_key="👍",
            gloss="x",
            evidence=evidence * 11,
        )


def test_cross_corpus_isolation(db_session: Session) -> None:
    left = _corpus(db_session, "Левый")
    right = _corpus(db_session, "Правый")
    left_snap, left_conv = _snapshot(db_session, left)
    right_snap, _right_conv = _snapshot(db_session, right)
    author = _person(db_session, left, "Автор")
    foreign = _person(db_session, right, "Чужой")
    _message(
        db_session,
        left_snap,
        left_conv,
        external_id="1",
        sender=author,
        sent_at=START,
        text="Реплика",
    )
    db_session.commit()
    with pytest.raises(ValueError):
        community_reaction_cards(db_session, left.id, right_snap.id)
    with pytest.raises(ValueError):
        person_reactions(db_session, left.id, left_snap.id, foreign.id)
    with pytest.raises(ValueError):
        pair_semantics(db_session, left.id, left_snap.id, author.id, foreign.id)
    with pytest.raises(ValueError):
        populate_reaction_grounding_bits(db_session, right.id, left_snap.id)


def test_grounding_bits_half_year_slice_and_laugh_bit(db_session: Session) -> None:
    corpus = _corpus(db_session)
    snapshot, conversation = _snapshot(db_session, corpus)
    author = _person(db_session, corpus, "Автор")
    other = _person(db_session, corpus, "Другой")
    target, revision = _message(
        db_session,
        snapshot,
        conversation,
        external_id="1",
        sender=author,
        sent_at=datetime(2026, 8, 2, 9, 0, tzinfo=UTC),
        text="Шутка про архив",
        reactions=[{"emoji": "🤡", "count": 1}],
    )
    _message(
        db_session,
        snapshot,
        conversation,
        external_id="2",
        sender=other,
        sent_at=datetime(2026, 8, 2, 9, 1, tzinfo=UTC),
        text="ахах точно",
    )
    _event(db_session, snapshot, target, revision, "🤡", names_listed=1, names_total=1)
    _reactor(
        db_session,
        snapshot,
        target,
        revision,
        reaction_key="🤡",
        external_id="user-o",
        participant=other,
        names_listed=1,
        names_total=1,
    )
    db_session.commit()
    updated = populate_reaction_grounding_bits(db_session, corpus.id, snapshot.id)
    db_session.commit()
    event = db_session.scalar(select(SnapshotReactionEvent))
    assert updated == 1
    assert event is not None
    assert event.time_slice == "2026-H2"
    assert event.grounding_bits & (1 << BIT_NEXT_LAUGH)
    move = assign_reaction_move(
        db_session,
        corpus.id,
        snapshot.id,
        message_id=target.id,
        reaction_key="🤡",
        reactor_external_id="user-o",
        participant_id=other.id,
    )
    assert move == "laugh_along"


def test_kind_missing_reported_on_community_cards(db_session: Session) -> None:
    corpus = _corpus(db_session)
    snapshot, conversation = _snapshot(db_session, corpus)
    author = _person(db_session, corpus, "Автор")
    target, revision = _message(
        db_session,
        snapshot,
        conversation,
        external_id="1",
        sender=author,
        sent_at=START,
        text="Реплика",
        reactions=[
            {"emoji": "cemoji:unknown", "count": 4, "type": "custom_emoji", "kind_missing": True}
        ],
    )
    _event(
        db_session,
        snapshot,
        target,
        revision,
        "cemoji:unknown",
        names_listed=0,
        names_total=4,
    )
    db_session.commit()
    cards = community_reaction_cards(db_session, corpus.id, snapshot.id)
    assert cards["kind_missing"] == 4
    assert cards["total"] == 4
    assert cards["named"] == 0


def _tone_fact(
    session: Session,
    snapshot: CorpusSnapshot,
    message: Message,
    revision: MessageRevision,
    *,
    cues: int = 0,
    next_message_id: str | None = None,
    talk_id: str | None = None,
    activity_day: int = 1,
) -> None:
    session.add(
        SnapshotToneFact(
            snapshot_id=snapshot.id,
            message_id=message.id,
            revision_id=revision.id,
            corpus_id=snapshot.corpus_id,
            cue_version="tone-cues-ru@0.2.0",
            codebook_version="tone-v0.2",
            cues=cues,
            cue_class="none",
            talk_id=talk_id or message.id,
            activity_day=activity_day,
            next_message_id=next_message_id,
            next_turn_missing=next_message_id is None,
            before_class="обычное",
            after_class="обычный ответ" if next_message_id else "никто не ответил",
            ellipsis=False,
            elong=False,
            dimin=False,
            codeswitch=False,
            deadpan_candidate=False,
            target_present=False,
        )
    )


def test_self_reply_laugh_without_facts_and_short_ack_backchannel(db_session: Session) -> None:
    corpus = _corpus(db_session)
    snapshot, conversation = _snapshot(db_session, corpus)
    author = _person(db_session, corpus, "Автор")
    reactor = _person(db_session, corpus, "Реактор")
    laugh_target, laugh_rev = _message(
        db_session,
        snapshot,
        conversation,
        external_id="1",
        sender=author,
        sent_at=START,
        text="Шутка",
        reactions=[{"emoji": "👍", "count": 1}],
    )
    _message(
        db_session,
        snapshot,
        conversation,
        external_id="2",
        sender=author,
        sent_at=START + timedelta(minutes=1),
        text="ахах сам",
    )
    ack_target, ack_rev = _message(
        db_session,
        snapshot,
        conversation,
        external_id="3",
        sender=author,
        sent_at=START + timedelta(hours=2),
        text="Вопрос",
        reactions=[{"emoji": "👍", "count": 1}],
    )
    _message(
        db_session,
        snapshot,
        conversation,
        external_id="4",
        sender=author,
        sent_at=START + timedelta(hours=2, minutes=1),
        text="ага",
    )
    long_target, long_rev = _message(
        db_session,
        snapshot,
        conversation,
        external_id="5",
        sender=author,
        sent_at=START + timedelta(hours=4),
        text="Ещё вопрос",
        reactions=[{"emoji": "👍", "count": 1}],
    )
    _message(
        db_session,
        snapshot,
        conversation,
        external_id="6",
        sender=author,
        sent_at=START + timedelta(hours=4, minutes=1),
        text="я потом подробно отвечу на это сообщение",
    )
    for message, revision in (
        (laugh_target, laugh_rev),
        (ack_target, ack_rev),
        (long_target, long_rev),
    ):
        _event(db_session, snapshot, message, revision, "👍", names_listed=1, names_total=1)
        _reactor(
            db_session,
            snapshot,
            message,
            revision,
            reaction_key="👍",
            external_id="user-r",
            participant=reactor,
            names_listed=1,
            names_total=1,
        )
    db_session.commit()
    populate_reaction_grounding_bits(db_session, corpus.id, snapshot.id)
    db_session.commit()
    assert (
        assign_reaction_move(
            db_session,
            corpus.id,
            snapshot.id,
            message_id=laugh_target.id,
            reaction_key="👍",
            reactor_external_id="user-r",
            participant_id=reactor.id,
        )
        == "laugh_along"
    )
    assert (
        assign_reaction_move(
            db_session,
            corpus.id,
            snapshot.id,
            message_id=ack_target.id,
            reaction_key="👍",
            reactor_external_id="user-r",
            participant_id=reactor.id,
        )
        == "backchannel"
    )
    assert (
        assign_reaction_move(
            db_session,
            corpus.id,
            snapshot.id,
            message_id=long_target.id,
            reaction_key="👍",
            reactor_external_id="user-r",
            participant_id=reactor.id,
        )
        == "unclear"
    )


def test_agree_bit_uses_soglasen_when_facts_exist(db_session: Session) -> None:
    corpus = _corpus(db_session)
    snapshot, conversation = _snapshot(db_session, corpus)
    author = _person(db_session, corpus, "Автор")
    other = _person(db_session, corpus, "Другой")
    target, revision = _message(
        db_session,
        snapshot,
        conversation,
        external_id="1",
        sender=author,
        sent_at=START,
        text="Давайте так",
        reactions=[{"emoji": "👍", "count": 1}],
    )
    nxt, nxt_rev = _message(
        db_session,
        snapshot,
        conversation,
        external_id="2",
        sender=other,
        sent_at=START + timedelta(minutes=1),
        text="согласен",
    )
    _tone_fact(db_session, snapshot, target, revision, next_message_id=nxt.id)
    _tone_fact(db_session, snapshot, nxt, nxt_rev, cues=0)
    _event(db_session, snapshot, target, revision, "👍", names_listed=1, names_total=1)
    db_session.commit()
    populate_reaction_grounding_bits(db_session, corpus.id, snapshot.id)
    db_session.commit()
    event = db_session.scalar(select(SnapshotReactionEvent))
    assert event is not None
    assert event.grounding_bits & (1 << BIT_NEXT_AGREE)


def test_snapshot_tone_fact_cues_drive_laugh_and_echo_bits(db_session: Session) -> None:
    assert CUE_BITS["laugh"] == 0
    assert CUE_BITS["echo"] == 2
    assert CUE_BITS["quote_voice"] == 24
    corpus = _corpus(db_session)
    snapshot, conversation = _snapshot(db_session, corpus)
    author = _person(db_session, corpus, "Автор")
    other = _person(db_session, corpus, "Другой")
    target, revision = _message(
        db_session,
        snapshot,
        conversation,
        external_id="1",
        sender=author,
        sent_at=START,
        text="Реплика без смеха",
        reactions=[{"emoji": "👍", "count": 1}],
    )
    nxt, nxt_rev = _message(
        db_session,
        snapshot,
        conversation,
        external_id="2",
        sender=other,
        sent_at=START + timedelta(minutes=1),
        text="нейтральный ответ",
    )
    _tone_fact(db_session, snapshot, target, revision, next_message_id=nxt.id)
    _tone_fact(
        db_session,
        snapshot,
        nxt,
        nxt_rev,
        cues=(1 << CUE_BITS["laugh"]) | (1 << CUE_BITS["echo"]),
    )
    _event(db_session, snapshot, target, revision, "👍", names_listed=1, names_total=1)
    db_session.commit()
    populate_reaction_grounding_bits(db_session, corpus.id, snapshot.id)
    db_session.commit()
    event = db_session.scalar(select(SnapshotReactionEvent))
    assert event is not None
    assert event.grounding_bits & (1 << BIT_NEXT_LAUGH)
    assert event.grounding_bits & (1 << BIT_NEXT_ECHO)


def test_reply_to_sticker_requires_next_text_turn(db_session: Session) -> None:
    corpus = _corpus(db_session)
    snapshot, conversation = _snapshot(db_session, corpus)
    author = _person(db_session, corpus, "Автор")
    other = _person(db_session, corpus, "Другой")
    sticker, sticker_rev = _message(
        db_session,
        snapshot,
        conversation,
        external_id="1",
        sender=author,
        sent_at=START,
        text="",
        reactions=[{"emoji": "👍", "count": 1}],
        meta={"media_type": "sticker", "file": "sticker.webp"},
    )
    _message(
        db_session,
        snapshot,
        conversation,
        external_id="2",
        sender=other,
        sent_at=START + timedelta(minutes=1),
        text="просто дальше",
    )
    _message(
        db_session,
        snapshot,
        conversation,
        external_id="3",
        sender=other,
        sent_at=START + timedelta(minutes=2),
        text="ответ на стикер",
        reply_to="1",
    )
    _event(db_session, snapshot, sticker, sticker_rev, "👍", names_listed=0, names_total=1)
    db_session.commit()
    populate_reaction_grounding_bits(db_session, corpus.id, snapshot.id)
    db_session.commit()
    event = db_session.scalar(select(SnapshotReactionEvent))
    assert event is not None
    assert not (event.grounding_bits & (1 << BIT_REPLY_TO_STICKER))

    corpus2 = _corpus(db_session, "Стикер2")
    snapshot2, conversation2 = _snapshot(db_session, corpus2)
    author2 = _person(db_session, corpus2, "Автор")
    other2 = _person(db_session, corpus2, "Другой")
    sticker2, sticker2_rev = _message(
        db_session,
        snapshot2,
        conversation2,
        external_id="1",
        sender=author2,
        sent_at=START,
        text="",
        reactions=[{"emoji": "👍", "count": 1}],
        meta={"media_type": "sticker", "file": "sticker.webp"},
    )
    _message(
        db_session,
        snapshot2,
        conversation2,
        external_id="2",
        sender=other2,
        sent_at=START + timedelta(minutes=1),
        text="ответ на стикер",
        reply_to="1",
    )
    _event(db_session, snapshot2, sticker2, sticker2_rev, "👍", names_listed=0, names_total=1)
    db_session.commit()
    populate_reaction_grounding_bits(db_session, corpus2.id, snapshot2.id)
    db_session.commit()
    event2 = db_session.scalar(
        select(SnapshotReactionEvent).where(SnapshotReactionEvent.snapshot_id == snapshot2.id)
    )
    assert event2 is not None
    assert event2.grounding_bits & (1 << BIT_REPLY_TO_STICKER)


def test_manski_bounds_widen_with_unnamed_reactors(db_session: Session) -> None:
    corpus = _corpus(db_session)
    snapshot, conversation = _snapshot(db_session, corpus)
    author = _person(db_session, corpus, "Автор")
    other = _person(db_session, corpus, "Другой")
    target, revision = _message(
        db_session,
        snapshot,
        conversation,
        external_id="1",
        sender=author,
        sent_at=START,
        text="Шутка",
        reactions=[{"emoji": "👍", "count": 4}],
    )
    _message(
        db_session,
        snapshot,
        conversation,
        external_id="2",
        sender=other,
        sent_at=START + timedelta(minutes=1),
        text="ахах точно",
    )
    _event(db_session, snapshot, target, revision, "👍", names_listed=1, names_total=4)
    _reactor(
        db_session,
        snapshot,
        target,
        revision,
        reaction_key="👍",
        external_id="user-o",
        participant=other,
        names_listed=1,
        names_total=4,
    )
    db_session.commit()
    populate_reaction_grounding_bits(db_session, corpus.id, snapshot.id)
    db_session.commit()
    card = community_reaction_cards(db_session, corpus.id, snapshot.id, "👍")["cards"][0]
    assert card["unnamed"] == 3
    laugh = card["manski"]["laugh_along"]
    assert laugh["lower"] == pytest.approx(0.25)
    assert laugh["upper"] == pytest.approx(1.0)
    assert card["manski"]["ironize"]["lower"] == pytest.approx(0.0)
    assert card["manski"]["ironize"]["upper"] == pytest.approx(0.75)


def test_pair_semantics_profile_off_and_level3_gate(db_session: Session) -> None:
    corpus = _corpus(db_session)
    snapshot, conversation = _snapshot(db_session, corpus)
    author = _person(db_session, corpus, "Автор")
    reactor = _person(db_session, corpus, "Реактор")
    for index in range(20):
        sent = START + timedelta(minutes=index)
        target, revision = _message(
            db_session,
            snapshot,
            conversation,
            external_id=str(index + 1),
            sender=author,
            sent_at=sent,
            text=f"Реплика {index}",
            reactions=[{"emoji": "👍", "count": 1}],
        )
        _event(db_session, snapshot, target, revision, "👍", names_listed=1, names_total=1)
        _reactor(
            db_session,
            snapshot,
            target,
            revision,
            reaction_key="👍",
            external_id="user-r",
            participant=reactor,
            names_listed=1,
            names_total=1,
        )
    db_session.commit()
    pair = pair_semantics(db_session, corpus.id, snapshot.id, reactor.id, author.id)
    assert pair["n_named"] == 20
    assert pair["level"] < 3
    db_session.add(
        PersonProfileSettings(
            corpus_id=corpus.id,
            participant_id=reactor.id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=START,
        )
    )
    db_session.commit()
    off = pair_semantics(db_session, corpus.id, snapshot.id, reactor.id, author.id)
    assert off["state"] == "profile_off"


def test_gloss_evidence_must_belong_to_corpus(db_session: Session) -> None:
    left = _corpus(db_session, "Левый")
    right = _corpus(db_session, "Правый")
    left_snap, left_conv = _snapshot(db_session, left)
    right_snap, right_conv = _snapshot(db_session, right)
    author = _person(db_session, left, "Автор")
    foreign = _person(db_session, right, "Чужой")
    _message(
        db_session,
        left_snap,
        left_conv,
        external_id="1",
        sender=author,
        sent_at=START,
        text="Реплика",
    )
    foreign_msg, foreign_rev = _message(
        db_session,
        right_snap,
        right_conv,
        external_id="1",
        sender=foreign,
        sent_at=START,
        text="Чужая",
    )
    db_session.commit()
    with pytest.raises(ValueError):
        create_reaction_gloss(
            db_session,
            left.id,
            sign_key="👍",
            gloss="support",
            evidence=[
                {
                    "message_id": foreign_msg.id,
                    "revision_id": foreign_rev.id,
                    "start_codepoint": 0,
                    "end_codepoint": 2,
                }
            ],
        )


def test_excluded_reactor_reactions_are_suppressed(db_session: Session) -> None:
    corpus = _corpus(db_session)
    snapshot, conversation = _snapshot(db_session, corpus)
    author = _person(db_session, corpus, "Автор")
    reactor = _person(db_session, corpus, "Реактор")
    target, revision = _message(
        db_session,
        snapshot,
        conversation,
        external_id="1",
        sender=author,
        sent_at=START,
        text="Реплика",
        reactions=[{"emoji": "👍", "count": 1}],
    )
    _event(db_session, snapshot, target, revision, "👍", names_listed=1, names_total=1)
    db_session.add(
        ParticipantIdentity(
            id=new_id(),
            participant_id=reactor.id,
            corpus_id=corpus.id,
            platform="telegram",
            source_namespace="telegram",
            external_id="reactor-ex",
            display_name="Реактор",
        )
    )
    db_session.add(ExcludedPerson(external_id="reactor-ex", checked_corpus_ids=[]))
    db_session.commit()
    off = person_reactions(db_session, corpus.id, snapshot.id, reactor.id)
    pair = pair_semantics(db_session, corpus.id, snapshot.id, reactor.id, author.id)
    assert off["reason"] == "profile_off"
    assert pair["state"] == "profile_off"


def _count_sql(session: Session, fn):
    engine = session.get_bind()
    counted = {"n": 0}

    def _before(*_args, **_kwargs) -> None:
        counted["n"] += 1

    event.listen(engine, "before_cursor_execute", _before)
    try:
        result = fn()
    finally:
        event.remove(engine, "before_cursor_execute", _before)
    return result, counted["n"]


def test_pair_semantics_batch_parity_and_constant_queries(db_session: Session) -> None:
    corpus = _corpus(db_session)
    snapshot, conversation = _snapshot(db_session, corpus)
    author = _person(db_session, corpus, "Автор")
    reactor = _person(db_session, corpus, "Реактор")
    other = _person(db_session, corpus, "Другой")
    hidden = _person(db_session, corpus, "Скрытый")
    unresolved_target, unresolved_rev = _message(
        db_session,
        snapshot,
        conversation,
        external_id="u1",
        sender=None,
        sent_at=START,
        text="Без автора",
        reactions=[{"emoji": "👍", "count": 1}],
    )
    _event(
        db_session,
        snapshot,
        unresolved_target,
        unresolved_rev,
        "👍",
        names_listed=1,
        names_total=1,
    )
    _reactor(
        db_session,
        snapshot,
        unresolved_target,
        unresolved_rev,
        reaction_key="👍",
        external_id="user-r",
        participant=reactor,
        names_listed=1,
        names_total=1,
    )
    for index, sender in enumerate((author, other, hidden), start=1):
        target, revision = _message(
            db_session,
            snapshot,
            conversation,
            external_id=str(index),
            sender=sender,
            sent_at=START + timedelta(minutes=index),
            text=f"Реплика {index}",
            reactions=[{"emoji": "👍", "count": 1}],
        )
        _event(db_session, snapshot, target, revision, "👍", names_listed=1, names_total=1)
        _reactor(
            db_session,
            snapshot,
            target,
            revision,
            reaction_key="👍",
            external_id="user-r",
            participant=reactor,
            names_listed=1,
            names_total=1,
        )
    db_session.add(
        PersonProfileSettings(
            corpus_id=corpus.id,
            participant_id=hidden.id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=START,
        )
    )
    db_session.add(
        ParticipantIdentity(
            id=new_id(),
            participant_id=other.id,
            corpus_id=corpus.id,
            platform="telegram",
            source_namespace="telegram",
            external_id="other-ex",
            display_name="Другой",
        )
    )
    db_session.add(ExcludedPerson(external_id="other-ex", checked_corpus_ids=[]))
    db_session.commit()

    people = [author.id, reactor.id, other.id, hidden.id]
    standalone = {
        (src, dst): pair_semantics(db_session, corpus.id, snapshot.id, src, dst)
        for src in people
        for dst in people
        if src != dst
    }
    context = build_reaction_pair_context(db_session, corpus.id, snapshot.id)
    batched = pair_semantics_batch(
        db_session, corpus.id, snapshot.id, context=context
    )
    for src in people:
        for dst in people:
            if src == dst:
                continue
            expected = standalone[(src, dst)]
            got = pair_semantics(
                db_session, corpus.id, snapshot.id, src, dst, context=context
            )
            assert got == expected
            assert batched[(src, dst)] == expected
            assert set(got) == {"level", "p_warm", "p_iron", "p_adv", "n_named", "state"}
    assert standalone[(reactor.id, hidden.id)]["state"] == "profile_off"
    assert standalone[(reactor.id, other.id)]["state"] == "profile_off"
    assert standalone[(reactor.id, author.id)]["n_named"] == 1

    def _all_pairs():
        ctx = build_reaction_pair_context(db_session, corpus.id, snapshot.id)
        return pair_semantics_batch(
            db_session, corpus.id, snapshot.id, context=ctx
        )

    _payload, queries = _count_sql(db_session, _all_pairs)
    assert queries <= 20, f"all-pairs pair_semantics issued {queries} SQL queries"
