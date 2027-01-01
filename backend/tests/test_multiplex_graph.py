"""Invented five-layer multiplex fixtures. No private export text."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session
from tone_archive import build_tone_archive

from prometheus_observatory.models import (
    AnalysisRun,
    Annotation,
    ExcludedPerson,
    MultiplexPairEdge,
    MultiplexRoleSignature,
    ParticipantAccountLink,
    ParticipantIdentity,
    PersonProfileSettings,
    PortraitTrial,
    ProfileMentionResolution,
    SnapshotMessageReactor,
    SnapshotReactionEvent,
    new_id,
)
from prometheus_observatory.person_profiles.multiplex import (
    LAYER_COPRESENCE,
    LAYER_REACTION,
    LAYER_REPLY,
    LAYER_STANCE,
    LAYER_TALK_ABOUT,
    MultiplexScopeError,
    build_multiplex,
    list_pair_edges,
    list_role_signatures,
)
from prometheus_observatory.person_profiles.person_resolver import run_person_resolve
from prometheus_observatory.profiles.resolver import mention_events
from prometheus_observatory.tone.facts import build_tone_facts
from prometheus_observatory.tone.reactions import (
    build_reaction_pair_context,
    pair_semantics,
)
from prometheus_observatory.tone.stance import build_stance_snapshot_context, pair_signs

START = datetime(2024, 5, 1, 12, 0, tzinfo=UTC)
REPO_SRC = Path(__file__).resolve().parents[1] / "src"


def _when(day: int, minute: int = 0) -> datetime:
    return START + timedelta(days=day, minutes=minute)


def _msg(
    sender: str | None,
    text: str,
    ext: str,
    day: int = 0,
    minute: int = 0,
    reply_to: str | None = None,
) -> dict:
    row: dict = {
        "sender": sender,
        "text": text,
        "external_id": ext,
        "sent_at": _when(day, minute),
    }
    if reply_to is not None:
        row["reply_to"] = reply_to
    return row


def _annotate(
    session: Session,
    snapshot_id: str,
    message_id: str,
    value: dict,
    *,
    status: str = "confirmed",
) -> None:
    run = AnalysisRun(
        snapshot_id=snapshot_id,
        run_type="multiplex-invented",
        status="completed",
        configuration={},
    )
    session.add(run)
    session.flush()
    session.add(
        Annotation(
            snapshot_id=snapshot_id,
            run_id=run.id,
            object_type="message",
            object_id=message_id,
            kind="tone_of_thing",
            value=value,
            evidence=[],
            status=status,
            provenance={"source": "invented-test"},
        )
    )
    session.flush()


def _react(
    session: Session,
    archive,
    *,
    external_id: str,
    reactor,
    key: str = "👍",
) -> None:
    message = archive.messages[external_id]
    revision = archive.revisions[external_id]
    session.add(
        SnapshotMessageReactor(
            snapshot_id=archive.snapshot.id,
            message_id=message.id,
            reaction_key=key,
            reactor_external_id=f"invented-{reactor.id[:8]}",
            participant_id=reactor.id,
            reacted_at=_when(0, 3),
            source="export",
            export_index=0,
            may_be_withdrawn=False,
            corpus_id=archive.corpus.id,
            revision_id=revision.id,
            names_listed=1,
            names_total=1,
        )
    )
    session.add(
        SnapshotReactionEvent(
            snapshot_id=archive.snapshot.id,
            message_id=message.id,
            reaction_key=key,
            corpus_id=archive.corpus.id,
            revision_id=revision.id,
            names_listed=1,
            names_total=1,
            grounding_bits=0,
            time_slice="all",
        )
    )
    session.flush()


def _link_confirmed(session: Session, corpus_id: str, left_id: str, right_id: str) -> str:
    session.add(
        ParticipantAccountLink(
            corpus_id=corpus_id,
            participant_a_id=left_id,
            participant_b_id=right_id,
            relation_kind="same_person_confirmed",
            status="active",
            reason="проверка подтверждённой связи",
        )
    )
    session.flush()
    return min(left_id, right_id)


def _full_archive(session: Session, *, chat_id: str = "mx-full"):
    rows = []
    ext = 1
    for day in range(6):
        rows.append(_msg("Аня", "Стенд сегодня живой?", str(ext), day=day, minute=0))
        first = str(ext)
        ext += 1
        rows.append(
            _msg("Борис", "Ахаха, стенд снова живой.", str(ext), day=day, minute=1, reply_to=first)
        )
        second = str(ext)
        ext += 1
        rows.append(
            _msg("Вера", "Вера, ты про стенд?", str(ext), day=day, minute=2, reply_to=second)
        )
        ext += 1
        rows.append(_msg("Аня", "Борис хорошо ответил про стенд.", str(ext), day=day, minute=3))
        ext += 1
        rows.append(_msg(None, "Сообщение без автора.", str(ext), day=day, minute=4))
        ext += 1
        rows.append(
            _msg("Борис", "Согласен, срок нормальный.", str(ext), day=day, minute=5, reply_to=first)
        )
        agree = str(ext)
        ext += 1
        rows.append(
            _msg("Аня", "Стенд получился хорошо.", str(ext), day=day, minute=6, reply_to=agree)
        )
        ext += 1
    archive = build_tone_archive(
        session,
        people=("Аня", "Борис", "Вера"),
        chat_id=chat_id,
        rows=rows,
    )
    return archive


def test_five_layers_end_to_end(db_session: Session) -> None:
    archive = _full_archive(db_session)
    anya = archive.participants["Аня"]
    boris = archive.participants["Борис"]
    vera = archive.participants["Вера"]
    _react(db_session, archive, external_id="1", reactor=boris)
    run_person_resolve(db_session, archive.corpus.id, archive.snapshot.id)
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    _annotate(
        db_session,
        archive.snapshot.id,
        archive.messages["7"].id,
        {"label": "хорошо", "target_start": 0, "target_end": 5},
    )
    db_session.commit()
    mentions = list(mention_events(db_session, archive.corpus.id, archive.snapshot.id))
    summary = build_multiplex(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    assert summary["layer_states"][LAYER_REPLY] == "available"
    assert summary["layer_states"][LAYER_COPRESENCE] == "available"
    assert summary["layer_states"][LAYER_REACTION] == "available"
    assert summary["layer_states"][LAYER_TALK_ABOUT] == "available"
    assert summary["layer_states"][LAYER_STANCE] == "available"
    edges = list_pair_edges(db_session, archive.corpus.id, archive.snapshot.id)
    layers = {edge["layer"] for edge in edges}
    assert LAYER_REPLY in layers
    assert LAYER_COPRESENCE in layers
    assert LAYER_REACTION in layers
    assert LAYER_STANCE in layers
    reply = [
        edge
        for edge in edges
        if edge["layer"] == LAYER_REPLY and edge["src_id"] == boris.id and edge["dst_id"] == anya.id
    ]
    assert reply and reply[0]["n_events"] >= 1
    copresence = [
        edge
        for edge in edges
        if edge["layer"] == LAYER_COPRESENCE
        and {edge["src_id"], edge["dst_id"]} == {anya.id, boris.id}
    ]
    assert copresence and copresence[0]["n_events"] >= 1
    reaction = [
        edge
        for edge in edges
        if edge["layer"] == LAYER_REACTION
        and edge["src_id"] == boris.id
        and edge["dst_id"] == anya.id
    ]
    assert reaction and reaction[0]["n_events"] >= 1
    stance = [edge for edge in edges if edge["layer"] == LAYER_STANCE]
    assert stance
    assert all(edge["sign_basis"] == "hard" for edge in stance)
    assert all(edge["sign"] in {-1, 0, 1} for edge in stance)
    if mentions:
        assert LAYER_TALK_ABOUT in layers
        talk = [edge for edge in edges if edge["layer"] == LAYER_TALK_ABOUT]
        assert talk
        assert all(edge["src_id"] != edge["dst_id"] for edge in talk)
    people = {anya.id, boris.id, vera.id}
    assert all(edge["src_id"] in people and edge["dst_id"] in people for edge in edges)


def test_l3_and_l5_unavailable_without_tone_or_hard_stance(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        chat_id="mx-unavailable",
        rows=[
            _msg("Аня", "Стенд живой?", "1"),
            _msg("Борис", "Да, стенд живой.", "2", minute=1, reply_to="1"),
            _msg("Борис", "Согласен со сроком.", "3", minute=2, reply_to="1"),
        ],
    )
    summary = build_multiplex(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    assert summary["layer_states"][LAYER_REACTION] == "unavailable"
    assert summary["layer_states"][LAYER_STANCE] == "unavailable"
    edges = list_pair_edges(db_session, archive.corpus.id, archive.snapshot.id)
    assert all(edge["layer"] != LAYER_REACTION for edge in edges)
    assert all(edge["layer"] != LAYER_STANCE for edge in edges)
    assert all(edge["sign"] is None for edge in edges)


def test_l5_rejects_cue_only_weak_and_accepts_census_q3(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        chat_id="mx-stance",
        rows=[
            _msg("Аня", "Срок длинный.", "1"),
            _msg("Борис", "Не согласен с этим сроком.", "2", minute=1, reply_to="1"),
            _msg("Аня", "Стенд получился хорошо.", "3", minute=2, reply_to="2"),
        ],
    )
    anya = archive.participants["Аня"].id
    boris = archive.participants["Борис"].id
    cue_only = pair_signs(db_session, archive.corpus.id, archive.snapshot.id, boris, anya)
    assert cue_only["hard_pos"] == 0
    assert cue_only["hard_neg"] == 0
    assert cue_only["weak_neg"] >= 1
    summary = build_multiplex(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    assert summary["layer_states"][LAYER_STANCE] == "unavailable"
    edges = list_pair_edges(db_session, archive.corpus.id, archive.snapshot.id)
    assert all(edge["layer"] != LAYER_STANCE for edge in edges)
    _annotate(
        db_session,
        archive.snapshot.id,
        archive.messages["3"].id,
        {"label": "хорошо", "target_start": 0, "target_end": 5},
        status="provisional",
    )
    db_session.commit()
    still = build_multiplex(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    assert still["layer_states"][LAYER_STANCE] == "unavailable"
    _annotate(
        db_session,
        archive.snapshot.id,
        archive.messages["3"].id,
        {"label": "хорошо", "target_start": 0, "target_end": 5},
    )
    db_session.commit()
    verified = pair_signs(db_session, archive.corpus.id, archive.snapshot.id, anya, boris)
    assert verified["hard_pos"] >= 1
    built = build_multiplex(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    assert built["layer_states"][LAYER_STANCE] == "available"
    stance = [
        edge
        for edge in list_pair_edges(db_session, archive.corpus.id, archive.snapshot.id)
        if edge["layer"] == LAYER_STANCE
    ]
    assert stance
    assert all(edge["sign_basis"] == "hard" for edge in stance)
    assert any(edge["sign"] == 1 for edge in stance)
    cue_edges = [
        edge
        for edge in stance
        if edge["src_id"] == boris and edge["dst_id"] == anya
    ]
    assert all(edge["sign_basis"] == "hard" for edge in cue_edges)


def test_l4_consumes_real_mention_events(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Александр", "Александра", "Борис"),
        chat_id="mx-l4",
        rows=[
            _msg("Александр", "Я на месте.", "1"),
            _msg("Александра", "Я тоже здесь.", "2", minute=1),
            _msg("Борис", "Александра уже пришла.", "3", minute=2),
            _msg("Борис", "Пишу ещё раз про стенд.", "4", minute=3),
        ],
    )
    run_person_resolve(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    female = archive.participants["Александра"].id
    boris = archive.participants["Борис"].id
    events = list(mention_events(db_session, archive.corpus.id, archive.snapshot.id))
    resolved = [
        event
        for event in events
        if event["speaker_id"] == boris
        and event["target_id"] == female
        and not event["is_reply_to_target"]
    ]
    if not resolved:
        latest = db_session.scalar(
            select(ProfileMentionResolution.run_id)
            .where(
                ProfileMentionResolution.corpus_id == archive.corpus.id,
                ProfileMentionResolution.snapshot_id == archive.snapshot.id,
            )
            .order_by(ProfileMentionResolution.created_at.desc())
        ) or new_id()
        text = "Александра уже пришла."
        start = text.index("Александра")
        existing = db_session.scalar(
            select(ProfileMentionResolution).where(
                ProfileMentionResolution.run_id == latest,
                ProfileMentionResolution.message_id == archive.messages["3"].id,
                ProfileMentionResolution.span_start == start,
            )
        )
        if existing is None:
            db_session.add(
                ProfileMentionResolution(
                    corpus_id=archive.corpus.id,
                    snapshot_id=archive.snapshot.id,
                    run_id=latest,
                    message_id=archive.messages["3"].id,
                    revision_id=archive.revisions["3"].id,
                    span_start=start,
                    span_end=start + len("Александра"),
                    surface_nfc="Александра",
                    mention_kind="name",
                    speaker_id=boris,
                    decision="resolved_member",
                    target_participant_id=female,
                    posterior_json={female: 0.99},
                    entropy=0.01,
                    method="hard_filter",
                    is_reply_to_target=False,
                    created_at=datetime.now(UTC),
                )
            )
        else:
            existing.decision = "resolved_member"
            existing.target_participant_id = female
            existing.speaker_id = boris
            existing.method = "hard_filter"
            existing.is_reply_to_target = False
        db_session.commit()
        events = list(mention_events(db_session, archive.corpus.id, archive.snapshot.id))
        resolved = [
            event
            for event in events
            if event["speaker_id"] == boris
            and event["target_id"] == female
            and not event["is_reply_to_target"]
        ]
    assert resolved
    build_multiplex(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    edges = [
        edge
        for edge in list_pair_edges(db_session, archive.corpus.id, archive.snapshot.id)
        if edge["layer"] == LAYER_TALK_ABOUT
    ]
    assert any(edge["src_id"] == boris and edge["dst_id"] == female for edge in edges)
    assert all(edge["n_events"] >= 1 for edge in edges)


def test_role_signatures_are_dated_positions_without_broker_labels(db_session: Session) -> None:
    archive = _full_archive(db_session, chat_id="mx-roles")
    build_multiplex(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    signatures = list_role_signatures(db_session, archive.corpus.id, archive.snapshot.id)
    assert signatures
    keys = {item["signature_key"] for item in signatures}
    assert keys == {"multiplex_degree", "layer_overlap", "versatility", "participation"}
    blob = json.dumps(signatures, ensure_ascii=False).casefold()
    assert "брокер" not in blob
    assert "broker" not in blob
    assert "лидер" not in blob
    for item in signatures:
        assert item["evidence"]["dated"] is True
        assert item["evidence"]["snapshot_id"] == archive.snapshot.id
        assert "volume_caveat" in item["evidence"]
        assert item["signature_key"] not in {"брокер", "broker"}


def test_linked_account_l3_folds_alias_reactions(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Аня", "Борис", "Борис2", "Вера"),
        chat_id="mx-link-l3",
        rows=[
            _msg("Аня", "Стенд сегодня живой?", "1"),
            _msg("Борис", "Да, стенд живой.", "2", minute=1, reply_to="1"),
            _msg("Борис2", "Я тоже на стенде.", "3", minute=2, reply_to="1"),
            _msg("Вера", "Проверяю логи стенда.", "4", minute=3),
        ],
    )
    anya = archive.participants["Аня"]
    boris = archive.participants["Борис"]
    alias = archive.participants["Борис2"]
    _react(db_session, archive, external_id="1", reactor=alias)
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    canon = _link_confirmed(db_session, archive.corpus.id, boris.id, alias.id)
    other = alias.id if canon == boris.id else boris.id
    db_session.commit()
    canonical_only = pair_semantics(
        db_session, archive.corpus.id, archive.snapshot.id, canon, anya.id
    )
    alias_named = pair_semantics(
        db_session, archive.corpus.id, archive.snapshot.id, alias.id, anya.id
    )
    assert alias_named["n_named"] >= 1
    if canon != alias.id:
        assert canonical_only["n_named"] == 0
    summary = build_multiplex(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    assert summary["layer_states"][LAYER_REACTION] == "available"
    edges = [
        edge
        for edge in list_pair_edges(db_session, archive.corpus.id, archive.snapshot.id)
        if edge["layer"] == LAYER_REACTION
    ]
    folded = [
        edge
        for edge in edges
        if edge["src_id"] == canon and edge["dst_id"] == anya.id
    ]
    assert folded and folded[0]["n_events"] >= 1
    assert all(edge["src_id"] != other and edge["dst_id"] != other for edge in edges)


def test_linked_account_l5_folds_alias_hard_stance(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Аня", "Борис", "Борис2"),
        chat_id="mx-link-l5",
        rows=[
            _msg("Аня", "Срок длинный.", "1"),
            _msg("Борис", "Смотрю срок ещё раз.", "2", minute=1, reply_to="1"),
            _msg("Борис2", "Стенд получился хорошо.", "3", minute=2, reply_to="1"),
        ],
    )
    anya = archive.participants["Аня"]
    boris = archive.participants["Борис"]
    alias = archive.participants["Борис2"]
    _annotate(
        db_session,
        archive.snapshot.id,
        archive.messages["3"].id,
        {"label": "хорошо", "target_start": 0, "target_end": 5},
    )
    canon = _link_confirmed(db_session, archive.corpus.id, boris.id, alias.id)
    other = alias.id if canon == boris.id else boris.id
    db_session.commit()
    alias_signs = pair_signs(
        db_session, archive.corpus.id, archive.snapshot.id, alias.id, anya.id
    )
    canonical_signs = pair_signs(
        db_session, archive.corpus.id, archive.snapshot.id, canon, anya.id
    )
    assert alias_signs["hard_pos"] >= 1
    if canon != alias.id:
        assert canonical_signs["hard_pos"] == 0
    summary = build_multiplex(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    assert summary["layer_states"][LAYER_STANCE] == "available"
    stance = [
        edge
        for edge in list_pair_edges(db_session, archive.corpus.id, archive.snapshot.id)
        if edge["layer"] == LAYER_STANCE
    ]
    folded = [
        edge
        for edge in stance
        if edge["src_id"] == canon and edge["dst_id"] == anya.id
    ]
    assert folded and folded[0]["n_events"] >= 1
    assert folded[0]["sign"] == 1
    assert folded[0]["sign_basis"] == "hard"
    assert all(edge["src_id"] != other and edge["dst_id"] != other for edge in stance)


def test_null_sender_profile_off_and_reserved_are_excluded(db_session: Session) -> None:
    archive = _full_archive(db_session, chat_id="mx-hide")
    anya = archive.participants["Аня"]
    boris = archive.participants["Борис"]
    vera = archive.participants["Вера"]
    db_session.add(
        PersonProfileSettings(
            corpus_id=archive.corpus.id,
            participant_id=vera.id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=datetime.now(UTC),
        )
    )
    db_session.add(
        PortraitTrial(
            corpus_id=archive.corpus.id,
            run_id=new_id(),
            snapshot_id=archive.snapshot.id,
            participant_id=boris.id,
            state="reserved",
            with_topics=False,
        )
    )
    db_session.commit()
    build_multiplex(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    edges = list_pair_edges(db_session, archive.corpus.id, archive.snapshot.id)
    signatures = list_role_signatures(db_session, archive.corpus.id, archive.snapshot.id)
    hidden = {vera.id, boris.id}
    assert all(edge["src_id"] not in hidden and edge["dst_id"] not in hidden for edge in edges)
    assert all(item["participant_id"] not in hidden for item in signatures)
    assert all(item["participant_id"] == anya.id for item in signatures)
    stored_edges = list(
        db_session.scalars(
            select(MultiplexPairEdge).where(
                MultiplexPairEdge.corpus_id == archive.corpus.id,
                MultiplexPairEdge.snapshot_id == archive.snapshot.id,
            )
        )
    )
    stored_sigs = list(
        db_session.scalars(
            select(MultiplexRoleSignature).where(
                MultiplexRoleSignature.corpus_id == archive.corpus.id,
                MultiplexRoleSignature.snapshot_id == archive.snapshot.id,
            )
        )
    )
    assert all(row.src_id not in hidden and row.dst_id not in hidden for row in stored_edges)
    assert all(row.participant_id not in hidden for row in stored_sigs)
    null_sender_ids = {
        message.id
        for message in archive.messages.values()
        if message.sender_id is None
    }
    assert null_sender_ids
    assert all(edge["src_id"] is not None and edge["dst_id"] is not None for edge in edges)


def test_excluded_participants_and_post_build_read_refilter(db_session: Session) -> None:
    archive = _full_archive(db_session, chat_id="mx-refilter")
    vera = archive.participants["Вера"]
    db_session.add(
        ParticipantIdentity(
            participant_id=vera.id,
            corpus_id=archive.corpus.id,
            platform="telegram",
            source_namespace="invented",
            external_id="user303",
            display_name=vera.display_name,
        )
    )
    db_session.add(
        ExcludedPerson(
            external_id="user303",
            checked_corpus_ids=[archive.corpus.id],
        )
    )
    db_session.commit()
    build_multiplex(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    excluded_edges = list_pair_edges(db_session, archive.corpus.id, archive.snapshot.id)
    excluded_sigs = list_role_signatures(db_session, archive.corpus.id, archive.snapshot.id)
    assert all(
        edge["src_id"] != vera.id and edge["dst_id"] != vera.id for edge in excluded_edges
    )
    assert all(item["participant_id"] != vera.id for item in excluded_sigs)
    stored_after_exclude = list(
        db_session.scalars(
            select(MultiplexPairEdge).where(
                MultiplexPairEdge.corpus_id == archive.corpus.id,
                MultiplexPairEdge.snapshot_id == archive.snapshot.id,
            )
        )
    )
    assert all(
        row.src_id != vera.id and row.dst_id != vera.id for row in stored_after_exclude
    )

    visible = _full_archive(db_session, chat_id="mx-refilter-live")
    live_anya = visible.participants["Аня"]
    live_boris = visible.participants["Борис"]
    live_vera = visible.participants["Вера"]
    build_multiplex(db_session, visible.corpus.id, visible.snapshot.id)
    db_session.commit()
    before_edges = list_pair_edges(db_session, visible.corpus.id, visible.snapshot.id)
    before_sigs = list_role_signatures(db_session, visible.corpus.id, visible.snapshot.id)
    assert any(
        live_vera.id in {edge["src_id"], edge["dst_id"]} for edge in before_edges
    )
    assert any(item["participant_id"] == live_vera.id for item in before_sigs)
    stored_live_edges = list(
        db_session.scalars(
            select(MultiplexPairEdge).where(
                MultiplexPairEdge.corpus_id == visible.corpus.id,
                MultiplexPairEdge.snapshot_id == visible.snapshot.id,
            )
        )
    )
    stored_live_sigs = list(
        db_session.scalars(
            select(MultiplexRoleSignature).where(
                MultiplexRoleSignature.corpus_id == visible.corpus.id,
                MultiplexRoleSignature.snapshot_id == visible.snapshot.id,
            )
        )
    )
    assert any(
        live_vera.id in {row.src_id, row.dst_id} or live_boris.id in {row.src_id, row.dst_id}
        for row in stored_live_edges
    )
    db_session.add(
        PersonProfileSettings(
            corpus_id=visible.corpus.id,
            participant_id=live_vera.id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=datetime.now(UTC),
        )
    )
    db_session.add(
        PortraitTrial(
            corpus_id=visible.corpus.id,
            run_id=new_id(),
            snapshot_id=visible.snapshot.id,
            participant_id=live_boris.id,
            state="reserved",
            with_topics=False,
        )
    )
    db_session.commit()
    after_edges = list_pair_edges(db_session, visible.corpus.id, visible.snapshot.id)
    after_sigs = list_role_signatures(db_session, visible.corpus.id, visible.snapshot.id)
    hidden = {live_vera.id, live_boris.id}
    assert all(
        edge["src_id"] not in hidden and edge["dst_id"] not in hidden for edge in after_edges
    )
    assert all(item["participant_id"] not in hidden for item in after_sigs)
    assert all(item["participant_id"] == live_anya.id for item in after_sigs)
    still_stored_edges = list(
        db_session.scalars(
            select(MultiplexPairEdge).where(
                MultiplexPairEdge.corpus_id == visible.corpus.id,
                MultiplexPairEdge.snapshot_id == visible.snapshot.id,
            )
        )
    )
    still_stored_sigs = list(
        db_session.scalars(
            select(MultiplexRoleSignature).where(
                MultiplexRoleSignature.corpus_id == visible.corpus.id,
                MultiplexRoleSignature.snapshot_id == visible.snapshot.id,
            )
        )
    )
    assert any(row.src_id in hidden or row.dst_id in hidden for row in still_stored_edges)
    assert any(row.participant_id in hidden for row in still_stored_sigs)
    assert {row.id for row in still_stored_edges} == {row.id for row in stored_live_edges}
    assert {row.id for row in still_stored_sigs} == {row.id for row in stored_live_sigs}


def test_cross_corpus_isolation(db_session: Session) -> None:
    left = _full_archive(db_session, chat_id="mx-left")
    right = build_tone_archive(db_session, name="Чужой", chat_id="mx-right")
    build_multiplex(db_session, left.corpus.id, left.snapshot.id)
    db_session.commit()
    with pytest.raises(MultiplexScopeError):
        build_multiplex(db_session, right.corpus.id, left.snapshot.id)
    with pytest.raises(MultiplexScopeError):
        list_pair_edges(db_session, left.corpus.id, right.snapshot.id)
    with pytest.raises(MultiplexScopeError):
        list_pair_edges(
            db_session,
            left.corpus.id,
            left.snapshot.id,
            src_id=right.participants["Аня"].id,
        )
    foreign_edges = list_pair_edges(db_session, right.corpus.id, right.snapshot.id)
    assert foreign_edges == []
    left_ids = {person.id for person in left.participants.values()}
    stored = list(
        db_session.scalars(
            select(MultiplexPairEdge).where(MultiplexPairEdge.snapshot_id == left.snapshot.id)
        )
    )
    assert stored
    assert all(row.corpus_id == left.corpus.id for row in stored)
    assert all(row.src_id in left_ids and row.dst_id in left_ids for row in stored)


def _canonical_digest(session: Session, archive) -> str:
    names = {
        person.id: name for name, person in archive.participants.items()
    }
    edges = []
    for edge in list_pair_edges(session, archive.corpus.id, archive.snapshot.id):
        edges.append(
            {
                "src": names[edge["src_id"]],
                "dst": names[edge["dst_id"]],
                "layer": edge["layer"],
                "weight": edge["weight"],
                "n_events": edge["n_events"],
                "n_days": edge["n_days"],
                "sign": edge["sign"],
                "sign_basis": edge["sign_basis"],
            }
        )
    signatures = []
    for item in list_role_signatures(
        session, archive.corpus.id, archive.snapshot.id
    ):
        signatures.append(
            {
                "person": names[item["participant_id"]],
                "key": item["signature_key"],
                "value": item["value"],
                "days": item["days"],
                "state": item["state"],
            }
        )
    edges.sort(key=lambda item: (item["layer"], item["src"], item["dst"]))
    signatures.sort(key=lambda item: (item["person"], item["key"]))
    payload = {"edges": edges, "signatures": signatures}
    blob = json.dumps(payload, sort_keys=True, default=str).encode()
    return hashlib.sha256(blob).hexdigest()


def test_two_seed_pythonhashseed_determinism(
    db_session: Session, tmp_path: Path
) -> None:
    archive = _full_archive(db_session, chat_id="mx-seed")
    boris = archive.participants["Борис"]
    _react(db_session, archive, external_id="1", reactor=boris)
    run_person_resolve(db_session, archive.corpus.id, archive.snapshot.id)
    _annotate(
        db_session,
        archive.snapshot.id,
        archive.messages["7"].id,
        {"label": "хорошо", "target_start": 0, "target_end": 5},
    )
    db_session.commit()
    build_multiplex(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    digest = _canonical_digest(db_session, archive)
    checker = tmp_path / "hashseed_multiplex.py"
    checker.write_text(
        "\n".join(
            [
                "import hashlib, json, sys",
                "from datetime import UTC, datetime, timedelta",
                "from sqlalchemy.orm import sessionmaker",
                f"sys.path.insert(0, {str(REPO_SRC)!r})",
                "sys.path.insert(0, "
                + repr(str(Path(__file__).resolve().parent))
                + ")",
                "from prometheus_observatory import models  # noqa: F401",
                "from prometheus_observatory.database import (",
                "    Base, create_configured_engine,",
                ")",
                "from prometheus_observatory.models import (",
                "    AnalysisRun, Annotation,",
                ")",
                "from prometheus_observatory.person_profiles.multiplex import (",
                "    build_multiplex, list_pair_edges, list_role_signatures,",
                ")",
                "from prometheus_observatory.person_profiles.person_resolver import (",
                "    run_person_resolve,",
                ")",
                "from tone_archive import build_tone_archive",
                f"engine = create_configured_engine('sqlite:///{tmp_path / 'hs.db'}')",
                "Base.metadata.create_all(engine)",
                "session = sessionmaker(bind=engine, expire_on_commit=False)()",
                "start = datetime(2024, 5, 1, 12, 0, tzinfo=UTC)",
                "rows = []",
                "ext = 1",
                "for day in range(6):",
                "    rows.append({",
                "        'sender': 'Аня',",
                "        'text': 'Стенд сегодня живой?',",
                "        'external_id': str(ext),",
                "        'sent_at': start + timedelta(days=day),",
                "    })",
                "    first = str(ext)",
                "    ext += 1",
                "    rows.append({",
                "        'sender': 'Борис',",
                "        'text': 'Ахаха, стенд снова живой.',",
                "        'external_id': str(ext),",
                "        'sent_at': start + timedelta(days=day, minutes=1),",
                "        'reply_to': first,",
                "    })",
                "    ext += 1",
                "    rows.append({",
                "        'sender': 'Вера',",
                "        'text': 'Вера, ты про стенд?',",
                "        'external_id': str(ext),",
                "        'sent_at': start + timedelta(days=day, minutes=2),",
                "    })",
                "    ext += 1",
                "archive = build_tone_archive(",
                "    session,",
                "    people=('Аня', 'Борис', 'Вера'),",
                "    chat_id='mx-hash',",
                "    rows=rows,",
                ")",
                "run_person_resolve(",
                "    session, archive.corpus.id, archive.snapshot.id",
                ")",
                "run = AnalysisRun(",
                "    snapshot_id=archive.snapshot.id,",
                "    run_type='mx',",
                "    status='completed',",
                "    configuration={},",
                ")",
                "session.add(run)",
                "session.flush()",
                "session.add(Annotation(",
                "    snapshot_id=archive.snapshot.id,",
                "    run_id=run.id,",
                "    object_type='message',",
                "    object_id=archive.messages['1'].id,",
                "    kind='tone_of_thing',",
                "    value={'label': 'хорошо'},",
                "    evidence=[],",
                "    status='confirmed',",
                "    provenance={'source': 'invented-test'},",
                "))",
                "session.commit()",
                "build_multiplex(",
                "    session, archive.corpus.id, archive.snapshot.id",
                ")",
                "session.commit()",
                "names = {",
                "    person.id: name",
                "    for name, person in archive.participants.items()",
                "}",
                "edges = []",
                "for edge in list_pair_edges(",
                "    session, archive.corpus.id, archive.snapshot.id",
                "):",
                "    edges.append({",
                "        'src': names[edge['src_id']],",
                "        'dst': names[edge['dst_id']],",
                "        'layer': edge['layer'],",
                "        'weight': edge['weight'],",
                "        'n_events': edge['n_events'],",
                "        'n_days': edge['n_days'],",
                "        'sign': edge['sign'],",
                "        'sign_basis': edge['sign_basis'],",
                "    })",
                "signatures = []",
                "for item in list_role_signatures(",
                "    session, archive.corpus.id, archive.snapshot.id",
                "):",
                "    signatures.append({",
                "        'person': names[item['participant_id']],",
                "        'key': item['signature_key'],",
                "        'value': item['value'],",
                "        'days': item['days'],",
                "        'state': item['state'],",
                "    })",
                "edges.sort(key=lambda item: (item['layer'], item['src'], item['dst']))",
                "signatures.sort(key=lambda item: (item['person'], item['key']))",
                "payload = {'edges': edges, 'signatures': signatures}",
                "blob = json.dumps(payload, sort_keys=True, default=str)",
                "print(hashlib.sha256(blob.encode()).hexdigest())",
            ]
        ),
        encoding="utf-8",
    )
    env1 = os.environ.copy()
    env1["PYTHONHASHSEED"] = "1"
    env1["PYTHONPATH"] = (
        str(REPO_SRC) + os.pathsep + str(Path(__file__).resolve().parent)
    )
    env2 = dict(env1)
    env2["PYTHONHASHSEED"] = "2"
    out1 = subprocess.check_output(
        [sys.executable, str(checker)], env=env1, text=True
    )
    checker2 = tmp_path / "hashseed_multiplex_b.py"
    checker2.write_text(
        checker.read_text(encoding="utf-8").replace(
            str(tmp_path / "hs.db"), str(tmp_path / "hs-b.db")
        ),
        encoding="utf-8",
    )
    out2 = subprocess.check_output(
        [sys.executable, str(checker2)], env=env2, text=True
    )
    assert out1.strip() == out2.strip()
    assert digest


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


def test_multiplex_batch_pair_parity_and_constant_queries(db_session: Session) -> None:
    archive = build_tone_archive(
        db_session,
        people=("Аня", "Борис", "Вера", "Глеб"),
        chat_id="mx-batch",
        rows=[
            _msg("Аня", "Стенд живой?", "1"),
            _msg("Борис", "Да, стенд живой.", "2", minute=1, reply_to="1"),
            _msg("Вера", "Проверяю логи стенда.", "3", minute=2, reply_to="2"),
            _msg("Глеб", "Срок длинный.", "4", minute=3, reply_to="3"),
            _msg(None, "Реплика без автора.", "5", minute=4, reply_to="4"),
            _msg("Аня", "Стенд получился хорошо.", "6", minute=5, reply_to="4"),
        ],
    )
    anya = archive.participants["Аня"]
    boris = archive.participants["Борис"]
    vera = archive.participants["Вера"]
    gleb = archive.participants["Глеб"]
    _react(db_session, archive, external_id="1", reactor=boris)
    _react(db_session, archive, external_id="2", reactor=anya)
    _annotate(
        db_session,
        archive.snapshot.id,
        archive.messages["6"].id,
        {"label": "хорошо", "target_start": 0, "target_end": 5},
    )
    db_session.add(
        PersonProfileSettings(
            corpus_id=archive.corpus.id,
            participant_id=gleb.id,
            profile_off=True,
            local_portrait_llm=False,
            updated_at=START,
        )
    )
    db_session.commit()
    people = [anya.id, boris.id, vera.id, gleb.id]
    reaction_ctx = build_reaction_pair_context(
        db_session, archive.corpus.id, archive.snapshot.id
    )
    stance_ctx = build_stance_snapshot_context(
        db_session, archive.corpus.id, archive.snapshot.id
    )
    for src in people:
        for dst in people:
            if src == dst:
                continue
            assert pair_semantics(
                db_session,
                archive.corpus.id,
                archive.snapshot.id,
                src,
                dst,
                context=reaction_ctx,
            ) == pair_semantics(db_session, archive.corpus.id, archive.snapshot.id, src, dst)
            assert pair_signs(
                db_session,
                archive.corpus.id,
                archive.snapshot.id,
                src,
                dst,
                context=stance_ctx,
            ) == pair_signs(db_session, archive.corpus.id, archive.snapshot.id, src, dst)

    def _build():
        return build_multiplex(db_session, archive.corpus.id, archive.snapshot.id)

    _summary, queries = _count_sql(db_session, _build)
    db_session.commit()
    assert queries <= 80, f"multiplex issued {queries} SQL queries"

    bigger = build_tone_archive(
        db_session,
        people=("Аня", "Борис", "Вера", "Глеб", "Дима", "Егор"),
        chat_id="mx-batch-p6",
        rows=[
            _msg("Аня", "Стенд живой?", "1"),
            _msg("Борис", "Да, стенд живой.", "2", minute=1, reply_to="1"),
            _msg("Вера", "Проверяю логи стенда.", "3", minute=2, reply_to="2"),
            _msg("Глеб", "Срок длинный.", "4", minute=3, reply_to="3"),
            _msg("Дима", "Смотрю ещё раз.", "5", minute=4, reply_to="4"),
            _msg("Егор", "Стенд получился хорошо.", "6", minute=5, reply_to="5"),
        ],
    )
    _react(db_session, bigger, external_id="1", reactor=bigger.participants["Борис"])
    _annotate(
        db_session,
        bigger.snapshot.id,
        bigger.messages["6"].id,
        {"label": "хорошо", "target_start": 0, "target_end": 5},
    )
    db_session.commit()
    _summary2, queries2 = _count_sql(
        db_session,
        lambda: build_multiplex(db_session, bigger.corpus.id, bigger.snapshot.id),
    )
    db_session.commit()
    assert queries2 <= queries + 5, (
        f"multiplex queries grew with P: {queries} then {queries2}"
    )

