from __future__ import annotations

from sqlalchemy.orm import Session
from tone_archive import build_tone_archive

from prometheus_observatory.tone.facts import build_tone_facts
from prometheus_observatory.tone.phrases import (
    _has_other_laughter,
    _rows,
    catchphrases,
    echo_pairs,
    lexical_lifecycle,
    person_phrase_uses,
    rituals,
    stories,
)


def test_phrase_helpers_are_snapshot_scoped_and_skip_null_senders_in_person_lists(
    db_session: Session,
) -> None:
    archive = build_tone_archive(db_session)
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    assert isinstance(catchphrases(db_session, archive.corpus.id, archive.snapshot.id), list)
    assert isinstance(rituals(db_session, archive.corpus.id, archive.snapshot.id), list)
    assert isinstance(stories(db_session, archive.corpus.id, archive.snapshot.id), list)
    assert isinstance(echo_pairs(db_session, archive.corpus.id, archive.snapshot.id), list)
    life = lexical_lifecycle(db_session, archive.corpus.id, archive.snapshot.id)
    assert all(item["label"] == "состав участников" for item in life)
    person = archive.participants["Аня"]
    uses = person_phrase_uses(
        db_session, archive.corpus.id, archive.snapshot.id, person.id
    )
    assert uses
    empty = person_phrase_uses(
        db_session, archive.corpus.id, archive.snapshot.id, "missing-person"
    )
    assert empty == []


def test_form08_laughter_looks_three_other_turns_and_skips_quotes(
    db_session: Session,
) -> None:
    rows = [
        {"sender": "Аня", "text": "наш стенд готов", "external_id": "1"},
        {"sender": "Аня", "text": "ещё раз про стенд", "external_id": "2"},
        {"sender": "Борис", "text": "смотрю логи", "external_id": "3"},
        {"sender": "Вера", "text": "подожди минуту", "external_id": "4"},
        {"sender": "Борис", "text": "ахаха вот это да", "external_id": "5"},
        {
            "sender": "Вера",
            "text": "цитата «наш стенд готов» и ссылка https://example.test/stand",
            "external_id": "6",
            "raw_metadata": {"source_sender_name": "Аня"},
        },
    ]
    archive = build_tone_archive(db_session, rows=rows, chat_id="chat-form08")
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    scanned = _rows(db_session, archive.corpus.id, archive.snapshot.id)
    assert _has_other_laughter(scanned, 0) is True
    quoted = next(row for row in scanned if "цитата" in row["own"])
    assert "стенд" not in quoted["lemmas"]
    assert "example" not in quoted["lemmas"]
    assert "аня" not in quoted["lemmas"]


def test_phrase_helpers_accept_precomputed_rows(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    scanned = _rows(db_session, archive.corpus.id, archive.snapshot.id)
    assert catchphrases(
        db_session, archive.corpus.id, archive.snapshot.id, rows=scanned
    ) == catchphrases(db_session, archive.corpus.id, archive.snapshot.id)
    assert rituals(
        db_session, archive.corpus.id, archive.snapshot.id, rows=scanned
    ) == rituals(db_session, archive.corpus.id, archive.snapshot.id)
    assert stories(
        db_session, archive.corpus.id, archive.snapshot.id, rows=scanned
    ) == stories(db_session, archive.corpus.id, archive.snapshot.id)
    assert lexical_lifecycle(
        db_session, archive.corpus.id, archive.snapshot.id, rows=scanned
    ) == lexical_lifecycle(db_session, archive.corpus.id, archive.snapshot.id)
