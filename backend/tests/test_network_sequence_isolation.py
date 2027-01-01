from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.orm import Session
from tone_archive import build_tone_archive

from prometheus_observatory.models import (
    AnalysisRun,
    Annotation,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    PropositionMention,
    SnapshotMessageRevision,
    Span,
    Utterance,
    new_id,
)
from prometheus_observatory.network_sequence import NetworkSequenceService
from prometheus_observatory.text import text_hash


def _attach_proposition(
    session: Session,
    *,
    snapshot_id: str,
    revision: MessageRevision,
    text: str,
) -> PropositionMention:
    run = AnalysisRun(
        snapshot_id=snapshot_id,
        run_type="foundation",
        status="completed",
        configuration={},
    )
    session.add(run)
    session.flush()
    utterance = Utterance(
        revision_id=revision.id,
        start_codepoint=0,
        end_codepoint=len(text),
        exact_text=text,
        exact_text_hash=text_hash(text),
    )
    span = Span(
        revision_id=revision.id,
        start_codepoint=0,
        end_codepoint=len(text),
        exact_text=text,
        exact_text_hash=text_hash(text),
    )
    session.add_all([utterance, span])
    session.flush()
    annotation = Annotation(
        snapshot_id=snapshot_id,
        run_id=run.id,
        object_type="span",
        object_id=span.id,
        kind="proposition",
        value={"text": text},
        provenance={"invented": True},
    )
    session.add(annotation)
    session.flush()
    mention = PropositionMention(
        annotation_id=annotation.id,
        utterance_id=utterance.id,
        span_id=span.id,
        normalized_text=text,
    )
    session.add(mention)
    session.flush()
    return mention


def test_proposition_senders_never_leak_across_corpus_or_snapshot(
    db_session: Session,
) -> None:
    home = build_tone_archive(db_session, chat_id="chat-home-seq")
    foreign = build_tone_archive(
        db_session, name="Чужой корпус", chat_id="chat-foreign-seq"
    )
    home_message = home.messages["1"]
    home_revision = home.revisions["1"]
    foreign_message = foreign.messages["1"]
    foreign_revision = foreign.revisions["1"]
    home_text = "домашняя реплика"
    foreign_text = "чужая реплика"
    home_mention = _attach_proposition(
        db_session,
        snapshot_id=home.snapshot.id,
        revision=home_revision,
        text=home_text,
    )
    foreign_mention = _attach_proposition(
        db_session,
        snapshot_id=foreign.snapshot.id,
        revision=foreign_revision,
        text=foreign_text,
    )

    later_snapshot = CorpusSnapshot(
        corpus_id=home.corpus.id,
        source_hash="c" * 64,
        manifest_hash="d" * 64,
        message_count=1,
        label="later-home",
    )
    db_session.add(later_snapshot)
    db_session.flush()
    later_revision = MessageRevision(
        message_id=home_message.id,
        revision_number=2,
        text="поздняя редакция",
        text_hash=text_hash("поздняя редакция"),
        language="ru",
    )
    db_session.add(later_revision)
    db_session.flush()
    db_session.add(
        SnapshotMessageRevision(
            snapshot_id=later_snapshot.id,
            message_id=home_message.id,
            revision_id=later_revision.id,
        )
    )
    later_mention = _attach_proposition(
        db_session,
        snapshot_id=later_snapshot.id,
        revision=later_revision,
        text="поздняя редакция",
    )

    foreign_sender = foreign.participants["Аня"]
    leaked = Message(
        id=new_id(),
        conversation_id=home.conversation.id,
        external_id="leaked-sender",
        sender_id=foreign_sender.id,
        sent_at=datetime(2024, 3, 2, 12, 0, tzinfo=UTC),
        source_local_timestamp="2024-03-02T12:00:00",
        resolved_timestamp=datetime(2024, 3, 2, 12, 0, tzinfo=UTC),
    )
    db_session.add(leaked)
    db_session.flush()
    leaked_revision = MessageRevision(
        message_id=leaked.id,
        text="чужой отправитель",
        text_hash=text_hash("чужой отправитель"),
        language="ru",
    )
    db_session.add(leaked_revision)
    db_session.flush()
    db_session.add(
        SnapshotMessageRevision(
            snapshot_id=home.snapshot.id,
            message_id=leaked.id,
            revision_id=leaked_revision.id,
        )
    )
    leaked_mention = _attach_proposition(
        db_session,
        snapshot_id=home.snapshot.id,
        revision=leaked_revision,
        text="чужой отправитель",
    )
    db_session.commit()

    senders = NetworkSequenceService(db_session)._proposition_senders(
        home.corpus.id, home.snapshot.id
    )
    assert home_mention.id in senders
    assert senders[home_mention.id] == home.participants["Аня"].id
    assert foreign_mention.id not in senders
    assert later_mention.id not in senders
    assert leaked_mention.id in senders
    assert senders[leaked_mention.id] is None
    assert foreign_message.id != home_message.id
    assert db_session.get(Participant, foreign_sender.id) is not None
