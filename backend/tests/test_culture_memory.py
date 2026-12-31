"""Invented culture-memory archive. No private export text."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session
from tone_archive import build_tone_archive

from prometheus_observatory.culture.lineages import compute_phrase_lineages, scan_snapshot_rows
from prometheus_observatory.culture.lore import compute_lore_moments
from prometheus_observatory.culture.norms_its import (
    compute_its_for_event,
    fit_segmented_its,
    newey_west_se,
)
from prometheus_observatory.culture.service import (
    CultureNotFoundError,
    list_lore_moments,
    list_norm_events,
    list_phrase_lineages,
    run_culture_memory,
)
from prometheus_observatory.models import (
    Corpus,
    CorpusSnapshot,
    PersonProfileSettings,
    SnapshotMessageObservation,
    new_id,
    now_utc,
)
from prometheus_observatory.snapshot_facts import _as_utc
from prometheus_observatory.text import text_hash

PEOPLE = ("Аня", "Борис", "Вера", "Глеб")
PHRASE = "синий кактус на полке"


def _when(day: int, minute: int = 0) -> datetime:
    return datetime(2024, 1, 1, 12, 0, tzinfo=UTC) + timedelta(days=day, minutes=minute)


def _lineage_rows() -> list[dict]:
    rows: list[dict] = []
    speakers = ("Аня", "Борис", "Вера")
    msg = 1
    for day, speaker in (
        (0, "Аня"),
        (2, "Борис"),
        (4, "Вера"),
        (8, "Аня"),
        (12, "Борис"),
        (20, "Вера"),
        (28, "Аня"),
    ):
        rows.append(
            {
                "sender": speaker,
                "text": f"{speaker} снова говорит: {PHRASE}",
                "external_id": str(msg),
                "sent_at": _when(day, speakers.index(speaker)),
            }
        )
        msg += 1
        rows.append(
            {
                "sender": speakers[(speakers.index(speaker) + 1) % 3],
                "text": "обычная реплика про стенд",
                "external_id": str(msg),
                "sent_at": _when(day, 20),
            }
        )
        msg += 1
    rows.append(
        {
            "sender": None,
            "text": f"без автора тоже пишет {PHRASE}",
            "external_id": str(msg),
            "sent_at": _when(30),
        }
    )
    msg += 1
    rows.append(
        {
            "sender": "Глеб",
            "text": f"Глеб повторяет {PHRASE}",
            "external_id": str(msg),
            "sent_at": _when(32),
        }
    )
    msg += 1
    rows.append(
        {
            "sender": "Аня",
            "text": "ёлка и елка остаются разными словами рядом с кактусом",
            "external_id": str(msg),
            "sent_at": _when(33),
        }
    )
    msg += 1
    rows.append(
        {
            "sender": "Борис",
            "text": PHRASE,
            "external_id": str(msg),
            "sent_at": _when(34),
            "raw_metadata": {"forwarded_from": "канал"},
        }
    )
    return rows


def _lore_rows() -> list[dict]:
    rows = [
        {
            "sender": "Аня",
            "text": "фиолетовый дирижабль сел на крышу клуба",
            "external_id": "1",
            "sent_at": _when(0),
        },
        {
            "sender": "Борис",
            "text": "вот это да",
            "external_id": "2",
            "reply_to": "1",
            "sent_at": _when(0, 2),
        },
        {
            "sender": "Вера",
            "text": "помню этот дирижабль",
            "external_id": "3",
            "reply_to": "1",
            "sent_at": _when(0, 3),
        },
    ]
    later = (
        (35, "Борис", "4", "а помнишь, как фиолетовый дирижабль сел на крышу клуба", "1"),
        (36, "Вера", "5", "фиолетовый дирижабль сел на крышу клуба", "1"),
        (70, "Глеб", "6", "как тогда, фиолетовый дирижабль сел на крышу клуба", None),
        (71, "Борис", "7", "помните фиолетовый дирижабль", None),
    )
    for day, sender, ext, text, reply in later:
        item = {
            "sender": sender,
            "text": text,
            "external_id": ext,
            "sent_at": _when(day),
        }
        if reply:
            item["reply_to"] = reply
        rows.append(item)
    rows.append(
        {
            "sender": "Вера",
            "text": "помнишь?",
            "external_id": "8",
            "sent_at": _when(72),
        }
    )
    for day in range(1, 20):
        rows.append(
            {
                "sender": PEOPLE[day % 4],
                "text": f"будничная реплика номер {day}",
                "external_id": str(20 + day),
                "sent_at": _when(day, 40),
            }
        )
    return rows


def _its_rows(*, step: bool) -> list[dict]:
    rows: list[dict] = []
    msg = 1
    speakers = ("Аня", "Борис", "Вера")
    t0 = 28
    for day in range(56):
        for index, speaker in enumerate(speakers):
            post = day >= t0
            hit = (index == 0 and day % 5 == 0) if not step else (
                (index == 0 and day % 5 == 0) if not post else True
            )
            if day == t0:
                texts = (
                    "так нельзя и так не делают",
                    "у нас так не принято, правила чата",
                    "это оффтоп, вернись к теме",
                )
                text = texts[index]
            elif hit:
                text = "так нельзя, правила чата"
            else:
                text = f"обычный день {day} реплика {index}"
            rows.append(
                {
                    "sender": speaker,
                    "text": text,
                    "external_id": str(msg),
                    "sent_at": _when(day, index),
                }
            )
            msg += 1
        rows.append(
            {
                "sender": None,
                "text": "реплика без автора",
                "external_id": str(msg),
                "sent_at": _when(day, 10),
            }
        )
        msg += 1
    return rows


def _set_profile_off(session: Session, corpus_id: str, participant_id: str) -> None:
    session.add(
        PersonProfileSettings(
            corpus_id=corpus_id,
            participant_id=participant_id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=now_utc(),
        )
    )
    session.commit()


def test_phrase_lineage_origin_adoption_and_lifecycle(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session, people=PEOPLE, rows=_lineage_rows(), chat_id="culture-lineage"
    )
    cards = compute_phrase_lineages(db_session, archive.corpus.id, archive.snapshot.id)
    match = next(
        card
        for card in cards
        if "кактус" in card["phrase_key"] or "синий" in card["phrase_key"]
    )
    origin = archive.messages["1"]
    assert match["origin_message_id"] == origin.id
    assert match["origin_participant_id"] == archive.participants["Аня"].id
    assert match["origin_span_end"] > match["origin_span_start"]
    evidence = match["evidence"]
    assert evidence["uses"] >= 4
    assert evidence["adopter_count"] >= 2
    assert archive.participants["Аня"].id in evidence["adopters"]
    assert evidence["talks"] >= 2
    assert evidence["cross_talk_spread"] >= 1
    assert evidence["lifespan_days"] >= 20
    assert match["state_lifecycle"] in {"emerging", "established", "fading", "revived"}
    assert evidence["spans"]
    assert all("message_id" in span and "revision_id" in span for span in evidence["spans"])
    yo = [card["phrase_key"] for card in cards]
    assert not any("елка" in key and "ёлка" in key for key in yo)
    revision = archive.revisions["1"]
    start = match["origin_span_start"]
    end = match["origin_span_end"]
    assert revision.text[start:end]
    assert "кактус" in revision.text[start:end] or "синий" in revision.text[start:end]


def test_forward_is_not_phrase_origin(db_session: Session) -> None:
    rows = [
        {
            "sender": "Аня",
            "text": PHRASE,
            "external_id": "1",
            "sent_at": _when(0),
            "raw_metadata": {"forwarded_from": "канал"},
        }
    ]
    rows.extend(_lineage_rows()[2:])
    archive = build_tone_archive(
        db_session, people=PEOPLE, rows=rows, chat_id="culture-forward"
    )
    cards = compute_phrase_lineages(db_session, archive.corpus.id, archive.snapshot.id)
    match = next(card for card in cards if "кактус" in card["phrase_key"])
    assert match["origin_message_id"] != archive.messages["1"].id


def test_unresolved_and_profile_off_hide_person_origin(db_session: Session) -> None:
    rows = _lineage_rows()
    rows[0]["sender"] = None
    archive = build_tone_archive(
        db_session, people=PEOPLE, rows=rows, chat_id="culture-null-origin"
    )
    cards = compute_phrase_lineages(db_session, archive.corpus.id, archive.snapshot.id)
    match = next(card for card in cards if "кактус" in card["phrase_key"])
    assert match["origin_participant_id"] is None
    assert match["evidence"]["unresolved_uses"] >= 1
    assert None not in match["evidence"]["adopters"]

    archive2 = build_tone_archive(
        db_session, people=PEOPLE, rows=_lineage_rows(), chat_id="culture-off-origin"
    )
    _set_profile_off(db_session, archive2.corpus.id, archive2.participants["Аня"].id)
    run_culture_memory(db_session, archive2.corpus.id, archive2.snapshot.id)
    db_session.commit()
    listed = list_phrase_lineages(db_session, archive2.corpus.id, archive2.snapshot.id)
    match2 = next(card for card in listed if "кактус" in card["phrase_key"])
    assert match2["origin_participant_id"] is None
    assert archive2.participants["Аня"].id not in match2["evidence"]["adopters"]
    assert match2["evidence"]["uses"] >= 4


def test_lore_moment_backreferences_across_talks(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session, people=PEOPLE, rows=_lore_rows(), chat_id="culture-lore"
    )
    origin = archive.messages["1"]
    db_session.add(
        SnapshotMessageObservation(
            snapshot_id=archive.snapshot.id,
            message_id=origin.id,
            revision_id=archive.revisions["1"].id,
            reactions=[{"emoji": "👍", "count": 3}],
            reactions_hash=text_hash("lore-react"),
        )
    )
    db_session.commit()
    cards = compute_lore_moments(db_session, archive.corpus.id, archive.snapshot.id)
    match = next(card for card in cards if card["message_id"] == origin.id)
    assert match["lore_score"] >= 6
    assert match["backref_count"] >= 2
    assert match["evidence"]["backref_months"] >= 2
    assert match["evidence"]["backref_talks"] >= 2
    assert match["revision_id"] == archive.revisions["1"].id
    blob = json.dumps(match, ensure_ascii=False)
    assert "Аня" not in blob
    assert archive.participants["Аня"].id not in blob


def test_segmented_its_recovers_level_shift_and_hac(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session, people=PEOPLE, rows=_its_rows(step=True), chat_id="culture-its-step"
    )
    run_culture_memory(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    events = list_norm_events(db_session, archive.corpus.id, archive.snapshot.id)
    assert events
    card = events[0]
    assert card["causal_claim"] is False
    assert card["pattern_hits"] >= 3
    assert card["speaker_count"] >= 3
    its = card["its"]
    assert its["beta_level"] is not None
    assert its["beta_level"] > 0.15
    assert its["beta_pre_slope"] is not None
    assert its["low"] is not None and its["high"] is not None
    assert its["low"] < its["beta_level"] < its["high"]
    assert its["low_slope"] is not None and its["high_slope"] is not None
    assert its["missingness"]["unresolved_messages"] >= 1
    assert its["missingness"]["empty_days"] >= 0
    assert its["placebo_p"] is not None
    assert its["kitagawa_within"] is not None
    assert its["kitagawa_mix"] is not None
    assert its["manski_low"] is not None and its["manski_high"] is not None
    rows = scan_snapshot_rows(db_session, archive.corpus.id, archive.snapshot.id)
    payload = compute_its_for_event(
        rows,
        {
            "t0_day": card["t0_day"],
            "behaviour_key": card["behaviour_key"],
        },
    )
    assert payload["se_level"] is not None and payload["se_level"] > 0
    assert payload["hac_lag"] == 2
    assert payload["causal_claim"] is False


def test_null_archive_placebo_does_not_false_positive(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session, people=PEOPLE, rows=_its_rows(step=False), chat_id="culture-its-null"
    )
    run_culture_memory(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    events = list_norm_events(db_session, archive.corpus.id, archive.snapshot.id)
    assert events
    its = events[0]["its"]
    assert its["placebo_p"] is None or its["placebo_p"] > 0.05
    if its["beta_level"] is not None:
        assert abs(its["beta_level"]) < 0.25


def test_hac_standard_errors_are_finite() -> None:
    n = 40
    t = np.arange(n, dtype=float)
    weekday = (t % 7).astype(int)
    y = 0.1 + 0.002 * t
    y[20:] += 0.4
    fit = fit_segmented_its(y, t, weekday, 20)
    assert fit["ok"] is True
    assert fit["se_level"] is not None and np.isfinite(fit["se_level"])
    x = np.column_stack([np.ones(n), t, (t >= 20).astype(float), np.maximum(t - 20, 0.0)])
    beta = np.linalg.lstsq(x, y, rcond=None)[0]
    resid = y - x @ beta
    se1 = newey_west_se(x, resid, 1)
    se2 = newey_west_se(x, resid, 2)
    assert np.all(np.isfinite(se1)) and np.all(np.isfinite(se2))


def test_cross_corpus_isolation_and_missing_snapshot(db_session: Session) -> None:
    first = build_tone_archive(
        db_session, people=PEOPLE, rows=_lineage_rows(), chat_id="culture-iso-a"
    )
    second = build_tone_archive(
        db_session, people=PEOPLE, rows=_lineage_rows(), chat_id="culture-iso-b"
    )
    run_culture_memory(db_session, first.corpus.id, first.snapshot.id)
    db_session.commit()
    listed = list_phrase_lineages(db_session, first.corpus.id, first.snapshot.id)
    assert listed
    try:
        list_phrase_lineages(db_session, second.corpus.id, first.snapshot.id)
        raise AssertionError("foreign snapshot must 404")
    except CultureNotFoundError:
        pass
    empty = list_phrase_lineages(db_session, second.corpus.id, second.snapshot.id)
    assert empty == []
    try:
        list_lore_moments(db_session, first.corpus.id, second.snapshot.id)
        raise AssertionError("foreign snapshot must 404")
    except CultureNotFoundError:
        pass


def test_as_utc_accepts_naive_sqlite_timestamps(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session, people=PEOPLE, rows=_lineage_rows(), chat_id="culture-utc"
    )
    message = archive.messages["1"]
    naive = datetime(2024, 1, 1, 12, 0)
    rows = scan_snapshot_rows(db_session, archive.corpus.id, archive.snapshot.id)
    scanned = next(row for row in rows if row.message_id == message.id)
    assert scanned.sent_at.tzinfo is not None
    coerced = _as_utc(naive)
    assert coerced.tzinfo is not None
    assert coerced == scanned.sent_at
    cards = compute_phrase_lineages(db_session, archive.corpus.id, archive.snapshot.id)
    assert cards


def test_pythonhashseed_lineage_digest_is_stable(db_session: Session, tmp_path: Path) -> None:
    archive = build_tone_archive(
        db_session, people=PEOPLE, rows=_lineage_rows(), chat_id="culture-hash"
    )
    run_culture_memory(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    listed = list_phrase_lineages(db_session, archive.corpus.id, archive.snapshot.id)
    payload = [
        {
            "phrase_key": item["phrase_key"],
            "origin_message_id": item["origin_message_id"],
            "adopters": item["evidence"]["adopters"],
            "lifecycle": item["state_lifecycle"],
        }
        for item in listed
    ]
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    script = tmp_path / "digest.py"
    db_path = db_session.get_bind().url.database
    script.write_text(
        "\n".join(
            [
                "import hashlib, json",
                "from sqlalchemy.orm import sessionmaker",
                "from prometheus_observatory.database import create_configured_engine",
                "from prometheus_observatory.culture.service import list_phrase_lineages",
                f"engine = create_configured_engine('sqlite:///{db_path}')",
                "session = sessionmaker(bind=engine, expire_on_commit=False)()",
                "rows = list_phrase_lineages(",
                f"    session, '{archive.corpus.id}', '{archive.snapshot.id}'",
                ")",
                "payload = [",
                "    {",
                "        'phrase_key': i['phrase_key'],",
                "        'origin_message_id': i['origin_message_id'],",
                "        'adopters': i['evidence']['adopters'],",
                "        'lifecycle': i['state_lifecycle'],",
                "    }",
                "    for i in rows",
                "]",
                "blob = json.dumps(payload, sort_keys=True, ensure_ascii=False)",
                "print(hashlib.sha256(blob.encode()).hexdigest())",
            ]
        ),
        encoding="utf-8",
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONHASHSEED"] = "1"
    first = subprocess.check_output([sys.executable, str(script)], env=env, text=True).strip()
    env["PYTHONHASHSEED"] = "2"
    second = subprocess.check_output([sys.executable, str(script)], env=env, text=True).strip()
    assert first == second == digest


def test_lore_does_not_attribute_unresolved_or_profile_off(db_session: Session) -> None:
    rows = _lore_rows()
    rows[0]["sender"] = None
    archive = build_tone_archive(
        db_session, people=PEOPLE, rows=rows, chat_id="culture-lore-null"
    )
    cards = compute_lore_moments(db_session, archive.corpus.id, archive.snapshot.id)
    assert cards
    blob = json.dumps(cards, ensure_ascii=False)
    assert "origin_participant_id" not in blob
    assert archive.participants["Борис"].id not in blob
    origin = next(card for card in cards if card["message_id"] == archive.messages["1"].id)
    assert origin["evidence"]["origin"]["span_end"] > origin["evidence"]["origin"]["span_start"]


def test_run_is_idempotent_and_scoped(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session, people=PEOPLE, rows=_lineage_rows(), chat_id="culture-rerun"
    )
    first = run_culture_memory(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    second = run_culture_memory(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    assert first["lineage_count"] == second["lineage_count"]
    listed = list_phrase_lineages(db_session, archive.corpus.id, archive.snapshot.id)
    assert len(listed) == first["lineage_count"]
    foreign = Corpus(name="чужой", language="ru")
    db_session.add(foreign)
    db_session.flush()
    snap = CorpusSnapshot(
        corpus_id=foreign.id,
        source_hash="c" * 64,
        manifest_hash="d" * 64,
        message_count=0,
        label="empty",
    )
    db_session.add(snap)
    db_session.commit()
    assert list_phrase_lineages(db_session, foreign.id, snap.id) == []
    leftover = db_session.scalars(
        select(PersonProfileSettings).where(PersonProfileSettings.corpus_id == archive.corpus.id)
    )
    assert list(leftover) == []
    assert new_id()


def _repeat_phrase_rows(phrase: str, chat_prefix: str) -> list[dict]:
    rows: list[dict] = []
    speakers = ("Аня", "Борис", "Вера")
    msg = 1
    for day, speaker in ((0, "Аня"), (2, "Борис"), (4, "Вера"), (8, "Аня"), (12, "Борис")):
        rows.append(
            {
                "sender": speaker,
                "text": f"{speaker} пишет {phrase}",
                "external_id": str(msg),
                "sent_at": _when(day, speakers.index(speaker)),
            }
        )
        msg += 1
        rows.append(
            {
                "sender": speakers[(speakers.index(speaker) + 1) % 3],
                "text": f"{chat_prefix} будни {day}",
                "external_id": str(msg),
                "sent_at": _when(day, 30),
            }
        )
        msg += 1
    return rows


def test_yo_and_ye_phrase_keys_stay_distinct(db_session: Session) -> None:
    rows = _repeat_phrase_rows("елка стоит у окна", "е")
    extra = _repeat_phrase_rows("ёлка стоит у окна", "ё")
    for index, row in enumerate(extra, start=100):
        row["external_id"] = str(index)
        row["sent_at"] = row["sent_at"] + timedelta(hours=6)
    archive = build_tone_archive(
        db_session, people=PEOPLE, rows=rows + extra, chat_id="culture-yo"
    )
    cards = compute_phrase_lineages(db_session, archive.corpus.id, archive.snapshot.id)
    keys = [card["phrase_key"] for card in cards]
    variants = [key for card in cards for key in card["variant_keys"]]
    joined = keys + variants
    assert any("елка" in key for key in joined)
    assert any("ёлка" in key for key in joined)
    assert not any("елка" in key and "ёлка" in key for key in joined)
    ye_cards = [card for card in cards if any("елка" in key for key in card["variant_keys"])]
    yo_cards = [card for card in cards if any("ёлка" in key for key in card["variant_keys"])]
    assert ye_cards and yo_cards
    assert {card["phrase_key"] for card in ye_cards}.isdisjoint(
        {card["phrase_key"] for card in yo_cards}
    )
    assert any(
        "елка стоить" in card["variant_keys"] or card["phrase_key"] == "елка стоить"
        for card in ye_cards
    )
    assert any(
        "ёлка стоить" in card["variant_keys"] or card["phrase_key"] == "ёлка стоить"
        for card in yo_cards
    )


def test_capitalized_ye_and_yo_phrase_keys_stay_distinct(db_session: Session) -> None:
    rows = _repeat_phrase_rows("Елка стоит у окна", "Е")
    extra = _repeat_phrase_rows("ёлка стоит у окна", "ё")
    for index, row in enumerate(extra, start=100):
        row["external_id"] = str(index)
        row["sent_at"] = row["sent_at"] + timedelta(hours=6)
    archive = build_tone_archive(
        db_session, people=PEOPLE, rows=rows + extra, chat_id="culture-yo-cap"
    )
    cards = compute_phrase_lineages(db_session, archive.corpus.id, archive.snapshot.id)
    ye_cards = [
        card
        for card in cards
        if any("елка" in key.casefold() for key in card["variant_keys"])
    ]
    yo_cards = [
        card
        for card in cards
        if any("ёлка" in key.casefold() for key in card["variant_keys"])
    ]
    assert ye_cards and yo_cards
    assert {card["phrase_key"] for card in ye_cards}.isdisjoint(
        {card["phrase_key"] for card in yo_cards}
    )
    mixed = [
        card
        for card in cards
        if any("елка" in key.casefold() for key in card["variant_keys"])
        and any("ёлка" in key.casefold() for key in card["variant_keys"])
    ]
    assert mixed == []
    assert any(
        any(key.casefold() in {"елка стоить", "елка стоить у"} for key in card["variant_keys"])
        or card["phrase_key"].casefold() == "елка стоить"
        for card in ye_cards
    )
    assert any(
        any(key.casefold() in {"ёлка стоить", "ёлка стоить у"} for key in card["variant_keys"])
        or card["phrase_key"].casefold() == "ёлка стоить"
        for card in yo_cards
    )


def test_unrelated_diminutives_do_not_union(db_session: Session) -> None:
    rows = _repeat_phrase_rows("синий кактус", "кактус")
    extra = _repeat_phrase_rows("тихий домик", "домик")
    for index, row in enumerate(extra, start=100):
        row["external_id"] = str(index)
        row["sent_at"] = row["sent_at"] + timedelta(hours=5)
    archive = build_tone_archive(
        db_session, people=PEOPLE, rows=rows + extra, chat_id="culture-dimin"
    )
    cards = compute_phrase_lineages(db_session, archive.corpus.id, archive.snapshot.id)
    cactus = next(card for card in cards if "кактус" in card["phrase_key"])
    house = next(card for card in cards if "домик" in card["phrase_key"])
    assert cactus["phrase_key"] != house["phrase_key"]
    assert "домик" not in " ".join(cactus["variant_keys"])
    assert "кактус" not in " ".join(house["variant_keys"])


def test_leading_space_spans_map_to_revision_text(db_session: Session) -> None:
    rows = _lineage_rows()
    rows[0]["text"] = f"  {PHRASE}"
    archive = build_tone_archive(
        db_session, people=PEOPLE, rows=rows, chat_id="culture-span"
    )
    cards = compute_phrase_lineages(db_session, archive.corpus.id, archive.snapshot.id)
    match = next(
        card
        for card in cards
        if card["origin_message_id"] == archive.messages["1"].id and "кактус" in card["phrase_key"]
    )
    revision = archive.revisions["1"]
    start = match["origin_span_start"]
    end = match["origin_span_end"]
    assert revision.text.startswith("  ")
    assert start >= 2
    assert "синий" in revision.text[start:end] or "кактус" in revision.text[start:end]
    assert revision.text[start:end] != revision.text[0 : end - start]


def test_purged_and_missing_adopters_are_stripped(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session, people=PEOPLE, rows=_lineage_rows(), chat_id="culture-purge"
    )
    run_culture_memory(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    from prometheus_observatory.models import CulturePhraseLineage

    row = db_session.scalars(select(CulturePhraseLineage)).first()
    assert row is not None
    evidence = dict(row.evidence or {})
    adopters = list(evidence.get("adopters") or [])
    adopters.append("missing-adopter-id")
    evidence["adopters"] = adopters
    row.evidence = evidence
    db_session.commit()
    listed = list_phrase_lineages(db_session, archive.corpus.id, archive.snapshot.id)
    match = next(card for card in listed if "кактус" in card["phrase_key"])
    assert "missing-adopter-id" not in match["evidence"]["adopters"]
    boris = archive.participants["Борис"].id
    assert boris in match["evidence"]["adopters"]


def test_empty_and_unresolved_days_are_not_zero_imputed() -> None:
    from prometheus_observatory.culture.lineages import CultureRow
    from prometheus_observatory.culture.norms_its import _daily_series

    def row(day: int, sender: str | None, text: str, ext: str) -> CultureRow:
        moment = _when(day)
        return CultureRow(
            message_id=ext,
            revision_id=ext,
            conversation_id="c",
            external_id=ext,
            sender_id=sender,
            sent_at=moment,
            reply_to_external_id=None,
            body=text,
            own=text,
            lemmas=tuple(text.split()),
            spans=(),
            forwarded=False,
            activity_day=moment.date().toordinal(),
            talk_id="t",
            profile_off=False,
        )

    base = datetime(2024, 1, 1, 12, 0, tzinfo=UTC).date().toordinal()
    rows = [
        row(0, "p1", "так нельзя", "1"),
        row(2, None, "без автора", "2"),
        row(3, "p1", "обычная реплика", "3"),
    ]
    y, _t, _w, kept, missing = _daily_series(rows, "tak_ne_delayut")
    assert missing["empty_days"] >= 1
    assert missing["unresolved_only_days"] >= 1
    assert 0.0 not in set(y.tolist()) or all(
        day != base + 1 and day != base + 2 for day in kept
    )
    assert base + 1 not in kept
    assert base + 2 not in kept
    assert list(y) == [1.0, 0.0]


def test_hac_sandwich_matches_independent_recomputation() -> None:
    n = 40
    t = np.arange(n, dtype=float)
    weekday = (t % 7).astype(int)
    y = 0.1 + 0.002 * t
    y[20:] += 0.4
    fit = fit_segmented_its(y, t, weekday, 20)
    assert fit["ok"] is True
    x = fit["design"]
    resid = fit["resid"]
    se = newey_west_se(x, resid, 2)
    k = x.shape[1]
    xtx_inv = np.linalg.inv(x.T @ x)
    meat = np.zeros((k, k))
    for i in range(n):
        xt = x[i][:, None]
        meat += (resid[i] ** 2) * (xt @ xt.T)
    for ell in (1, 2):
        weight = 1.0 - ell / 3.0
        gamma = np.zeros((k, k))
        for i in range(ell, n):
            xt = x[i][:, None]
            xl = x[i - ell][:, None]
            gamma += resid[i] * resid[i - ell] * (xt @ xl.T)
        meat += weight * (gamma + gamma.T)
    cov = xtx_inv @ meat @ xtx_inv
    scale = n / max(n - k, 1)
    expected = np.sqrt(np.clip(np.diag(cov) * scale, 0.0, None))
    assert np.allclose(se, expected)
    assert fit["se_level"] == max(float(newey_west_se(x, resid, lag)[2]) for lag in (1, 2))
    assert fit["low_slope"] < fit["beta_slope"] < fit["high_slope"]
    assert fit["beta_pre_slope"] is not None


def test_rank_deficient_weekday_design_is_rejected() -> None:
    n = 24
    t = np.zeros(n, dtype=float)
    weekday = np.zeros(n, dtype=int)
    y = np.linspace(0.1, 0.2, n)
    y[12:] += 0.3
    fit = fit_segmented_its(y, t, weekday, 12)
    assert fit["ok"] is False
    assert fit["state"] == "rank_deficient"
    assert fit["se_level"] is None


def test_outcome_is_specific_to_behaviour_key() -> None:
    from prometheus_observatory.culture.lineages import CultureRow
    from prometheus_observatory.culture.norms_its import _outcome

    moment = _when(0)
    row = CultureRow(
        message_id="1",
        revision_id="1",
        conversation_id="c",
        external_id="1",
        sender_id="p1",
        sent_at=moment,
        reply_to_external_id=None,
        body="это оффтоп",
        own="это оффтоп",
        lemmas=("это", "оффтоп"),
        spans=(),
        forwarded=False,
        activity_day=moment.date().toordinal(),
        talk_id="t",
        profile_off=False,
    )
    assert _outcome(row, "tak_ne_delayut") is False
    assert _outcome(row, "offtop") is True


def test_activity_day_uses_quietest_hour(db_session: Session) -> None:
    rows = _lineage_rows()
    archive = build_tone_archive(
        db_session, people=PEOPLE, rows=rows, chat_id="culture-h0"
    )
    scanned = scan_snapshot_rows(db_session, archive.corpus.id, archive.snapshot.id)
    assert scanned
    from prometheus_observatory.shared_rules.own_words import activity_day, quietest_hour

    hours = [0] * 24
    for row in scanned:
        if row.sender_id is not None:
            hours[row.sent_at.hour] += 1
    h0 = quietest_hour(hours)
    assert all(row.activity_day == activity_day(row.sent_at, h0) for row in scanned)


def _duplicate_token_spans(db_session: Session, text: str, chat_id: str) -> None:
    rows = [
        {
            "sender": "Аня",
            "text": text,
            "external_id": "1",
            "sent_at": _when(0),
        }
    ]
    archive = build_tone_archive(db_session, people=PEOPLE, rows=rows, chat_id=chat_id)
    scanned = scan_snapshot_rows(db_session, archive.corpus.id, archive.snapshot.id)
    row = next(item for item in scanned if item.message_id == archive.messages["1"].id)
    cactus = [(start, end) for start, end, lemma in row.spans if lemma == "кактус"]
    assert len(cactus) == 2
    first, second = cactus
    revision = archive.revisions["1"].text
    assert revision[first[0] : first[1]] == "кактус"
    assert revision[second[0] : second[1]] == "кактус"
    assert first != second
    assert first[0] == revision.find("кактус")
    assert second[0] == revision.find("кактус", first[1])


def test_code_span_duplicate_tokens_keep_distinct_offsets(db_session: Session) -> None:
    _duplicate_token_spans(
        db_session, "кактус `x` кактус на полке рядом", "culture-code-span"
    )


def test_url_span_duplicate_tokens_keep_distinct_offsets(db_session: Session) -> None:
    _duplicate_token_spans(
        db_session,
        "кактус https://example.test/x кактус на полке рядом",
        "culture-url-span",
    )
