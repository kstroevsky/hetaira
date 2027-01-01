from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta

from sqlalchemy import event
from sqlalchemy.orm import Session
from tone_archive import build_tone_archive

from prometheus_observatory.models import (
    AnalysisRun,
    Annotation,
    MessageRevision,
    SnapshotMessageObservation,
    SnapshotMessageReactor,
    SnapshotMessageRevision,
)
from prometheus_observatory.models_tone import ReactionGlossEntry
from prometheus_observatory.reactions import reactions_hash
from prometheus_observatory.snapshot_facts import _as_utc
from prometheus_observatory.text import text_hash
from prometheus_observatory.tone.cascades import cascades, snapshot_reaction_cascades
from prometheus_observatory.tone.chill import (
    fit_cox,
    person_chill_rates,
    reply_opportunities,
    snapshot_reply_opportunities,
)
from prometheus_observatory.tone.cues import detect_cues
from prometheus_observatory.tone.frames import message_frames, snapshot_frame_facts
from prometheus_observatory.tone.reactions import cascades as reaction_cascades
from prometheus_observatory.tone.shapes import snapshot_talk_shapes, talk_shapes
from prometheus_observatory.tone.shifts import lemma_key, snapshot_lemma_shift
from prometheus_observatory.tone.stance import (
    _weak_polarity,
    build_stance_snapshot_context,
    pair_signs,
    pair_signs_batch,
)
from prometheus_observatory.tone.stickers import sticker_cards, sticker_grounding
from prometheus_observatory.tone.voice import (
    message_voices,
    person_voice_counts,
    snapshot_irony_pairs,
    snapshot_voice_facts,
)


def _run(session: Session, snapshot_id: str) -> AnalysisRun:
    run = AnalysisRun(
        snapshot_id=snapshot_id,
        run_type="tone-frontier",
        status="completed",
        configuration={},
    )
    session.add(run)
    session.flush()
    return run


def _annotate(
    session: Session,
    snapshot_id: str,
    message_id: str,
    kind: str,
    value: dict,
    *,
    status: str = "confirmed",
) -> None:
    run = _run(session, snapshot_id)
    session.add(
        Annotation(
            snapshot_id=snapshot_id,
            run_id=run.id,
            object_type="message",
            object_id=message_id,
            kind=kind,
            value=value,
            evidence=[],
            status=status,
            provenance={"source": "invented-test"},
        )
    )
    session.flush()


def test_as_utc_treats_naive_sqlite_stamps_as_utc() -> None:
    naive = datetime(2024, 3, 1, 12, 0, 0)
    aware = datetime(2024, 3, 1, 12, 0, 0, tzinfo=UTC)
    assert _as_utc(naive) == aware
    assert _as_utc(aware).tzinfo is not None


def test_voice_seam_shape_forward_quote_and_null_sender(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        rows=[
            {"sender": "Аня", "text": "Привет, стенд сегодня живой?", "external_id": "1"},
            {
                "sender": "Борис",
                "text": "«чужая цитата целиком занимает реплику»",
                "external_id": "2",
            },
            {"sender": None, "text": "Сообщение без автора.", "external_id": "3"},
            {
                "sender": "Вера",
                "text": "Пересланный текст.",
                "external_id": "4",
                "raw_metadata": {"forwarded_from": "Вымышленный канал"},
            },
            {"sender": "Аня", "text": "Обычная своя реплика.", "external_id": "5"},
        ],
    )
    written = snapshot_voice_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    assert written == 5
    ids = [archive.messages[key].id for key in ("1", "2", "3", "4", "5")]
    voices = message_voices(db_session, archive.corpus.id, archive.snapshot.id, ids)
    assert set(voices) == set(ids)
    for payload in voices.values():
        assert set(payload) == {
            "voice_kind",
            "voice_basis",
            "quote_start",
            "quote_end",
            "state",
        }
        assert payload["state"] == "ok"
    quoted = voices[archive.messages["2"].id]
    assert quoted["voice_kind"] == "quoted"
    assert quoted["quote_start"] is not None
    assert quoted["quote_end"] is not None
    assert quoted["quote_start"] < quoted["quote_end"]
    text = archive.revisions["2"].text
    assert text[quoted["quote_start"] : quoted["quote_end"]].startswith("«")
    assert voices[archive.messages["4"].id]["voice_kind"] == "forwarded"
    assert voices[archive.messages["5"].id]["voice_kind"] == "self"
    counts = person_voice_counts(db_session, archive.corpus.id, archive.snapshot.id)
    assert None not in counts
    assert all(archive.messages["3"].id not in str(counts) for _ in [0])
    senders = {archive.participants[name].id for name in ("Аня", "Борис", "Вера")}
    assert set(counts) <= senders
    foreign = message_voices(
        db_session, "missing-corpus", archive.snapshot.id, ids
    )
    assert foreign == {}


def test_irony_pairs_stay_candidates_without_owner_reading(db_session: Session) -> None:
    start = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    archive = build_tone_archive(
        db_session,
        rows=[
            {
                "sender": "Аня",
                "text": "Ахаха, стенд опять гениален.",
                "external_id": "1",
                "sent_at": start,
            },
            {
                "sender": "Борис",
                "text": "В смысле? стенд гениален?",
                "external_id": "2",
                "sent_at": start + timedelta(minutes=1),
            },
            {
                "sender": "Аня",
                "text": "Шучу, это ирония.",
                "external_id": "3",
                "sent_at": start + timedelta(minutes=2),
            },
        ],
    )
    written = snapshot_irony_pairs(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    assert written >= 1
    from sqlalchemy import select

    from prometheus_observatory.models_tone import SnapshotIronyPair

    pair = db_session.scalar(
        select(SnapshotIronyPair).where(
            SnapshotIronyPair.snapshot_id == archive.snapshot.id,
            SnapshotIronyPair.message_id == archive.messages["1"].id,
        )
    )
    assert pair is not None
    assert pair.candidate is True
    assert pair.owner_collision is None
    voices = message_voices(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        [archive.messages["1"].id],
    )
    assert "tone" not in voices[archive.messages["1"].id]
    assert "badge" not in voices[archive.messages["1"].id]


def test_frames_seam_and_isolation(db_session: Session) -> None:
    first = build_tone_archive(db_session, chat_id="chat-a")
    second = build_tone_archive(db_session, name="Другой", chat_id="chat-b")
    snapshot_frame_facts(db_session, first.corpus.id, first.snapshot.id)
    db_session.commit()
    ids = [first.messages["1"].id, first.messages["4"].id]
    frames = message_frames(db_session, first.corpus.id, first.snapshot.id, ids)
    assert set(frames) == set(ids)
    for items in frames.values():
        assert items
        for item in items:
            assert set(item) == {"topic_key", "frame_code", "frame_basis", "state"}
    leaked = message_frames(db_session, second.corpus.id, first.snapshot.id, ids)
    assert leaked == {}


def test_chill_right_censor_quiet_hour_and_null_sender(db_session: Session) -> None:
    start = datetime(2024, 3, 1, 14, 0, tzinfo=UTC)
    rows = []
    people = ("Аня", "Борис", "Вера")
    for index in range(12):
        rows.append(
            {
                "sender": people[index % 3],
                "text": f"Реплика номер {index} про стенд.",
                "external_id": str(index + 1),
                "sent_at": start + timedelta(minutes=index),
            }
        )
    rows.append(
        {
            "sender": None,
            "text": "Без автора.",
            "external_id": "13",
            "sent_at": start + timedelta(minutes=12),
        }
    )
    quiet = datetime(2024, 3, 2, 3, 0, tzinfo=UTC)
    rows.append(
        {
            "sender": "Аня",
            "text": "Ночная реплика.",
            "external_id": "14",
            "sent_at": quiet,
        }
    )
    rows.append(
        {
            "sender": "Борис",
            "text": "Поздний ответ.",
            "external_id": "15",
            "sent_at": quiet + timedelta(hours=5),
        }
    )
    archive = build_tone_archive(db_session, rows=rows)
    snapshot_reply_opportunities(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    last_id = archive.messages["13"].id
    night_id = archive.messages["14"].id
    payload = reply_opportunities(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        [last_id, night_id, archive.messages["1"].id],
    )
    for item in payload.values():
        assert set(item) == {
            "gap_seconds",
            "censored",
            "hour_bin",
            "audience",
            "hazard_h",
            "chill_candidate",
            "state",
        }
    last = payload[last_id]
    assert last["censored"] is True
    assert last["gap_seconds"] is not None
    assert last["gap_seconds"] >= 0
    assert last["chill_candidate"] is False
    night = payload[night_id]
    assert night["chill_candidate"] is False
    rates = person_chill_rates(db_session, archive.corpus.id, archive.snapshot.id)
    assert None not in rates
    naive = datetime(2024, 3, 1, 14, 0, 0)
    assert _as_utc(naive).tzinfo is not None


def test_talk_shapes_are_talk_level(db_session: Session) -> None:
    start = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    rows = []
    people = ("Аня", "Борис")
    texts = [
        "Привет.",
        "Ахаха привет.",
        "Как стенд?",
        "Стенд живой.",
        "Спасибо.",
        "Не согласен со сроком.",
        "Ладно, проехали.",
        "Хорошо, работаем.",
        "Ещё одна реплика.",
    ]
    for index, text in enumerate(texts):
        rows.append(
            {
                "sender": people[index % 2],
                "text": text,
                "external_id": str(index + 1),
                "sent_at": start + timedelta(minutes=index),
            }
        )
    archive = build_tone_archive(db_session, rows=rows)
    written = snapshot_talk_shapes(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    assert written >= 1
    shapes = talk_shapes(db_session, archive.corpus.id, archive.snapshot.id)
    assert shapes
    for item in shapes:
        assert "talk_id" in item
        assert "archetype" in item
        assert "participant_id" not in item
        assert item["n_messages"] >= 1


def test_lemma_shift_preserves_yo_and_support_guard(db_session: Session) -> None:
    assert lemma_key("ёлка") != lemma_key("елка")
    start_a = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    start_b = datetime(2024, 9, 1, 12, 0, tzinfo=UTC)
    rows = []
    for index in range(45):
        rows.append(
            {
                "sender": "Аня" if index % 2 == 0 else "Борис",
                "text": f"ёлка рядом со снегом номер {index}",
                "external_id": f"a{index}",
                "sent_at": start_a + timedelta(minutes=index),
            }
        )
    for index in range(45):
        rows.append(
            {
                "sender": "Аня" if index % 2 == 0 else "Борис",
                "text": f"ёлка рядом с морем номер {index}",
                "external_id": f"b{index}",
                "sent_at": start_b + timedelta(minutes=index),
            }
        )
    archive = build_tone_archive(db_session, rows=rows)
    written = snapshot_lemma_shift(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        period_a="2024H1",
        period_b="2024H2",
    )
    db_session.commit()
    assert written >= 1
    from sqlalchemy import select

    from prometheus_observatory.models_tone import SnapshotLemmaShift

    stored = list(
        db_session.scalars(
            select(SnapshotLemmaShift).where(
                SnapshotLemmaShift.snapshot_id == archive.snapshot.id
            )
        )
    )
    lemmas = {row.lemma for row in stored}
    assert any("ё" in lemma or lemma == lemma_key("ёлка") for lemma in lemmas)
    yolka = [row for row in stored if "елк" in row.lemma.replace("ё", "е")]
    assert yolka
    rare = [row for row in stored if row.n_a < 40 or row.n_b < 40]
    assert all(row.apd is None and row.prt is None for row in rare)


def test_sticker_bits_and_cards_have_no_polarity(db_session: Session) -> None:
    start = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    archive = build_tone_archive(
        db_session,
        rows=[
            {
                "sender": "Аня",
                "text": "Смотри стенд.",
                "external_id": "1",
                "sent_at": start,
            },
            {
                "sender": "Аня",
                "text": "",
                "external_id": "2",
                "sent_at": start + timedelta(seconds=20),
                "raw_metadata": {
                    "media_type": "sticker",
                    "file_id": "stk-invented-1",
                    "file": "sticker.webp",
                },
            },
            {
                "sender": "Борис",
                "text": "Понял.",
                "external_id": "3",
                "reply_to": "2",
                "sent_at": start + timedelta(seconds=40),
            },
            {
                "sender": "Вера",
                "text": "ещё custom:abc123 тут",
                "external_id": "4",
                "sent_at": start + timedelta(minutes=2),
            },
        ],
    )
    bits = sticker_grounding(db_session, archive.corpus.id, archive.snapshot.id)
    sticker_id = archive.messages["2"].id
    mask = bits[sticker_id]
    assert mask & (1 << 13)
    assert mask & (1 << 14)
    assert mask & (1 << 15)
    db_session.add(
        ReactionGlossEntry(
            corpus_id=archive.corpus.id,
            sign_key="sticker:stk-invented-1",
            gloss="вымышленный стикер",
            participant_id=None,
            ironic_flag=False,
            evidence=[],
            status="active",
        )
    )
    db_session.commit()
    cards = sticker_cards(db_session, archive.corpus.id, archive.snapshot.id)
    assert cards["state"] == "ok"
    keys = {item["reaction_key"] for item in cards["items"]}
    assert "sticker:stk-invented-1" in keys
    assert "custom:abc123" in keys
    for item in cards["items"]:
        assert item["caption"] is None
        assert item["polarity"] is None
        assert "valence" not in item


def test_cascades_seam_counts_and_edit(db_session: Session) -> None:
    start = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    archive = build_tone_archive(
        db_session,
        rows=[
            {
                "sender": "Аня",
                "text": "Стенд готов.",
                "external_id": "1",
                "sent_at": start,
            },
            {
                "sender": "Борис",
                "text": "Вижу.",
                "external_id": "2",
                "sent_at": start + timedelta(minutes=2),
            },
        ],
    )
    target = archive.messages["1"]
    revision = archive.revisions["1"]
    reactions = [{"emoji": "👍", "count": 3, "type": "emoji"}]
    db_session.add(
        SnapshotMessageObservation(
            snapshot_id=archive.snapshot.id,
            message_id=target.id,
            revision_id=revision.id,
            reactions=reactions,
            reactions_hash=reactions_hash(reactions),
        )
    )
    people = [
        archive.participants["Аня"],
        archive.participants["Борис"],
        archive.participants["Вера"],
    ]
    for index, person in enumerate(people):
        db_session.add(
            SnapshotMessageReactor(
                snapshot_id=archive.snapshot.id,
                message_id=target.id,
                reaction_key="👍",
                reactor_external_id=f"user-{index}",
                participant_id=person.id,
                reacted_at=start + timedelta(minutes=index),
                source="export",
                corpus_id=archive.corpus.id,
                revision_id=revision.id,
                names_listed=3,
                names_total=3,
            )
        )
    edited = MessageRevision(
        message_id=target.id,
        revision_number=2,
        text="Стенд готов, правка.",
        text_hash=text_hash("Стенд готов, правка."),
        language="ru",
        edited_at=start + timedelta(minutes=4),
        revision_kind="edit",
    )
    db_session.add(edited)
    db_session.flush()
    link = db_session.query(SnapshotMessageRevision).filter_by(
        snapshot_id=archive.snapshot.id, message_id=target.id
    ).one()
    link.revision_id = edited.id
    db_session.commit()
    snapshot_reaction_cascades(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    payload = cascades(
        db_session, archive.corpus.id, archive.snapshot.id, [target.id]
    )
    item = payload[target.id]
    assert set(item) == {
        "named_reactions",
        "cascade",
        "reaction_then_text",
        "reaction_then_edit",
        "state",
    }
    assert item["named_reactions"] >= 3
    assert item["cascade"] is True
    assert item["reaction_then_text"] is True
    assert item["reaction_then_edit"] is True
    assert "label" not in item
    assert "tone" not in item


def test_stance_cue_only_stays_weak_census_q3_is_hard(db_session: Session) -> None:
    start = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    archive = build_tone_archive(
        db_session,
        rows=[
            {
                "sender": "Борис",
                "text": "Срок завтра.",
                "external_id": "1",
                "sent_at": start,
            },
            {
                "sender": "Аня",
                "text": "Не согласен с этим сроком.",
                "external_id": "2",
                "reply_to": "1",
                "sent_at": start + timedelta(minutes=1),
            },
            {
                "sender": "Борис",
                "text": "Ты дурак, если так думаешь.",
                "external_id": "3",
                "reply_to": "2",
                "sent_at": start + timedelta(minutes=2),
            },
            {
                "sender": "Аня",
                "text": "Стенд получился хорошо.",
                "external_id": "4",
                "reply_to": "3",
                "sent_at": start + timedelta(minutes=3),
            },
            {
                "sender": None,
                "text": "Не согласен без автора.",
                "external_id": "5",
                "reply_to": "4",
                "sent_at": start + timedelta(minutes=4),
            },
        ],
    )
    anya = archive.participants["Аня"].id
    boris = archive.participants["Борис"].id
    cue_only = pair_signs(
        db_session, archive.corpus.id, archive.snapshot.id, anya, boris
    )
    assert set(cue_only) == {
        "hard_pos",
        "hard_neg",
        "weak_pos",
        "weak_neg",
        "unresolved",
        "state",
    }
    assert cue_only["hard_pos"] == 0
    assert cue_only["hard_neg"] == 0
    assert cue_only["weak_neg"] >= 1
    _annotate(
        db_session,
        archive.snapshot.id,
        archive.messages["4"].id,
        "tone_of_thing",
        {"label": "хорошо", "target_start": 0, "target_end": 5},
        status="provisional",
    )
    db_session.commit()
    provisional_only = pair_signs(
        db_session, archive.corpus.id, archive.snapshot.id, anya, boris
    )
    assert provisional_only["hard_pos"] == 0
    _annotate(
        db_session,
        archive.snapshot.id,
        archive.messages["4"].id,
        "tone_of_thing",
        {"label": "хорошо", "target_start": 0, "target_end": 5},
    )
    db_session.commit()
    verified = pair_signs(
        db_session, archive.corpus.id, archive.snapshot.id, anya, boris
    )
    assert verified["hard_pos"] >= 1
    _annotate(
        db_session,
        archive.snapshot.id,
        archive.messages["2"].id,
        "tone_of_thing",
        {"label": "хорошо"},
        status="provisional",
    )
    db_session.commit()
    provisional = pair_signs(
        db_session, archive.corpus.id, archive.snapshot.id, anya, boris
    )
    assert provisional["hard_pos"] == verified["hard_pos"]
    reverse = pair_signs(
        db_session, archive.corpus.id, archive.snapshot.id, boris, anya
    )
    assert reverse["hard_pos"] == 0
    assert reverse["hard_neg"] == 0
    other = build_tone_archive(db_session, name="Чужой", chat_id="chat-x")
    leaked = pair_signs(
        db_session,
        other.corpus.id,
        archive.snapshot.id,
        anya,
        boris,
    )
    assert leaked["state"] == "unavailable"
    foreign_person = pair_signs(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        other.participants["Аня"].id,
        boris,
    )
    assert foreign_person["hard_pos"] == 0
    assert foreign_person["state"] == "unavailable"


def test_cross_corpus_seam_returns_empty(db_session: Session) -> None:
    first = build_tone_archive(db_session, chat_id="one")
    second = build_tone_archive(db_session, name="Два", chat_id="two")
    ids = [first.messages["1"].id]
    assert message_voices(db_session, second.corpus.id, first.snapshot.id, ids) == {}
    assert reply_opportunities(db_session, second.corpus.id, first.snapshot.id, ids) == {}
    assert cascades(db_session, second.corpus.id, first.snapshot.id, ids) == {}
    assert message_frames(db_session, second.corpus.id, first.snapshot.id, ids) == {}


def test_pythonhashseed_determinism() -> None:
    script = """
from sqlalchemy.orm import sessionmaker
from prometheus_observatory.database import Base, create_configured_engine
from prometheus_observatory.tone.cascades import cascades, snapshot_reaction_cascades
from prometheus_observatory.tone.chill import reply_opportunities, snapshot_reply_opportunities
from prometheus_observatory.tone.frames import message_frames, snapshot_frame_facts
from prometheus_observatory.tone.shapes import snapshot_talk_shapes, talk_shapes
from prometheus_observatory.tone.shifts import lemma_shifts, snapshot_lemma_shift
from prometheus_observatory.tone.stance import pair_signs
from prometheus_observatory.tone.stickers import sticker_cards, sticker_grounding
from prometheus_observatory.tone.voice import (
    message_voices,
    snapshot_irony_pairs,
    snapshot_voice_facts,
)
from tone_archive import build_tone_archive
import json, hashlib, os
path = os.environ["ARCHIVE_DB"]
engine = create_configured_engine(f"sqlite:///{path}")
Base.metadata.create_all(engine)
factory = sessionmaker(bind=engine, expire_on_commit=False)
with factory() as session:
    archive = build_tone_archive(session)
    corpus_id, snapshot_id = archive.corpus.id, archive.snapshot.id
    snapshot_voice_facts(session, corpus_id, snapshot_id)
    snapshot_irony_pairs(session, corpus_id, snapshot_id)
    snapshot_frame_facts(session, corpus_id, snapshot_id)
    snapshot_reply_opportunities(session, corpus_id, snapshot_id)
    snapshot_talk_shapes(session, corpus_id, snapshot_id)
    snapshot_lemma_shift(session, corpus_id, snapshot_id)
    snapshot_reaction_cascades(session, corpus_id, snapshot_id)
    session.commit()
    ids = [archive.messages[str(i)].id for i in range(1, 11)]
    voices = []
    frames = []
    chills = []
    cascade_rows = []
    bits = sticker_grounding(session, corpus_id, snapshot_id)
    for index in range(1, 11):
        message = archive.messages[str(index)]
        voice = message_voices(session, corpus_id, snapshot_id, [message.id])[message.id]
        voices.append((str(index), voice["voice_kind"], voice["voice_basis"]))
        frame = message_frames(session, corpus_id, snapshot_id, [message.id])[message.id]
        frames.append((str(index), [(item["topic_key"], item["frame_code"]) for item in frame]))
        chill = reply_opportunities(session, corpus_id, snapshot_id, [message.id])[message.id]
        chills.append((str(index), chill["censored"], chill["hour_bin"], chill["chill_candidate"]))
        cascade = cascades(session, corpus_id, snapshot_id, [message.id])[message.id]
        cascade_rows.append((str(index), cascade["named_reactions"], cascade["cascade"]))
    shapes = [
        (item["n_messages"], item["archetype"], item["state"])
        for item in talk_shapes(session, corpus_id, snapshot_id)
    ]
    shifts = [
        (item["lemma"], item["n_a"], item["n_b"], item["apd"], item["prt"])
        for item in lemma_shifts(session, corpus_id, snapshot_id)
    ]
    stickers = sticker_cards(session, corpus_id, snapshot_id)
    stance = pair_signs(
        session,
        corpus_id,
        snapshot_id,
        archive.participants["Аня"].id,
        archive.participants["Борис"].id,
    )
    payload = {
        "voices": voices,
        "frames": frames,
        "chills": chills,
        "cascades": cascade_rows,
        "shapes": shapes,
        "shifts": shifts,
        "sticker_bits": sorted(
            (archive.messages[key].external_id, bits[archive.messages[key].id])
            for key in archive.messages
        ),
        "sticker_cards": [
            (item["reaction_key"], item["uses"], item["polarity"])
            for item in stickers["items"]
        ],
        "stance": stance,
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    print(hashlib.sha256(encoded.encode()).hexdigest())
"""
    env_base = os.environ.copy()
    repo_src = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "src")
    )
    tests_dir = os.path.abspath(os.path.dirname(__file__))
    env_base["PYTHONPATH"] = os.pathsep.join([repo_src, tests_dir])
    digests = []
    for seed in ("1", "2"):
        db_path = os.path.join(
            os.environ.get("TMPDIR", "/tmp"), f"tone-frontier-{seed}.db"
        )
        if os.path.exists(db_path):
            os.remove(db_path)
        env = dict(env_base)
        env["PYTHONHASHSEED"] = seed
        env["ARCHIVE_DB"] = db_path
        completed = subprocess.run(
            [sys.executable, "-c", script],
            check=True,
            capture_output=True,
            text=True,
            env=env,
        )
        digests.append(completed.stdout.strip())
        os.remove(db_path)
    assert digests[0] == digests[1]
    assert len(digests[0]) == 64


def test_default_archive_builds_all_frontier_writers(db_session: Session) -> None:
    archive = build_tone_archive(db_session)
    corpus_id, snapshot_id = archive.corpus.id, archive.snapshot.id
    assert snapshot_voice_facts(db_session, corpus_id, snapshot_id) == 10
    snapshot_irony_pairs(db_session, corpus_id, snapshot_id)
    snapshot_frame_facts(db_session, corpus_id, snapshot_id)
    snapshot_reply_opportunities(db_session, corpus_id, snapshot_id)
    snapshot_talk_shapes(db_session, corpus_id, snapshot_id)
    snapshot_lemma_shift(db_session, corpus_id, snapshot_id)
    snapshot_reaction_cascades(db_session, corpus_id, snapshot_id)
    db_session.commit()
    ids = [archive.messages[str(index)].id for index in range(1, 11)]
    assert len(message_voices(db_session, corpus_id, snapshot_id, ids)) == 10
    assert len(message_frames(db_session, corpus_id, snapshot_id, ids)) == 10
    assert len(reply_opportunities(db_session, corpus_id, snapshot_id, ids)) == 10
    assert len(cascades(db_session, corpus_id, snapshot_id, ids)) == 10


def test_reactions_cascades_reexport_is_frozen_seam() -> None:
    assert reaction_cascades is cascades


def test_unpinned_later_revision_is_not_reaction_then_edit(db_session: Session) -> None:
    start = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    archive = build_tone_archive(
        db_session,
        rows=[
            {"sender": "Аня", "text": "Стенд готов.", "external_id": "1", "sent_at": start},
            {
                "sender": "Борис",
                "text": "Вижу.",
                "external_id": "2",
                "sent_at": start + timedelta(minutes=2),
            },
        ],
    )
    target = archive.messages["1"]
    revision = archive.revisions["1"]
    db_session.add(
        SnapshotMessageReactor(
            snapshot_id=archive.snapshot.id,
            message_id=target.id,
            reaction_key="👍",
            reactor_external_id="user-0",
            participant_id=archive.participants["Борис"].id,
            reacted_at=start + timedelta(minutes=1),
            source="export",
            corpus_id=archive.corpus.id,
            revision_id=revision.id,
            names_listed=1,
            names_total=1,
        )
    )
    db_session.add(
        MessageRevision(
            message_id=target.id,
            revision_number=2,
            text="Стенд готов, поздняя правка.",
            text_hash=text_hash("Стенд готов, поздняя правка."),
            language="ru",
            edited_at=start + timedelta(minutes=4),
            revision_kind="edit",
        )
    )
    db_session.commit()
    payload = cascades(
        db_session, archive.corpus.id, archive.snapshot.id, [target.id]
    )
    assert payload[target.id]["reaction_then_edit"] is False


def test_untimed_named_reactors_are_not_a_cascade(db_session: Session) -> None:
    start = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    archive = build_tone_archive(
        db_session,
        rows=[{"sender": "Аня", "text": "Стенд готов.", "external_id": "1", "sent_at": start}],
    )
    target = archive.messages["1"]
    revision = archive.revisions["1"]
    for index, name in enumerate(("Аня", "Борис", "Вера")):
        db_session.add(
            SnapshotMessageReactor(
                snapshot_id=archive.snapshot.id,
                message_id=target.id,
                reaction_key="👍",
                reactor_external_id=f"user-{index}",
                participant_id=archive.participants[name].id,
                reacted_at=None,
                source="export",
                corpus_id=archive.corpus.id,
                revision_id=revision.id,
                names_listed=3,
                names_total=3,
            )
        )
    db_session.commit()
    payload = cascades(
        db_session, archive.corpus.id, archive.snapshot.id, [target.id]
    )
    assert payload[target.id]["named_reactions"] == 3
    assert payload[target.id]["cascade"] is False


def test_three_am_gap_inside_one_talk_is_not_chill(db_session: Session) -> None:
    day = datetime(2024, 3, 1, 14, 0, tzinfo=UTC)
    night = datetime(2024, 3, 2, 3, 0, tzinfo=UTC)
    rows = []
    people = ("Аня", "Борис", "Вера")
    for index in range(9):
        rows.append(
            {
                "sender": people[index % 3],
                "text": f"Дневная реплика {index}.",
                "external_id": f"d{index}",
                "sent_at": day + timedelta(minutes=index),
            }
        )
    rows.extend(
        [
            {
                "sender": "Аня",
                "text": "Ночная реплика Ани.",
                "external_id": "n1",
                "sent_at": night,
            },
            {
                "sender": "Борис",
                "text": "Ночная реплика Бориса.",
                "external_id": "n2",
                "sent_at": night + timedelta(minutes=2),
            },
            {
                "sender": "Вера",
                "text": "Ночная реплика Веры.",
                "external_id": "n3",
                "sent_at": night + timedelta(minutes=4),
            },
            {
                "sender": "Аня",
                "text": "Пауза после Веры.",
                "external_id": "n4",
                "sent_at": night + timedelta(minutes=6),
            },
            {
                "sender": "Борис",
                "text": "Ответ через восемь минут.",
                "external_id": "n5",
                "sent_at": night + timedelta(minutes=6, seconds=480),
            },
        ]
    )
    archive = build_tone_archive(db_session, rows=rows)
    snapshot_reply_opportunities(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    payload = reply_opportunities(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        [archive.messages["n4"].id],
    )[archive.messages["n4"].id]
    assert payload["gap_seconds"] == 480
    assert payload["censored"] is False
    assert payload["audience"] >= 3
    assert payload["chill_candidate"] is False


def test_empty_uptake_label_is_not_owner_collision(db_session: Session) -> None:
    start = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    archive = build_tone_archive(
        db_session,
        rows=[
            {
                "sender": "Аня",
                "text": "Ахаха, стенд опять гениален.",
                "external_id": "1",
                "sent_at": start,
            },
            {
                "sender": "Борис",
                "text": "В смысле? стенд гениален?",
                "external_id": "2",
                "sent_at": start + timedelta(minutes=1),
            },
        ],
    )
    _annotate(
        db_session,
        archive.snapshot.id,
        archive.messages["1"].id,
        "tone_key",
        {"label": "в шутку"},
    )
    _annotate(
        db_session,
        archive.snapshot.id,
        archive.messages["2"].id,
        "tone_key",
        {"label": ""},
    )
    snapshot_irony_pairs(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    from sqlalchemy import select

    from prometheus_observatory.models_tone import SnapshotIronyPair

    pair = db_session.scalar(
        select(SnapshotIronyPair).where(
            SnapshotIronyPair.snapshot_id == archive.snapshot.id,
            SnapshotIronyPair.message_id == archive.messages["1"].id,
        )
    )
    assert pair is not None
    assert pair.candidate is True
    assert pair.owner_collision is not True


def test_kak_question_is_not_technical_frame(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        rows=[{"sender": "Аня", "text": "Как стенд сегодня?", "external_id": "1"}],
    )
    snapshot_frame_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    frames = message_frames(
        db_session, archive.corpus.id, archive.snapshot.id, [archive.messages["1"].id]
    )
    assert frames[archive.messages["1"].id][0]["frame_code"] != "technical"


def test_lemma_shift_leaves_encoder_apd_prt_unset(db_session: Session) -> None:
    start_a = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    start_b = datetime(2024, 9, 1, 12, 0, tzinfo=UTC)
    rows = []
    for index in range(45):
        rows.append(
            {
                "sender": "Аня" if index % 2 == 0 else "Борис",
                "text": f"ёлка рядом со снегом номер {index}",
                "external_id": f"a{index}",
                "sent_at": start_a + timedelta(days=index % 10, minutes=index),
            }
        )
    for index in range(45):
        rows.append(
            {
                "sender": "Аня" if index % 2 == 0 else "Борис",
                "text": f"ёлка рядом с морем номер {index}",
                "external_id": f"b{index}",
                "sent_at": start_b + timedelta(days=index % 10, minutes=index),
            }
        )
    archive = build_tone_archive(db_session, rows=rows)
    snapshot_lemma_shift(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        period_a="2024H1",
        period_b="2024H2",
    )
    db_session.commit()
    from sqlalchemy import select

    from prometheus_observatory.models_tone import SnapshotLemmaShift

    stored = list(
        db_session.scalars(
            select(SnapshotLemmaShift).where(
                SnapshotLemmaShift.snapshot_id == archive.snapshot.id
            )
        )
    )
    assert stored
    assert all(row.apd is None and row.prt is None for row in stored)


def test_cox_fit_runs_at_floor() -> None:
    import numpy as np

    rng = np.random.default_rng(1)
    n = 400
    covariates = rng.normal(size=(n, 3))
    times = rng.uniform(1.0, 50.0, size=n)
    events = (rng.random(n) > 0.2).astype(float)
    beta = fit_cox(times, events, covariates)
    assert beta is not None
    assert beta.shape == (3,)
    assert np.all(np.isfinite(beta))


def test_negated_support_is_not_weak_pos(db_session: Session) -> None:
    start = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)
    archive = build_tone_archive(
        db_session,
        chat_id="chat-neg-support",
        rows=[
            {
                "sender": "Борис",
                "text": "Стенд готов.",
                "external_id": "1",
                "sent_at": start,
            },
            {
                "sender": "Аня",
                "text": "Не поддерживаю этот срок.",
                "external_id": "2",
                "reply_to": "1",
                "sent_at": start + timedelta(minutes=1),
            },
        ],
    )
    signs = pair_signs(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        archive.participants["Аня"].id,
        archive.participants["Борис"].id,
    )
    assert signs["weak_pos"] == 0


def test_act_negation_respects_clause_breaks_and_ne_tolko() -> None:
    assert "thanks" in detect_cues("не только, спасибо").names
    assert _weak_polarity("Не только согласен.") == "weak_pos"
    mixed = detect_cues("Не поддерживаю, спасибо что сказал.").names
    assert "support" not in mixed
    assert "thanks" in mixed
    assert "thanks" not in detect_cues("Не спасибо.").names
    assert "support" not in detect_cues("Не поддерживаю.").names
    assert "sorry" not in detect_cues("Не извини.").names
    assert "support" not in detect_cues("Совсем не поддерживаю.").names
    assert _weak_polarity("Не поддерживаю.") != "weak_pos"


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


def test_pair_signs_batch_parity_and_constant_queries(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Аня", "Борис", "Вера"),
        chat_id="stance-batch",
        rows=[
            {
                "sender": "Аня",
                "text": "Срок длинный.",
                "external_id": "1",
                "sent_at": datetime(2024, 5, 1, 12, 0, tzinfo=UTC),
            },
            {
                "sender": "Борис",
                "text": "Не согласен с этим сроком.",
                "external_id": "2",
                "reply_to": "1",
                "sent_at": datetime(2024, 5, 1, 12, 1, tzinfo=UTC),
            },
            {
                "sender": None,
                "text": "Реплика без автора.",
                "external_id": "3",
                "reply_to": "2",
                "sent_at": datetime(2024, 5, 1, 12, 2, tzinfo=UTC),
            },
            {
                "sender": "Вера",
                "text": "Согласен, стенд получился хорошо.",
                "external_id": "4",
                "reply_to": "2",
                "sent_at": datetime(2024, 5, 1, 12, 3, tzinfo=UTC),
            },
            {
                "sender": "Аня",
                "text": "Стенд получился хорошо.",
                "external_id": "5",
                "reply_to": "4",
                "sent_at": datetime(2024, 5, 1, 12, 4, tzinfo=UTC),
            },
        ],
    )
    db_session.commit()
    people = [
        archive.participants["Аня"].id,
        archive.participants["Борис"].id,
        archive.participants["Вера"].id,
    ]
    standalone = {
        (src, dst): pair_signs(db_session, archive.corpus.id, archive.snapshot.id, src, dst)
        for src in people
        for dst in people
        if src != dst
    }
    context = build_stance_snapshot_context(
        db_session, archive.corpus.id, archive.snapshot.id
    )
    batched = pair_signs_batch(
        db_session, archive.corpus.id, archive.snapshot.id, context=context
    )
    for src in people:
        for dst in people:
            if src == dst:
                continue
            expected = standalone[(src, dst)]
            got = pair_signs(
                db_session,
                archive.corpus.id,
                archive.snapshot.id,
                src,
                dst,
                context=context,
            )
            assert got == expected
            assert batched[(src, dst)] == expected
            assert set(got) == {
                "hard_pos",
                "hard_neg",
                "weak_pos",
                "weak_neg",
                "unresolved",
                "state",
            }

    def _all_pairs():
        ctx = build_stance_snapshot_context(
            db_session, archive.corpus.id, archive.snapshot.id
        )
        return pair_signs_batch(
            db_session, archive.corpus.id, archive.snapshot.id, context=ctx
        )

    _payload, queries = _count_sql(db_session, _all_pairs)
    assert queries <= 20, f"all-pairs pair_signs issued {queries} SQL queries"


def test_talk_chill_uses_last_two_interpolated_bins() -> None:
    from prometheus_observatory.tone.shapes import _turn_bin

    assert _turn_bin(0, 16) < 6
    assert _turn_bin(15, 16) >= 6
    assert _turn_bin(13, 16) >= 6
    assert _turn_bin(10, 16) < 6
