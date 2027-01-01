from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.experimental_lab.gate import (
    CONSENT_TEXT_VERSION,
    LabBannedOutputError,
    LabConsentError,
    LabDisabledError,
    LabNotFoundError,
    LabSubmoduleDisabledError,
    sanitize_lab_payload,
)
from prometheus_observatory.experimental_lab.service import (
    get_clinical,
    get_cognitive,
    get_lab_settings,
    get_rankings,
    get_sensitivities,
    run_experimental_lab,
    update_lab_settings,
)
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.models import (
    Corpus,
    ExcludedPerson,
    Participant,
    ParticipantIdentity,
    PersonProfileSettings,
    new_id,
    now_utc,
)
from prometheus_observatory.models_profiles import (
    LabClinicalWindow,
    LabCognitiveIndicator,
    LabRankEstimate,
    LabSensitivityRow,
    PortraitTrial,
)
from prometheus_observatory.object_store import ContentAddressedStore


def _import_json(
    session: Session,
    tmp_path: Path,
    corpus: Corpus,
    messages: list[dict],
    *,
    chat_id: str = "lab-chat",
) -> str:
    store = ContentAddressedStore(tmp_path / f"store_{corpus.id}")
    payload = {"id": chat_id, "name": "Лаборатория", "messages": messages}
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    result = ImportService(session).import_object(
        corpus, obj, "export.json", "application/json", "telegram"
    )
    session.commit()
    return result.snapshot_id


def _msg(msg_id: int, when: datetime, name: str | None, uid: str | None, text: str) -> dict:
    return {
        "id": msg_id,
        "type": "message",
        "date": when.isoformat(),
        "from": name,
        "from_id": uid,
        "text": text,
    }


def _archive(days: int = 8) -> list[dict]:
    base = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    rows: list[dict] = []
    msg_id = 1
    for day in range(days):
        when = base + timedelta(days=day)
        rows.append(_msg(msg_id, when, "Анна", "u1", "Я всегда думаю об этом вечером."))
        msg_id += 1
        rows.append(
            _msg(msg_id, when + timedelta(minutes=5), "Борис", "u2", "Мне спокойно и ясно.")
        )
        msg_id += 1
        rows.append(
            _msg(
                msg_id,
                when + timedelta(minutes=9),
                "Deleted Account",
                None,
                "Реплика удалённого аккаунта всегда здесь.",
            )
        )
        msg_id += 1
    return rows


def _enable(session: Session, corpus_id: str, **flags: bool) -> None:
    payload = {
        "lab_enabled": True,
        "consent_text_version": CONSENT_TEXT_VERSION,
        "consented_at": datetime(2024, 3, 1, tzinfo=UTC),
        "consent_boxes": [True, True, True, True],
        "clinical_signals": True,
        "cognitive_complexity": True,
        "sensitivity_triggers": True,
        "comparative_rankings": True,
    }
    payload.update(flags)
    update_lab_settings(session, corpus_id, **payload)
    session.commit()


def test_default_off_settings_probe_and_run_refusal(db_session: Session, tmp_path: Path) -> None:
    corpus = Corpus(name="Лаб выкл")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _archive())
    settings = get_lab_settings(db_session, corpus.id)
    assert settings["lab_enabled"] is False
    assert settings["clinical_signals"] is False
    with pytest.raises(LabDisabledError) as raised:
        run_experimental_lab(db_session, corpus.id, snapshot_id)
    assert raised.value.http_status == 404
    person = db_session.scalar(select(Participant).where(Participant.corpus_id == corpus.id))
    assert person is not None
    with pytest.raises(LabDisabledError):
        get_clinical(db_session, corpus.id, snapshot_id, person.id)


def test_enable_requires_consent_version_and_timestamp(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Лаб согласие")
    db_session.add(corpus)
    db_session.commit()
    _import_json(db_session, tmp_path, corpus, _archive(2))
    with pytest.raises(LabConsentError) as raised:
        update_lab_settings(db_session, corpus.id, lab_enabled=True)
    assert raised.value.http_status == 422
    with pytest.raises(LabConsentError):
        update_lab_settings(
            db_session,
            corpus.id,
            lab_enabled=True,
            consent_text_version=CONSENT_TEXT_VERSION,
        )
    updated = update_lab_settings(
        db_session,
        corpus.id,
        lab_enabled=True,
        consent_text_version=CONSENT_TEXT_VERSION,
        consented_at=datetime(2024, 3, 1, 15, 0),
        consent_boxes=[True, True, True, True],
        clinical_signals=True,
    )
    db_session.commit()
    assert updated["lab_enabled"] is True
    assert updated["consent_text_version"] == CONSENT_TEXT_VERSION
    assert updated["consented_at"] is not None
    assert updated["consented_at"].endswith("+00:00") or "T" in updated["consented_at"]


def test_submodule_gating_and_disable_blocks_reads(db_session: Session, tmp_path: Path) -> None:
    corpus = Corpus(name="Лаб флаги")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _archive(34))
    _enable(db_session, corpus.id, clinical_signals=False)
    run_experimental_lab(db_session, corpus.id, snapshot_id)
    db_session.commit()
    person = db_session.scalar(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    )
    assert person is not None
    with pytest.raises(LabSubmoduleDisabledError) as raised:
        get_clinical(db_session, corpus.id, snapshot_id, person.id)
    assert raised.value.http_status == 404
    update_lab_settings(db_session, corpus.id, clinical_signals=True)
    db_session.commit()
    run_experimental_lab(db_session, corpus.id, snapshot_id)
    db_session.commit()
    payload = get_clinical(db_session, corpus.id, snapshot_id, person.id)
    assert payload["items"]
    update_lab_settings(db_session, corpus.id, lab_enabled=False)
    db_session.commit()
    remaining = list(
        db_session.scalars(
            select(LabClinicalWindow).where(LabClinicalWindow.corpus_id == corpus.id)
        )
    )
    assert remaining
    with pytest.raises(LabDisabledError):
        get_clinical(db_session, corpus.id, snapshot_id, person.id)
    with pytest.raises(LabDisabledError):
        run_experimental_lab(db_session, corpus.id, snapshot_id)
    disabled = get_lab_settings(db_session, corpus.id)
    assert disabled["consented_at"] is None
    with pytest.raises(LabConsentError):
        update_lab_settings(db_session, corpus.id, lab_enabled=True)


def test_hard_ban_on_diagnosis_iq_and_suicide_risk() -> None:
    with pytest.raises(LabBannedOutputError):
        sanitize_lab_payload({"note": "это депрессия"})
    with pytest.raises(LabBannedOutputError):
        sanitize_lab_payload({"iq_score": 120})
    with pytest.raises(LabBannedOutputError):
        sanitize_lab_payload({"text": "suicide risk high"})
    with pytest.raises(LabBannedOutputError):
        sanitize_lab_payload({"label": "IQ 130"})
    clean = sanitize_lab_payload(
        {"caveat": "наблюдаемый языковой сдвиг, не диагноз", "value": 0.2}
    )
    assert clean["value"] == 0.2
    disclaimer = sanitize_lab_payload(
        {
            "caveat": (
                "Измеряется наблюдаемая текстовая и аргументативная сложность "
                "в этом чате, не клинический IQ и не g-фактор."
            )
        }
    )
    assert "IQ" in disclaimer["caveat"]
    allowed_iq = sanitize_lab_payload({"note": "не клинический IQ"})
    assert allowed_iq["note"] == "не клинический IQ"
    with pytest.raises(LabBannedOutputError):
        sanitize_lab_payload({"note": "не клинический IQ, а настоящий IQ высокий"})
    with pytest.raises(LabBannedOutputError):
        sanitize_lab_payload({"note": "не клинический IQ, а настоящий ІQ высокий"})
    for payload in (
        {"note": "депресс ия"},
        {"note": "dепрессия"},
        {"note": "dерressия"},
        {"note": "the IQ высокий"},
        {"note": "she said IQ высокий"},
        {"note": "he IQ высокий"},
        {"note": "the IQ"},
        {"note": "де́пре́ссия"},
        {"note": "тревожный сдвиг"},
        {"note": "выгорание в тексте"},
        {"note": "биполярное описание"},
        {"note": "шизофрения"},
        {"kind": "iq", "score": 120},
        {"ADHD": True},
        {"iq": 1},
    ):
        with pytest.raises(LabBannedOutputError):
            sanitize_lab_payload(payload)


def test_profile_off_and_unresolved_sender_exclusion(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Лаб исключения")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _archive(34))
    anna = db_session.scalar(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    )
    boris = db_session.scalar(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Борис"
        )
    )
    assert anna is not None and boris is not None
    db_session.add(
        PersonProfileSettings(
            id=new_id(),
            corpus_id=corpus.id,
            participant_id=boris.id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=now_utc(),
        )
    )
    db_session.commit()
    _enable(db_session, corpus.id)
    run_experimental_lab(db_session, corpus.id, snapshot_id)
    db_session.commit()
    anna_rows = list(
        db_session.scalars(
            select(LabClinicalWindow).where(
                LabClinicalWindow.corpus_id == corpus.id,
                LabClinicalWindow.participant_id == anna.id,
            )
        )
    )
    boris_rows = list(
        db_session.scalars(
            select(LabClinicalWindow).where(
                LabClinicalWindow.corpus_id == corpus.id,
                LabClinicalWindow.participant_id == boris.id,
            )
        )
    )
    assert anna_rows
    assert boris_rows == []
    with pytest.raises(LabNotFoundError):
        get_clinical(db_session, corpus.id, snapshot_id, boris.id)
    unresolved = [
        row
        for row in db_session.scalars(
            select(LabClinicalWindow).where(LabClinicalWindow.corpus_id == corpus.id)
        )
    ]
    participant_ids = {row.participant_id for row in unresolved}
    assert None not in participant_ids
    people = {
        person.id
        for person in db_session.scalars(
            select(Participant).where(Participant.corpus_id == corpus.id)
        )
    }
    assert participant_ids <= people


def test_enable_requires_all_four_explicit_consent_boxes(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Лаб четыре бокса")
    db_session.add(corpus)
    db_session.commit()
    _import_json(db_session, tmp_path, corpus, _archive(2))
    stamp = datetime(2024, 3, 1, 15, 0, tzinfo=UTC)
    with pytest.raises(ValueError) as omitted:
        update_lab_settings(
            db_session,
            corpus.id,
            lab_enabled=True,
            consent_text_version=CONSENT_TEXT_VERSION,
            consented_at=stamp,
        )
    assert isinstance(omitted.value, LabConsentError)
    assert omitted.value.http_status == 422
    with pytest.raises(LabConsentError):
        update_lab_settings(
            db_session,
            corpus.id,
            lab_enabled=True,
            consent_text_version=CONSENT_TEXT_VERSION,
            consented_at=stamp,
            consent_boxes=[True, True, True, False],
        )
    settings = get_lab_settings(db_session, corpus.id)
    assert settings["lab_enabled"] is False
    updated = update_lab_settings(
        db_session,
        corpus.id,
        lab_enabled=True,
        consent_text_version=CONSENT_TEXT_VERSION,
        consented_at=stamp,
        consent_boxes=[True, True, True, True],
        clinical_signals=True,
    )
    db_session.commit()
    assert updated["lab_enabled"] is True


def test_reserved_and_excluded_people_are_dropped_from_lab_writes_and_reads(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Лаб резерв")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(
        db_session,
        tmp_path,
        corpus,
        [
            _msg(
                index * 2 + 1,
                datetime(2024, 3, 1, 12, 0, tzinfo=UTC) + timedelta(days=index),
                "Анна",
                "user101",
                "Я всегда думаю об этом вечером.",
            )
            for index in range(34)
        ]
        + [
            _msg(
                index * 2 + 2,
                datetime(2024, 3, 1, 13, 0, tzinfo=UTC) + timedelta(days=index),
                "Борис",
                "user202",
                "Мне спокойно и ясно.",
            )
            for index in range(34)
        ],
    )
    anna = db_session.scalar(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    )
    boris = db_session.scalar(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Борис"
        )
    )
    assert anna is not None and boris is not None
    identity = db_session.scalar(
        select(ParticipantIdentity).where(
            ParticipantIdentity.participant_id == boris.id
        )
    )
    assert identity is not None
    db_session.add(
        PortraitTrial(
            corpus_id=corpus.id,
            run_id=new_id(),
            snapshot_id=snapshot_id,
            participant_id=anna.id,
            state="reserved",
            with_topics=False,
        )
    )
    db_session.add(ExcludedPerson(external_id=identity.external_id, checked_corpus_ids=[]))
    db_session.commit()
    _enable(db_session, corpus.id)
    run_experimental_lab(db_session, corpus.id, snapshot_id)
    db_session.commit()
    for model in (
        LabClinicalWindow,
        LabCognitiveIndicator,
        LabSensitivityRow,
        LabRankEstimate,
    ):
        reserved_rows = list(
            db_session.scalars(
                select(model).where(
                    model.corpus_id == corpus.id, model.participant_id == anna.id
                )
            )
        )
        excluded_rows = list(
            db_session.scalars(
                select(model).where(
                    model.corpus_id == corpus.id, model.participant_id == boris.id
                )
            )
        )
        assert reserved_rows == []
        assert excluded_rows == []
    with pytest.raises(LabNotFoundError):
        get_clinical(db_session, corpus.id, snapshot_id, anna.id)
    with pytest.raises(LabNotFoundError):
        get_cognitive(db_session, corpus.id, snapshot_id, anna.id)
    with pytest.raises(LabNotFoundError):
        get_sensitivities(db_session, corpus.id, snapshot_id, anna.id)
    with pytest.raises(LabNotFoundError):
        get_clinical(db_session, corpus.id, snapshot_id, boris.id)
    board = get_rankings(db_session, corpus.id, snapshot_id, "deep_explainer")
    board_ids = {item["participant_id"] for item in board["items"]}
    assert anna.id not in board_ids
    assert boris.id not in board_ids
