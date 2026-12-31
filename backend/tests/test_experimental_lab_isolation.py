from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from prometheus_observatory.experimental_lab.gate import CONSENT_TEXT_VERSION, LabNotFoundError
from prometheus_observatory.experimental_lab.service import (
    get_clinical,
    get_lab_settings,
    run_experimental_lab,
    update_lab_settings,
)
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.models import Corpus, Participant, PersonMeasure, PersonMessageFact
from prometheus_observatory.models_profiles import LabClinicalWindow, LabMessageFact
from prometheus_observatory.models_tone import SnapshotToneFact
from prometheus_observatory.object_store import ContentAddressedStore


def _import_json(
    session: Session,
    tmp_path: Path,
    corpus: Corpus,
    messages: list[dict],
    *,
    chat_id: str,
    filename: str,
) -> str:
    store = ContentAddressedStore(tmp_path / f"store_{corpus.id}_{filename}")
    payload = {"id": chat_id, "name": corpus.name, "messages": messages}
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    result = ImportService(session).import_object(
        corpus, obj, filename, "application/json", "telegram"
    )
    session.commit()
    return result.snapshot_id


def _msg(msg_id: int, when: datetime, name: str, uid: str, text: str) -> dict:
    return {
        "id": msg_id,
        "type": "message",
        "date": when.isoformat(),
        "from": name,
        "from_id": uid,
        "text": text,
    }


def _archive(prefix: str, days: int = 6) -> list[dict]:
    base = datetime(2024, 4, 1, 11, 0, tzinfo=UTC)
    rows: list[dict] = []
    msg_id = 1
    for day in range(days):
        when = base + timedelta(days=day)
        rows.append(_msg(msg_id, when, f"{prefix}-Анна", f"{prefix}-u1", "Я думаю об этом днём."))
        msg_id += 1
        rows.append(
            _msg(msg_id, when + timedelta(minutes=3), f"{prefix}-Борис", f"{prefix}-u2", "Хорошо.")
        )
        msg_id += 1
    return rows


def _enable(session: Session, corpus_id: str) -> None:
    update_lab_settings(
        session,
        corpus_id,
        lab_enabled=True,
        consent_text_version=CONSENT_TEXT_VERSION,
        consented_at=datetime(2024, 4, 1, tzinfo=UTC),
        consent_boxes=[True, True, True, True],
        clinical_signals=True,
        cognitive_complexity=True,
        sensitivity_triggers=True,
        comparative_rankings=True,
    )
    session.commit()


def test_cross_corpus_and_snapshot_isolation(db_session: Session, tmp_path: Path) -> None:
    first = Corpus(name="Корпус А")
    second = Corpus(name="Корпус Б")
    db_session.add_all([first, second])
    db_session.commit()
    snap_a = _import_json(
        db_session, tmp_path, first, _archive("a"), chat_id="chat-a", filename="a.json"
    )
    snap_b = _import_json(
        db_session, tmp_path, second, _archive("b"), chat_id="chat-b", filename="b.json"
    )
    _enable(db_session, first.id)
    _enable(db_session, second.id)
    run_experimental_lab(db_session, first.id, snap_a)
    db_session.commit()

    facts_a = list(
        db_session.scalars(
            select(LabMessageFact).where(
                LabMessageFact.corpus_id == first.id, LabMessageFact.snapshot_id == snap_a
            )
        )
    )
    leaked = list(
        db_session.scalars(
            select(LabMessageFact).where(
                LabMessageFact.corpus_id == second.id, LabMessageFact.snapshot_id == snap_a
            )
        )
    )
    assert facts_a
    assert leaked == []

    person_a = db_session.scalar(
        select(Participant).where(
            Participant.corpus_id == first.id, Participant.display_name == "a-Анна"
        )
    )
    person_b = db_session.scalar(
        select(Participant).where(
            Participant.corpus_id == second.id, Participant.display_name == "b-Анна"
        )
    )
    assert person_a is not None and person_b is not None
    with pytest.raises(LabNotFoundError):
        get_clinical(db_session, first.id, snap_b, person_a.id)
    with pytest.raises(LabNotFoundError):
        get_clinical(db_session, second.id, snap_a, person_b.id)
    with pytest.raises(LabNotFoundError):
        get_clinical(db_session, first.id, snap_a, person_b.id)
    with pytest.raises(LabNotFoundError):
        run_experimental_lab(db_session, first.id, snap_b)
    with pytest.raises(LabNotFoundError):
        get_lab_settings(db_session, "missing-corpus")

    windows_b = list(
        db_session.scalars(
            select(LabClinicalWindow).where(LabClinicalWindow.corpus_id == second.id)
        )
    )
    assert windows_b == []


def test_lab_run_does_not_write_tone_or_core_profile_tables(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Корпус изоляции записи")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(
        db_session, tmp_path, corpus, _archive("z"), chat_id="chat-z", filename="z.json"
    )
    before_tone = db_session.scalar(select(func.count()).select_from(SnapshotToneFact)) or 0
    before_profile_facts = (
        db_session.scalar(select(func.count()).select_from(PersonMessageFact)) or 0
    )
    before_measures = db_session.scalar(select(func.count()).select_from(PersonMeasure)) or 0
    _enable(db_session, corpus.id)
    run_experimental_lab(db_session, corpus.id, snapshot_id)
    db_session.commit()
    after_tone = db_session.scalar(select(func.count()).select_from(SnapshotToneFact)) or 0
    after_profile_facts = (
        db_session.scalar(select(func.count()).select_from(PersonMessageFact)) or 0
    )
    after_measures = db_session.scalar(select(func.count()).select_from(PersonMeasure)) or 0
    assert after_tone == before_tone
    assert after_profile_facts == before_profile_facts
    assert after_measures == before_measures
    lab_facts = db_session.scalar(
        select(func.count())
        .select_from(LabMessageFact)
        .where(LabMessageFact.corpus_id == corpus.id, LabMessageFact.snapshot_id == snapshot_id)
    )
    assert lab_facts and lab_facts > 0
