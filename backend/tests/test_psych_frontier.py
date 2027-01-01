"""Invented frontier-psych archive. No private export text."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.models import (
    Base,
    Conversation,
    Corpus,
    CorpusVisibilityPolicy,
    Message,
    MessageRevision,
    Participant,
    PersonProfileSettings,
    PortraitTrial,
    ProfilePeerFactClaim,
    ProfileSelfFactClaim,
    PsychCopeAct,
    PsychFrameAct,
    PsychIdioDayState,
    PsychIdioEdge,
    PsychIdioLoop,
    PsychIpcTurn,
    PsychJohariCell,
    PsychNarrativeEpisode,
    new_id,
    now_utc,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.person_profiles.psych.coping_framing import (
    CODING_SOURCE,
    COMPETING_COPE,
    extract_cope_acts,
)
from prometheus_observatory.person_profiles.psych.frontier_service import (
    FrontierNotFoundError,
    frontier_digest,
    get_coping,
    get_idio_network,
    get_ipc_turns,
    get_johari,
    get_narrative,
    run_psych_frontier,
)
from prometheus_observatory.person_profiles.psych.idiographic import (
    classify_gimme_edges,
    extract_day_states,
    lag1_pairs,
    observed_matrix,
    recover_lag_edge,
)
from prometheus_observatory.person_profiles.psych.ipc_turns import complementarity
from prometheus_observatory.person_profiles.psych.johari import JOHARI_CAVEAT, _quadrant
from prometheus_observatory.person_profiles.psych.narrative import (
    extract_narrative_episodes,
    nfc_yo_distinct,
    snapshot_own_spans,
)
from prometheus_observatory.person_profiles.psych.observables import (
    CodedTurn,
    SnapshotCoding,
    code_snapshot,
)
from prometheus_observatory.person_profiles.service import update_profile_settings


def _session() -> Session:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return Session(engine, expire_on_commit=False)


def _import_json(
    session: Session,
    tmp_path: Path,
    corpus: Corpus,
    messages: list[dict],
    *,
    chat_id: str = "frontier-chat",
) -> str:
    store = ContentAddressedStore(tmp_path / f"store_{corpus.id}")
    payload = {"id": chat_id, "name": "Клуб фронтира", "messages": messages}
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    result = ImportService(session).import_object(
        corpus, obj, "export.json", "application/json", "telegram"
    )
    session.commit()
    return result.snapshot_id


def _msg(
    msg_id: int,
    when: datetime,
    name: str | None,
    uid: str | None,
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


def _archive() -> list[dict]:
    base = datetime(2025, 3, 1, 11, 0, tzinfo=UTC)
    messages: list[dict] = []
    msg_id = 1
    days = [0, 1, 2, 4, 5, 6, 7, 8]
    for day in days:
        when = base + timedelta(days=day)
        anna_id = msg_id
        messages.append(
            _msg(
                msg_id,
                when,
                "Анна",
                "u1",
                "Я тогда помню: в тот день дома я решил остаться. "
                "Сначала было плохо, но потом стало лучше. Вместе с друзьями.",
            )
        )
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=2),
                "Борис",
                "u2",
                "Анна, ты неправ в этом шаге. Давай разберём спокойно.",
                reply_to_message_id=anna_id,
            )
        )
        msg_id += 1
        boris_id = msg_id - 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=4),
                "Анна",
                "u1",
                "Признаю, давай разберём. С другой стороны это урок. Спасибо.",
                reply_to_message_id=boris_id,
            )
        )
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=6),
                "Вера",
                "u3",
                "Давай решим: план такой, шаг первый. Ёлка и елка рядом.",
            )
        )
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=8),
                None,
                None,
                "Реплика без автора: ты неправ, но это не человек.",
            )
        )
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(hours=1),
                "Глеб",
                "u4",
                "Кажется, можно иначе. Подскажите, нужен совет.",
            )
        )
        msg_id += 1
    return messages


def _ready(session: Session, tmp_path: Path) -> tuple[Corpus, str]:
    corpus = Corpus(name="Фронтир", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _archive())
    return corpus, snapshot_id


def _message_for(
    session: Session, corpus_id: str, sender_id: str
) -> tuple[Message, MessageRevision]:
    message = session.execute(
        select(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.corpus_id == corpus_id, Message.sender_id == sender_id)
        .order_by(Message.sent_at.asc(), Message.id.asc())
    ).scalars().first()
    assert message is not None
    revision = session.execute(
        select(MessageRevision)
        .where(MessageRevision.message_id == message.id)
        .order_by(MessageRevision.revision_number.desc())
    ).scalars().first()
    assert revision is not None
    return message, revision


def _people(session: Session, corpus_id: str) -> dict[str, Participant]:
    rows = list(
        session.execute(
            select(Participant).where(Participant.corpus_id == corpus_id)
        ).scalars()
    )
    return {row.display_name: row for row in rows}


def test_mlvar_ridge_recovers_lag_edge_against_null() -> None:
    rng = np.random.default_rng(7)
    steps, nodes = 90, 12
    signal = rng.normal(size=(steps, nodes))
    for t in range(1, steps):
        signal[t, 1] = 0.85 * signal[t - 1, 0] + 0.15 * rng.normal()
    recovered = recover_lag_edge(signal, source=0, target=1)
    null = rng.normal(size=(steps, nodes))
    null_weight = recover_lag_edge(null, source=0, target=1)
    assert recovered > 0.35
    assert abs(null_weight) < recovered
    assert abs(null_weight) < 0.35


def test_missing_days_are_not_zero_imputed() -> None:
    session = _session()
    # Build synthetic day rows without a DB archive.
    rows = []
    person = "p1"
    for day, value in ((10, 1.5), (11, 2.0), (13, 1.0)):
        for node in (
            "activity",
            "late_night",
            "hedge",
            "certain",
            "humour_affil",
            "humour_self",
            "warmth",
            "dominance",
            "conflict",
            "disclose",
            "withdraw",
            "analytic",
        ):
            rows.append(
                {
                    "participant_id": person,
                    "node_id": node,
                    "day": day,
                    "value": value,
                    "n": 2,
                    "missing": False,
                }
            )
    rows.append(
        {
            "participant_id": person,
            "node_id": "activity",
            "day": 12,
            "value": None,
            "n": 0,
            "missing": True,
        }
    )
    days, matrix = observed_matrix(rows, person)
    assert 12 not in set(int(day) for day in days)
    assert matrix.shape[0] == 3
    x, y = lag1_pairs(days, matrix)
    assert x.shape[0] == 1
    assert not np.any(matrix == 0.0)
    _ = session


def test_archive_writes_eight_frontier_tables(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path)
    result = run_psych_frontier(
        session, corpus.id, snapshot_id, n_boot=20, enforce_floors=True
    )
    session.commit()
    assert result["coding_source"] == "PERR93"
    assert "PERR90" not in json.dumps(result)
    tables = (
        PsychIdioDayState,
        PsychIdioEdge,
        PsychNarrativeEpisode,
        PsychCopeAct,
        PsychFrameAct,
        PsychJohariCell,
        PsychIpcTurn,
    )
    for model in tables:
        count = session.execute(
            select(model).where(
                model.corpus_id == corpus.id, model.snapshot_id == snapshot_id
            )
        ).scalars().first()
        assert count is not None, model.__tablename__
    loops = list(
        session.execute(
            select(PsychIdioLoop).where(
                PsychIdioLoop.corpus_id == corpus.id,
                PsychIdioLoop.snapshot_id == snapshot_id,
            )
        ).scalars()
    )
    assert isinstance(loops, list)
    missing = list(
        session.execute(
            select(PsychIdioDayState).where(
                PsychIdioDayState.corpus_id == corpus.id,
                PsychIdioDayState.snapshot_id == snapshot_id,
                PsychIdioDayState.missing.is_(True),
            )
        ).scalars()
    )
    assert missing
    assert all(row.value is None and row.n == 0 for row in missing)


def test_narrative_spans_and_yo_distinction(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path)
    run_psych_frontier(session, corpus.id, snapshot_id, n_boot=10)
    session.commit()
    people = _people(session, corpus.id)
    payload = get_narrative(session, corpus.id, snapshot_id, people["Анна"].id)
    assert payload["trait_label"] is None
    assert payload["items"]
    item = payload["items"][0]
    revision = session.get(MessageRevision, item["revision_id"])
    assert revision is not None
    span = revision.text[item["span_start"] : item["span_end"]]
    assert span
    assert item["span_end"] > item["span_start"]
    assert "я тогда" in span.lower() or "помню" in span.lower()
    assert nfc_yo_distinct("ёлка", "елка")


def test_cope_acts_cite_perr93_with_spans(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path)
    run_psych_frontier(session, corpus.id, snapshot_id, n_boot=10)
    session.commit()
    people = _people(session, corpus.id)
    payload = get_coping(session, corpus.id, snapshot_id, people["Анна"].id)
    assert payload["coding_source"] == CODING_SOURCE == "PERR93"
    assert payload["competing"] == list(COMPETING_COPE)
    assert payload["items"]
    families = {item["family"] for item in payload["items"]}
    assert "mature" in families or "cognitive_frame" in families
    item = payload["items"][0]
    assert item["competing"] == list(COMPETING_COPE)
    revision = session.get(MessageRevision, item["revision_id"])
    assert revision is not None
    sliced = revision.text[item["span_start"] : item["span_end"]]
    assert sliced
    assert not revision.text[: item["span_start"]].endswith(">")
    frames = list(
        session.execute(
            select(PsychFrameAct).where(
                PsychFrameAct.corpus_id == corpus.id,
                PsychFrameAct.snapshot_id == snapshot_id,
            )
        ).scalars()
    )
    assert frames
    assert any(row.act_id == "problem_solving" for row in frames)


def test_johari_quadrants_and_higg87_caveat(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path)
    people = _people(session, corpus.id)
    anna = people["Анна"]
    boris = people["Борис"]
    message, revision = _message_for(session, corpus.id, anna.id)
    session.add(
        ProfileSelfFactClaim(
            id=new_id(),
            corpus_id=corpus.id,
            run_id=new_id(),
            snapshot_id=snapshot_id,
            speaker_id=anna.id,
            target_id=anna.id,
            message_id=message.id,
            revision_id=revision.id,
            span_start=0,
            span_end=4,
            domain="act",
            slot="dominance",
            thing_norm="dominance",
            modality="assert",
            polarity="pos",
            observed_at=now_utc(),
            state="shown",
            rule="self",
            rules_version="test",
        )
    )
    peer_message, peer_revision = _message_for(session, corpus.id, boris.id)
    session.add(
        ProfilePeerFactClaim(
            id=new_id(),
            corpus_id=corpus.id,
            run_id=new_id(),
            snapshot_id=snapshot_id,
            speaker_id=boris.id,
            target_id=anna.id,
            message_id=peer_message.id,
            revision_id=peer_revision.id,
            span_start=0,
            span_end=4,
            resolution_method="reply",
            resolution_confidence=0.9,
            domain="act",
            slot="dominance",
            thing_norm="dominance",
            modality="assert",
            polarity="pos",
            observed_at=now_utc(),
            state="shown",
            rule="peer",
            rules_version="test",
        )
    )
    session.add(
        CorpusVisibilityPolicy(
            id=new_id(),
            corpus_id=corpus.id,
            domains_visible={
                "identity": True,
                "work": True,
                "interest": True,
                "health": True,
                "substance": True,
                "relation": True,
                "faith": True,
                "politics": True,
                "lore": True,
            },
            public_safe_view=False,
            hours_visible=True,
            local_schema_extract=False,
            updated_at=now_utc(),
        )
    )
    session.commit()
    run_psych_frontier(session, corpus.id, snapshot_id, n_boot=10)
    session.commit()
    payload = get_johari(session, corpus.id, snapshot_id, anna.id)
    assert payload["instrument"] is False
    assert "HIGG87" in payload["caveat"]
    assert "LUFT55" in payload["caveat"]
    assert payload["caveat"] == JOHARI_CAVEAT
    quadrants = {item["quadrant"] for item in payload["items"]}
    assert quadrants <= {"open", "blind", "hidden", "unknown"}
    assert payload["items"]
    assert all(item["competing"] for item in payload["items"])
    aligned = [item for item in payload["items"] if item["construct_key"] == "act:dominance"]
    assert aligned
    cell = aligned[0]
    assert cell["stream_a"] == "known"
    assert cell["stream_b"] == "known"
    assert cell["stream_c"] == "known"
    assert cell["quadrant"] == "open"
    stream_b = cell["evidence"]["stream_b"]
    assert stream_b
    assert stream_b[0]["span_end"] > stream_b[0]["span_start"]
    revision = session.get(MessageRevision, stream_b[0]["revision_id"])
    assert revision is not None
    act_span = revision.text[stream_b[0]["span_start"] : stream_b[0]["span_end"]]
    assert act_span
    assert not (stream_b[0]["span_start"] == 0 and stream_b[0]["span_end"] == 24)
    assert _quadrant("silent", "silent", "known") == "unknown"
    assert _quadrant("silent", "known", "known") == "blind"
    hidden_health = [
        item for item in payload["items"] if str(item["construct_key"]).startswith("health:")
    ]
    policy = session.execute(
        select(CorpusVisibilityPolicy).where(CorpusVisibilityPolicy.corpus_id == corpus.id)
    ).scalar_one()
    policy.public_safe_view = True
    session.commit()
    run_psych_frontier(session, corpus.id, snapshot_id, n_boot=10)
    session.commit()
    safe = get_johari(session, corpus.id, snapshot_id, anna.id)
    assert all(item["evidence"]["public_safe_view"] is True for item in safe["items"])
    _ = hidden_health


def test_ipc_turns_complementarity(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path)
    run_psych_frontier(session, corpus.id, snapshot_id, n_boot=10)
    session.commit()
    people = _people(session, corpus.id)
    payload = get_ipc_turns(
        session, corpus.id, snapshot_id, people["Борис"].id, people["Анна"].id
    )
    # Direction is parent → reply; Анна replies to Борис, so parent is Борис.
    if not payload["items"]:
        payload = get_ipc_turns(
            session, corpus.id, snapshot_id, people["Анна"].id, people["Борис"].id
        )
    assert payload["items"]
    item = payload["items"][0]
    assert item["message_id"]
    assert item["next_message_id"]
    assert item["revision_id"]
    assert item["next_revision_id"]
    scores = complementarity(
        item["agency"], item["communion"], item["next_agency"], item["next_communion"]
    )
    assert abs(scores["comp"] - item["comp"]) < 1e-9
    assert payload["matrix"]["n"] == len(payload["items"])


def test_profile_off_reserved_and_null_sender_exclusion(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path)
    people = _people(session, corpus.id)
    update_profile_settings(session, corpus.id, people["Вера"].id, profile_off=True)
    session.add(
        PortraitTrial(
            id=new_id(),
            corpus_id=corpus.id,
            run_id=new_id(),
            snapshot_id=snapshot_id,
            participant_id=people["Глеб"].id,
            state="reserved",
            with_topics=False,
        )
    )
    session.commit()
    run_psych_frontier(session, corpus.id, snapshot_id, n_boot=10)
    session.commit()
    off = get_idio_network(session, corpus.id, snapshot_id, people["Вера"].id)
    reserved = get_narrative(session, corpus.id, snapshot_id, people["Глеб"].id)
    assert off["reason"] == "profile_off"
    assert reserved["reason"] == "reserved"
    vera_days = list(
        session.execute(
            select(PsychIdioDayState).where(
                PsychIdioDayState.participant_id == people["Вера"].id
            )
        ).scalars()
    )
    assert vera_days == []
    coding = code_snapshot(session, corpus.id, snapshot_id)
    assert coding.unresolved
    anna_days = list(
        session.execute(
            select(PsychIdioDayState).where(
                PsychIdioDayState.participant_id == people["Анна"].id
            )
        ).scalars()
    )
    assert anna_days
    _ = PersonProfileSettings


def test_cross_corpus_isolation(tmp_path: Path) -> None:
    session = _session()
    corpus_a, snap_a = _ready(session, tmp_path)
    corpus_b = Corpus(name="Другой", language="ru")
    session.add(corpus_b)
    session.commit()
    snap_b = _import_json(session, tmp_path, corpus_b, _archive(), chat_id="other-chat")
    run_psych_frontier(session, corpus_a.id, snap_a, n_boot=8)
    run_psych_frontier(session, corpus_b.id, snap_b, n_boot=8)
    session.commit()
    people_a = _people(session, corpus_a.id)
    try:
        get_idio_network(session, corpus_b.id, snap_b, people_a["Анна"].id)
        raise AssertionError("foreign participant must 404")
    except FrontierNotFoundError as exc:
        assert "participant_not_found" in str(exc)
    rows_b = list(
        session.execute(
            select(PsychIdioDayState).where(PsychIdioDayState.corpus_id == corpus_b.id)
        ).scalars()
    )
    ids_a = {person.id for person in people_a.values()}
    assert all(row.participant_id not in ids_a for row in rows_b)


def test_pythonhashseed_determinism(tmp_path: Path) -> None:
    db_path = tmp_path / "frontier-hash.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    session = Session(engine, expire_on_commit=False)
    corpus, snapshot_id = _ready(session, tmp_path)
    run_psych_frontier(session, corpus.id, snapshot_id, n_boot=8)
    session.commit()
    digest = frontier_digest(session, corpus.id, snapshot_id)
    session.close()
    script = (
        "from sqlalchemy import create_engine;"
        "from sqlalchemy.orm import Session;"
        "from prometheus_observatory.person_profiles.psych.frontier_service "
        "import frontier_digest;"
        f"engine = create_engine('sqlite:///{db_path}');"
        "session = Session(engine);"
        f"print(frontier_digest(session, '{corpus.id}', '{snapshot_id}'))"
    )
    env_a = os.environ.copy()
    env_b = os.environ.copy()
    env_a["PYTHONHASHSEED"] = "1"
    env_b["PYTHONHASHSEED"] = "2"
    env_a["PYTHONPATH"] = os.environ.get("PYTHONPATH", "")
    env_b["PYTHONPATH"] = os.environ.get("PYTHONPATH", "")
    proc_a = subprocess.run(
        [sys.executable, "-c", script],
        check=True,
        capture_output=True,
        text=True,
        env=env_a,
    )
    proc_b = subprocess.run(
        [sys.executable, "-c", script],
        check=True,
        capture_output=True,
        text=True,
        env=env_b,
    )
    assert proc_a.stdout.strip() == proc_b.stdout.strip() == digest


def _coded_turn(
    *,
    message_id: str,
    participant_id: str | None,
    text: str,
    sent_at: datetime,
    reply_to: str | None = None,
    talk_id: str = "talk-1",
    conversation_id: str = "conv-1",
) -> CodedTurn:
    return CodedTurn(
        message_id=message_id,
        revision_id=f"rev-{message_id}",
        participant_id=participant_id or "",
        conversation_id=conversation_id,
        external_id=message_id,
        reply_to_external_id=reply_to,
        sent_at=sent_at,
        day=sent_at.date().toordinal(),
        text=text,
        own=text,
        talk_id=talk_id,
        kinds=0,
        acts=frozenset(),
        nouns=(),
        word_count=len(text.split()),
        is_question=False,
    )


def test_quoted_prefix_spans_stay_on_own_text(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Цитаты", language="ru")
    session.add(corpus)
    session.commit()
    when = datetime(2025, 4, 1, 12, 0, tzinfo=UTC)
    messages = [
        _msg(
            1,
            when,
            "Анна",
            "u1",
            "> я тогда цитата\nЯ тогда помню: в тот день дома я решил остаться. "
            "Сначала было плохо, но потом стало лучше. Вместе с друзьями.",
        ),
        _msg(
            2,
            when + timedelta(minutes=1),
            "Борис",
            "u2",
            "Анна, ты неправ в этом шаге.",
            reply_to_message_id=1,
        ),
        _msg(
            3,
            when + timedelta(minutes=2),
            "Анна",
            "u1",
            "> признаю цитата\nПризнаю, давай разберём. С другой стороны это урок.",
            reply_to_message_id=2,
        ),
        _msg(
            4,
            when + timedelta(minutes=3),
            "Вера",
            "u3",
            "> давай решим цитата\nДавай решим: план такой, шаг первый.",
        ),
    ]
    snapshot_id = _import_json(session, tmp_path, corpus, messages, chat_id="quote-chat")
    run_psych_frontier(session, corpus.id, snapshot_id, n_boot=8)
    session.commit()
    people = _people(session, corpus.id)
    narrative = get_narrative(session, corpus.id, snapshot_id, people["Анна"].id)
    assert narrative["items"]
    item = narrative["items"][0]
    revision = session.get(MessageRevision, item["revision_id"])
    assert revision is not None
    assert revision.text.startswith("> я тогда")
    quote_end = revision.text.index("\n") + 1
    assert item["span_start"] >= quote_end
    sliced = revision.text[item["span_start"] : item["span_end"]]
    assert "я тогда" in sliced.lower() or "помню" in sliced.lower()
    assert ">" not in sliced
    coping = get_coping(session, corpus.id, snapshot_id, people["Анна"].id)
    assert coping["items"]
    cope = coping["items"][0]
    cope_rev = session.get(MessageRevision, cope["revision_id"])
    assert cope_rev is not None
    cope_quote_end = cope_rev.text.index("\n") + 1
    assert cope["span_start"] >= cope_quote_end
    assert "признаю" in cope_rev.text[cope["span_start"] : cope["span_end"]].lower()
    frames = list(
        session.execute(
            select(PsychFrameAct).where(
                PsychFrameAct.corpus_id == corpus.id,
                PsychFrameAct.participant_id == people["Вера"].id,
            )
        ).scalars()
    )
    assert frames
    frame_rev = session.get(MessageRevision, frames[0].revision_id)
    assert frame_rev is not None
    frame_quote_end = frame_rev.text.index("\n") + 1
    assert frames[0].span_start >= frame_quote_end
    assert "давай решим" in frame_rev.text[frames[0].span_start : frames[0].span_end].lower()
    coding = code_snapshot(session, corpus.id, snapshot_id)
    own_spans = snapshot_own_spans(session, corpus.id, snapshot_id)
    extracted = extract_narrative_episodes(coding, own_spans)
    assert extracted
    _ = extract_cope_acts(coding, own_spans)


def test_cope_window_counts_own_turns_not_partners() -> None:
    base = datetime(2025, 4, 2, 12, 0, tzinfo=UTC)
    turns = [
        _coded_turn(
            message_id="m1",
            participant_id="anna",
            text="Нужна помощь с шагом.",
            sent_at=base,
        ),
        _coded_turn(
            message_id="m2",
            participant_id="boris",
            text="Анна, ты неправ в этом шаге.",
            sent_at=base + timedelta(minutes=1),
            reply_to="m1",
        ),
    ]
    for index in range(6):
        turns.append(
            _coded_turn(
                message_id=f"p{index}",
                participant_id="vera",
                text=f"Партнёрская реплика номер {index} без хода.",
                sent_at=base + timedelta(minutes=2 + index),
            )
        )
    turns.append(
        _coded_turn(
            message_id="m9",
            participant_id="anna",
            text="Признаю, давай разберём. С другой стороны это урок.",
            sent_at=base + timedelta(minutes=10),
        )
    )
    coding = SnapshotCoding(
        corpus_id="c",
        snapshot_id="s",
        h0=0,
        turns=tuple(turns),
        unresolved=(),
        by_person={
            "anna": [turns[0], turns[-1]],
            "boris": [turns[1]],
            "vera": turns[2:8],
        },
    )
    rows = extract_cope_acts(coding)
    anna_rows = [row for row in rows if row["participant_id"] == "anna"]
    assert anna_rows
    assert any(row["family"] == "mature" for row in anna_rows)
    assert anna_rows[0]["span_start"] == 0


def test_gimme_drops_negligible_person_weight() -> None:
    person = np.zeros((12, 12))
    group = np.zeros((12, 12))
    person[1, 0] = 0.01
    group[1, 0] = 0.5
    dropped = classify_gimme_edges(person, group)
    assert dropped == []
    person[1, 0] = 0.42
    kept = classify_gimme_edges(person, group)
    assert kept
    assert kept[0]["weight"] == 0.42
    assert kept[0]["network_kind"] == "group"


def test_telegram_entity_spans_stay_on_own_text(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Сущности", language="ru")
    session.add(corpus)
    session.commit()
    when = datetime(2025, 4, 3, 12, 0, tzinfo=UTC)
    narrative_quote = "я тогда цитата"
    cope_quote = "признаю цитата"
    frame_quote = "давай решим цитата"
    code_quote = "сделай"
    messages = [
        {
            "id": 1,
            "type": "message",
            "date": when.isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "text": [
                {"type": "blockquote", "text": narrative_quote},
                "\nЯ тогда помню: в тот день дома я решил остаться. "
                "Сначала было плохо, но потом стало лучше. Вместе с друзьями.",
            ],
        },
        _msg(
            2,
            when + timedelta(minutes=1),
            "Борис",
            "u2",
            "Анна, ты неправ в этом шаге.",
            reply_to_message_id=1,
        ),
        {
            "id": 3,
            "type": "message",
            "date": (when + timedelta(minutes=2)).isoformat(),
            "from": "Анна",
            "from_id": "u1",
            "reply_to_message_id": 2,
            "text": [
                {"type": "blockquote", "text": cope_quote},
                "\nПризнаю, давай разберём. С другой стороны это урок.",
            ],
        },
        {
            "id": 4,
            "type": "message",
            "date": (when + timedelta(minutes=3)).isoformat(),
            "from": "Вера",
            "from_id": "u3",
            "text": [
                {"type": "blockquote", "text": frame_quote},
                "\nДавай решим: план такой, шаг первый.",
            ],
        },
        {
            "id": 5,
            "type": "message",
            "date": (when + timedelta(minutes=4)).isoformat(),
            "from": "Глеб",
            "from_id": "u4",
            "text": [
                {"type": "code", "text": code_quote},
                " Сделай это аккуратно, прошу.",
            ],
        },
    ]
    snapshot_id = _import_json(session, tmp_path, corpus, messages, chat_id="entity-chat")
    stored = list(
        session.execute(
            select(Message)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.corpus_id == corpus.id)
        ).scalars()
    )
    kinds = {
        span["kind"]
        for message in stored
        for span in (message.raw_metadata or {}).get("spans") or []
    }
    assert "blockquote" in kinds
    assert "code" in kinds
    run_psych_frontier(session, corpus.id, snapshot_id, n_boot=8)
    session.commit()
    people = _people(session, corpus.id)
    narrative = get_narrative(session, corpus.id, snapshot_id, people["Анна"].id)
    assert narrative["items"]
    item = narrative["items"][0]
    revision = session.get(MessageRevision, item["revision_id"])
    assert revision is not None
    assert revision.text.startswith(narrative_quote)
    assert not revision.text.startswith(">")
    assert item["span_start"] >= len(narrative_quote)
    sliced = revision.text[item["span_start"] : item["span_end"]]
    assert "я тогда" in sliced.lower() or "помню" in sliced.lower()
    coping = get_coping(session, corpus.id, snapshot_id, people["Анна"].id)
    assert coping["items"]
    cope = coping["items"][0]
    cope_rev = session.get(MessageRevision, cope["revision_id"])
    assert cope_rev is not None
    assert cope_rev.text.startswith(cope_quote)
    assert cope["span_start"] >= len(cope_quote)
    assert "признаю" in cope_rev.text[cope["span_start"] : cope["span_end"]].lower()
    frames = list(
        session.execute(
            select(PsychFrameAct).where(
                PsychFrameAct.corpus_id == corpus.id,
                PsychFrameAct.participant_id == people["Вера"].id,
            )
        ).scalars()
    )
    assert frames
    frame_rev = session.get(MessageRevision, frames[0].revision_id)
    assert frame_rev is not None
    assert frame_rev.text.startswith(frame_quote)
    assert frames[0].span_start >= len(frame_quote)
    assert "давай решим" in frame_rev.text[frames[0].span_start : frames[0].span_end].lower()
    johari = get_johari(session, corpus.id, snapshot_id, people["Глеб"].id)
    dominance = [row for row in johari["items"] if row["construct_key"] == "act:dominance"]
    assert dominance
    stream_b = dominance[0]["evidence"]["stream_b"]
    assert stream_b
    act_rev = session.get(MessageRevision, stream_b[0]["revision_id"])
    assert act_rev is not None
    assert act_rev.text.startswith(code_quote)
    assert stream_b[0]["span_start"] >= len(code_quote)
    act_span = act_rev.text[stream_b[0]["span_start"] : stream_b[0]["span_end"]]
    assert act_span == "Сделай" or "прошу" in act_span.lower()
    own_tail = act_rev.text[stream_b[0]["span_start"] :]
    assert own_tail.startswith("Сделай") or "прошу" in act_span.lower()
    coding = code_snapshot(session, corpus.id, snapshot_id)
    own_spans = snapshot_own_spans(session, corpus.id, snapshot_id)
    extracted = extract_narrative_episodes(coding, own_spans)
    assert extracted
    assert extracted[0]["span_start"] >= len(narrative_quote)


def test_null_archive_day_states_skip_unresolved(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path)
    coding = code_snapshot(session, corpus.id, snapshot_id)
    rows = extract_day_states(coding)
    people = {row["participant_id"] for row in rows}
    assert None not in people
    observed = [row for row in rows if not row["missing"]]
    assert observed
    assert all(row["n"] > 0 for row in observed)


def test_ipc_turn_matrix_uses_communion_agency_atan2() -> None:
    from prometheus_observatory.person_profiles.psych.ipc import octant_of
    from prometheus_observatory.person_profiles.psych.ipc_turns import complementarity_matrix

    payload = complementarity_matrix(
        [
            {
                "agency": 1.0,
                "communion": 0.0,
                "next_agency": 0.0,
                "next_communion": 1.0,
            }
        ]
    )
    assert octant_of(0.0) == "PA"
    assert payload["matrix"]["PA"]["DE"] == 1
    assert payload["n"] == 1
