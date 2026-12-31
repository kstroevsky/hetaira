from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.experimental_lab.e3_sensitivity import FDR, PERMUTATIONS
from prometheus_observatory.experimental_lab.e4_rankings import ARCHETYPE_KEYS, BOOTSTRAP_DRAWS
from prometheus_observatory.experimental_lab.facts import build_lab_fact_payloads, scan_lab_rows
from prometheus_observatory.experimental_lab.gate import (
    CONSENT_TEXT_VERSION,
    LabSubmoduleDisabledError,
)
from prometheus_observatory.experimental_lab.service import (
    get_clinical,
    get_cognitive,
    get_rankings,
    get_sensitivities,
    run_experimental_lab,
    update_lab_settings,
)
from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.models import (
    AnalysisRun,
    Annotation,
    AnnotationReview,
    Corpus,
    Message,
    Participant,
)
from prometheus_observatory.models_profiles import (
    LabCognitiveIndicator,
    LabMessageFact,
    LabRankEstimate,
)
from prometheus_observatory.models_tone import SnapshotToneFact
from prometheus_observatory.object_store import ContentAddressedStore

REPO = Path(__file__).resolve().parents[2]
PYTHON = "/Users/kstroevsky/desktop/dev/hetaira/backend/.venv/bin/python"


def _import_json(
    session: Session, tmp_path: Path, corpus: Corpus, messages: list[dict]
) -> str:
    store = ContentAddressedStore(tmp_path / f"store_{corpus.id}")
    payload = {"id": "lab-sub", "name": "Подмодули", "messages": messages}
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    result = ImportService(session).import_object(
        corpus, obj, "export.json", "application/json", "telegram"
    )
    session.commit()
    return result.snapshot_id


def _msg(
    msg_id: int,
    when: datetime,
    name: str,
    uid: str,
    text: str,
    **extra: object,
) -> dict:
    row: dict = {
        "id": msg_id,
        "type": "message",
        "date": when.isoformat(),
        "from": name,
        "from_id": uid,
        "text": text,
    }
    row.update(extra)
    return row


LONGFORM = (
    "Я думаю, что этот разбор устроен сложно, потому что каждая реплика связана "
    "с предыдущей, и если смотреть внимательно, то видно несколько слоёв смысла. "
    "С одной стороны тема ясная, с другой стороны остаются вопросы о деталях."
)


def _shift_archive() -> list[dict]:
    base = datetime(2024, 5, 1, 12, 0, tzinfo=UTC)
    rows: list[dict] = []
    msg_id = 1
    for day in range(36):
        when = base + timedelta(days=day)
        if day < 24:
            anna = "Я сегодня спокойно читаю заметки и коротко отвечаю."
            hour = 12
        else:
            anna = "Я всегда всё решаю полностью и никогда не сомневаюсь. Мне грустно."
            hour = 2
        rows.append(
            _msg(msg_id, when.replace(hour=hour), "Анна", "u1", anna)
        )
        msg_id += 1
        rows.append(
            _msg(
                msg_id,
                when.replace(hour=13),
                "Борис",
                "u2",
                LONGFORM,
                reply_to_message_id=msg_id - 1,
            )
        )
        msg_id += 1
        rows.append(
            _msg(
                msg_id,
                when.replace(hour=14),
                "Анна",
                "u1",
                "Короткий ответ.",
                reply_to_message_id=msg_id - 1,
            )
        )
        msg_id += 1
    return rows


def _enable_all(session: Session, corpus_id: str) -> None:
    update_lab_settings(
        session,
        corpus_id,
        lab_enabled=True,
        consent_text_version=CONSENT_TEXT_VERSION,
        consented_at=datetime(2024, 5, 1, tzinfo=UTC),
        consent_boxes=[True, True, True, True],
        clinical_signals=True,
        cognitive_complexity=True,
        sensitivity_triggers=True,
        comparative_rankings=True,
    )
    session.commit()


def _person(session: Session, corpus_id: str, name: str) -> Participant:
    person = session.scalar(
        select(Participant).where(
            Participant.corpus_id == corpus_id, Participant.display_name == name
        )
    )
    assert person is not None
    return person


def test_e1_rolling_windows_and_competing_explanations(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="E1")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _shift_archive())
    _enable_all(db_session, corpus.id)
    run_experimental_lab(db_session, corpus.id, snapshot_id)
    db_session.commit()
    anna = _person(db_session, corpus.id, "Анна")
    payload = get_clinical(db_session, corpus.id, snapshot_id, anna.id)
    assert payload["items"]
    keys = {item["signal_key"] for item in payload["items"]}
    assert {"absolutist_rate", "i_talk_rate", "late_night_share", "emotion_lemma_density"} <= keys
    for item in payload["items"]:
        competing = item["competing"]
        assert competing["explanations"]
        assert "базовую частоту" in competing["ppv_caveat"]
        blob = json.dumps(item, ensure_ascii=False).casefold()
        assert "suicide" not in blob
        assert "iq_score" not in blob
    facts = list(
        db_session.scalars(
            select(LabMessageFact).where(LabMessageFact.snapshot_id == snapshot_id)
        )
    )
    assert facts
    assert all(row.rules_version == "experimental-lab-ru@0.1.0" for row in facts)
    assert any(row.absolutist_hits > 0 for row in facts)
    yo = [row for row in facts if row.absolutist_hits > 0]
    assert yo


def test_e2_complexity_with_and_without_reasoning_edges(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="E2")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _shift_archive())
    _enable_all(db_session, corpus.id)
    run_experimental_lab(db_session, corpus.id, snapshot_id)
    db_session.commit()
    boris = _person(db_session, corpus.id, "Борис")
    first = get_cognitive(db_session, corpus.id, snapshot_id, boris.id)
    density = [
        item for item in first["items"] if item["indicator_key"] == "argument_edge_density"
    ]
    assert density
    assert density[0]["state"] == "unavailable"
    caveats = density[0]["caveats"]
    assert "не клинический IQ" in caveats["construct_caveat"]
    assert caveats["explanations"]
    blob = json.dumps(first, ensure_ascii=False)
    assert "iq_score" not in blob.casefold()

    message = db_session.scalar(
        select(Message).where(Message.sender_id == boris.id).order_by(Message.sent_at.asc())
    )
    assert message is not None
    run = AnalysisRun(
        snapshot_id=snapshot_id,
        run_type="reasoning-graph",
        status="completed",
        configuration={},
    )
    db_session.add(run)
    db_session.flush()
    annotation = Annotation(
        snapshot_id=snapshot_id,
        run_id=run.id,
        object_type="message",
        object_id=message.id,
        kind="argument_relation_candidate",
        value={"relation": "support"},
        evidence=[{"message_id": message.id}],
        status="provisional",
        provenance={"source": "reasoning_graph"},
    )
    db_session.add(annotation)
    db_session.commit()
    run_experimental_lab(db_session, corpus.id, snapshot_id)
    db_session.commit()
    provisional = get_cognitive(db_session, corpus.id, snapshot_id, boris.id)
    density_provisional = [
        item
        for item in provisional["items"]
        if item["indicator_key"] == "argument_edge_density"
    ]
    assert density_provisional
    assert density_provisional[0]["state"] == "unavailable"
    db_session.add(
        AnnotationReview(
            annotation_id=annotation.id,
            decision="confirmed",
            reviewer="lab-reviewer",
        )
    )
    db_session.commit()
    run_experimental_lab(db_session, corpus.id, snapshot_id)
    db_session.commit()
    second = get_cognitive(db_session, corpus.id, snapshot_id, boris.id)
    density2 = [
        item for item in second["items"] if item["indicator_key"] == "argument_edge_density"
    ]
    assert density2
    assert density2[0]["state"] == "shown"
    assert density2[0]["value"] is not None
    longform = [
        item
        for item in second["items"]
        if item["register"] == "longform" and item["indicator_key"] == "mtld_longform"
    ]
    assert longform


def _insert_tone_facts(session: Session, corpus_id: str, snapshot_id: str) -> None:
    messages = list(
        session.scalars(
            select(Message)
            .join(Participant, Participant.id == Message.sender_id)
            .where(Participant.corpus_id == corpus_id)
            .order_by(Message.sent_at.asc(), Message.id.asc())
        )
    )
    from prometheus_observatory.models import MessageRevision, SnapshotMessageRevision

    for index, message in enumerate(messages):
        revision = session.scalar(
            select(MessageRevision)
            .join(
                SnapshotMessageRevision,
                SnapshotMessageRevision.revision_id == MessageRevision.id,
            )
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot_id,
                SnapshotMessageRevision.message_id == message.id,
            )
        )
        if revision is None:
            continue
        sharp = message.sender_id is not None and index % 3 == 0
        session.add(
            SnapshotToneFact(
                snapshot_id=snapshot_id,
                message_id=message.id,
                revision_id=revision.id,
                corpus_id=corpus_id,
                cue_version="tone-cues@0.2.0",
                codebook_version="tone-codebook@0.2.0",
                cues=0,
                cue_class="sharp" if sharp else "none",
                talk_id=message.conversation_id,
                activity_day=message.sent_at.date().toordinal(),
                answers_message_id=None,
                answers_basis=None,
                next_message_id=None,
                next_gap_seconds=30 if sharp else 400,
                next_turn_missing=False,
                before_class="обычное",
                after_class="спор" if sharp else "обычный ответ",
                feeling=None,
                feeling_whose=None,
                feeling_negated=None,
                ellipsis=False,
                elong=False,
                dimin=False,
                codeswitch=False,
                deadpan_candidate=False,
                target_present=False,
            )
        )
    session.flush()


def test_e3_unavailable_without_tone_and_shifts_when_present(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="E3")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _shift_archive())
    _enable_all(db_session, corpus.id)
    run_experimental_lab(db_session, corpus.id, snapshot_id)
    db_session.commit()
    anna = _person(db_session, corpus.id, "Анна")
    absent = get_sensitivities(db_session, corpus.id, snapshot_id, anna.id)
    assert absent["items"]
    assert all(item["state"] == "unavailable" for item in absent["items"])

    _insert_tone_facts(db_session, corpus.id, snapshot_id)
    db_session.commit()
    run_experimental_lab(db_session, corpus.id, snapshot_id)
    db_session.commit()
    present = get_sensitivities(db_session, corpus.id, snapshot_id, anna.id)
    assert present["items"]
    assert any(item["state"] != "unavailable" for item in present["items"])
    for item in present["items"]:
        if item["state"] == "unavailable":
            continue
        assert item["p_raw"] is not None
        assert item["competing"]["explanations"]
        evidence = item["evidence"]
        assert "counterexamples" in evidence or evidence == []


def test_e4_opt_in_boards_and_overlapping_ci(db_session: Session, tmp_path: Path) -> None:
    corpus = Corpus(name="E4")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _shift_archive())
    update_lab_settings(
        db_session,
        corpus.id,
        lab_enabled=True,
        consent_text_version=CONSENT_TEXT_VERSION,
        consented_at=datetime(2024, 5, 1, tzinfo=UTC),
        consent_boxes=[True, True, True, True],
        comparative_rankings=False,
        clinical_signals=True,
    )
    db_session.commit()
    run_experimental_lab(db_session, corpus.id, snapshot_id)
    db_session.commit()
    with pytest.raises(LabSubmoduleDisabledError):
        get_rankings(db_session, corpus.id, snapshot_id, "deep_explainer")

    update_lab_settings(db_session, corpus.id, comparative_rankings=True)
    db_session.commit()
    run_experimental_lab(db_session, corpus.id, snapshot_id)
    db_session.commit()
    board = get_rankings(db_session, corpus.id, snapshot_id, "deep_explainer")
    shown = [item for item in board["items"] if item["state"] == "shown"]
    assert shown
    for item in shown:
        assert item["n_days"] >= 20
        assert item["evidence"]["denominator"] == "active_days"
        assert item["rank_ci_low"] is not None and item["rank_ci_high"] is not None
        assert item["evidence"]["caveat"]
    if len(shown) >= 2:
        first, second = shown[0], shown[1]
        overlap = not (
            first["rank_ci_high"] < second["rank_ci_low"]
            or second["rank_ci_high"] < first["rank_ci_low"]
        )
        if overlap:
            assert first["tier"] == "overlap" or second["tier"] == "overlap"


def test_lab_facts_deterministic_across_pythonhashseed(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="HASH")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _shift_archive())
    rows = scan_lab_rows(db_session, corpus.id, snapshot_id)
    first = build_lab_fact_payloads(corpus.id, snapshot_id, rows)
    digest = hashlib.sha256(
        json.dumps(first, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    script = (
        "import json,hashlib,os,sys\n"
        "from sqlalchemy import create_engine\n"
        "from sqlalchemy.orm import Session\n"
        "from prometheus_observatory.experimental_lab.facts import "
        "build_lab_fact_payloads, scan_lab_rows\n"
        f"engine = create_engine('sqlite:///{tmp_path / 'test.db'}')\n"
        "session = Session(engine)\n"
        f"rows = scan_lab_rows(session, {corpus.id!r}, {snapshot_id!r})\n"
        f"payloads = build_lab_fact_payloads({corpus.id!r}, {snapshot_id!r}, rows)\n"
        "print(hashlib.sha256(json.dumps(payloads, sort_keys=True, "
        "ensure_ascii=False).encode()).hexdigest())\n"
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO / "backend" / "src")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    digests = []
    for seed in ("1", "2", "random"):
        env["PYTHONHASHSEED"] = seed
        result = subprocess.run(
            [PYTHON, "-c", script],
            check=True,
            capture_output=True,
            text=True,
            env=env,
            cwd=str(REPO),
        )
        digests.append(result.stdout.strip())
    assert digests[0] == digests[1] == digest
    assert LabCognitiveIndicator.__tablename__ == "lab_cognitive_indicators"


def test_e2_edge_queries_use_composite_corpus_snapshot_joins() -> None:
    source = (
        REPO / "backend/src/prometheus_observatory/experimental_lab/e2_cognitive.py"
    ).read_text(encoding="utf-8")
    assert "Conversation.corpus_id == corpus_id" in source
    assert "MessageRevision.message_id == Message.id" in source
    assert "CorpusSnapshot.corpus_id == corpus_id" in source


def test_e3_missing_next_gap_is_unresolved_not_zero(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="E3 gap")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _shift_archive())
    _enable_all(db_session, corpus.id)
    _insert_tone_facts(db_session, corpus.id, snapshot_id)
    facts = list(
        db_session.scalars(
            select(SnapshotToneFact).where(SnapshotToneFact.snapshot_id == snapshot_id)
        )
    )
    missing = 0
    for index, fact in enumerate(facts):
        if index % 2 == 0:
            fact.next_gap_seconds = None
            fact.next_turn_missing = True
            missing += 1
        elif index % 5 == 0:
            fact.next_gap_seconds = 0
    db_session.commit()
    run_experimental_lab(db_session, corpus.id, snapshot_id)
    db_session.commit()
    anna = _person(db_session, corpus.id, "Анна")
    payload = get_sensitivities(db_session, corpus.id, snapshot_id, anna.id)
    assert payload["items"]
    unresolved = [
        item["competing"].get("latency_unresolved")
        for item in payload["items"]
        if isinstance(item.get("competing"), dict)
    ]
    assert any(isinstance(value, int) and value > 0 for value in unresolved)
    source = (
        REPO / "backend/src/prometheus_observatory/experimental_lab/e3_sensitivity.py"
    ).read_text(encoding="utf-8")
    assert "else 0.0" not in source
    assert "next_gap_seconds is None" in source
    assert missing > 0


def test_e3_uses_thousand_permutations_and_bh_five_percent(
    db_session: Session, tmp_path: Path
) -> None:
    assert PERMUTATIONS == 1000
    assert FDR == 0.05
    corpus = Corpus(name="E3 bh")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _shift_archive())
    _enable_all(db_session, corpus.id)
    _insert_tone_facts(db_session, corpus.id, snapshot_id)
    db_session.commit()
    run_experimental_lab(db_session, corpus.id, snapshot_id)
    db_session.commit()
    anna = _person(db_session, corpus.id, "Анна")
    payload = get_sensitivities(db_session, corpus.id, snapshot_id, anna.id)
    for item in payload["items"]:
        if item["state"] == "shown":
            assert item["p_adj"] is not None
            assert item["p_adj"] < 0.05


def test_e4_eight_archetypes_and_deterministic_day_bootstrap(
    db_session: Session, tmp_path: Path
) -> None:
    assert BOOTSTRAP_DRAWS == 1000
    assert set(ARCHETYPE_KEYS) == {
        "bridge_broker",
        "catalyst_seeder",
        "peacemaker_repairer",
        "deep_explainer",
        "lexical_innovator",
        "consistency_anchor",
        "humor_spark",
        "constructive_challenger",
    }
    source = (
        REPO / "backend/src/prometheus_observatory/experimental_lab/e4_rankings.py"
    ).read_text(encoding="utf-8")
    assert "rng.normal" not in source
    assert "rng.integers" in source
    corpus = Corpus(name="E4 archetypes")
    db_session.add(corpus)
    db_session.commit()
    snapshot_id = _import_json(db_session, tmp_path, corpus, _shift_archive())
    _enable_all(db_session, corpus.id)
    run_experimental_lab(db_session, corpus.id, snapshot_id)
    db_session.commit()
    keys = {
        row.archetype_key
        for row in db_session.scalars(
            select(LabRankEstimate).where(LabRankEstimate.snapshot_id == snapshot_id)
        )
    }
    assert keys == set(ARCHETYPE_KEYS)
    first = get_rankings(db_session, corpus.id, snapshot_id, "bridge_broker")
    run_experimental_lab(db_session, corpus.id, snapshot_id)
    db_session.commit()
    second = get_rankings(db_session, corpus.id, snapshot_id, "bridge_broker")
    first_shown = [item for item in first["items"] if item["state"] == "shown"]
    second_shown = [item for item in second["items"] if item["state"] == "shown"]
    assert first_shown
    assert [item["rankogram"] for item in first_shown] == [
        item["rankogram"] for item in second_shown
    ]
    for item in first_shown:
        assert item["evidence"]["bootstrap"] == "day"
        assert item["evidence"]["draws"] == 1000
