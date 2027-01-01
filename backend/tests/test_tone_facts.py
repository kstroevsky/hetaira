from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session
from tone_archive import build_tone_archive

from prometheus_observatory.models_tone import SnapshotSignUse, SnapshotToneFact
from prometheus_observatory.tone.cues import has_cue
from prometheus_observatory.tone.facts import build_tone_facts, play_cues


def test_facts_write_rows_forwards_zero_and_play_cues(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    written = build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    assert written == archive.snapshot.message_count
    facts = {
        row.message_id: row
        for row in db_session.scalars(
            select(SnapshotToneFact).where(
                SnapshotToneFact.snapshot_id == archive.snapshot.id,
                SnapshotToneFact.corpus_id == archive.corpus.id,
            )
        )
    }
    laugh_id = archive.messages["2"].id
    forward_id = archive.messages["6"].id
    assert has_cue(facts[laugh_id].cues, "laugh")
    assert facts[laugh_id].cue_class == "play"
    assert facts[forward_id].cues == 0
    bits = play_cues(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        [laugh_id, forward_id],
    )
    assert bits[laugh_id]["laugh"] is True
    assert "smile" not in bits[laugh_id]
    assert bits[forward_id] == {
        "laugh": False,
        "echo": False,
        "play_words": False,
        "deadpan": False,
    }


def test_facts_isolation_and_null_sender_still_get_rows(db_session: Session) -> None:
    first = build_tone_archive(db_session, chat_id="chat-a")
    second = build_tone_archive(db_session, name="Другой", chat_id="chat-b")
    build_tone_facts(db_session, first.corpus.id, first.snapshot.id)
    db_session.commit()
    foreign = play_cues(
        db_session,
        second.corpus.id,
        first.snapshot.id,
        [first.messages["2"].id],
    )
    assert foreign == {}
    own = list(
        db_session.scalars(
            select(SnapshotToneFact).where(SnapshotToneFact.corpus_id == first.corpus.id)
        )
    )
    assert own
    leaked = list(
        db_session.scalars(
            select(SnapshotToneFact).where(
                SnapshotToneFact.snapshot_id == first.snapshot.id,
                SnapshotToneFact.corpus_id == second.corpus.id,
            )
        )
    )
    assert leaked == []
    null_sender = first.messages["5"].id
    assert any(row.message_id == null_sender for row in own)
    uses = list(
        db_session.scalars(
            select(SnapshotSignUse).where(SnapshotSignUse.snapshot_id == first.snapshot.id)
        )
    )
    assert uses


def test_missing_next_turn_sets_form_class(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    last = db_session.scalar(
        select(SnapshotToneFact).where(
            SnapshotToneFact.message_id == archive.messages["10"].id,
            SnapshotToneFact.snapshot_id == archive.snapshot.id,
        )
    )
    assert last is not None
    assert last.next_turn_missing is True
    assert last.after_class == "никто не ответил"
    assert last.target_present is False
