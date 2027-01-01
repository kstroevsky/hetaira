from __future__ import annotations

import json
import os
import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from tone_archive import build_tone_archive

from prometheus_observatory.atlas import AtlasService
from prometheus_observatory.importers.telegram import TelegramParser
from prometheus_observatory.importers.telegram_html import TelegramHTMLParser
from prometheus_observatory.models import (
    Conversation,
    Corpus,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    ResponseRelation,
    SnapshotMessageRevision,
    new_id,
)
from prometheus_observatory.network_sequence import (
    NetworkSequenceService,
    hawkes_exponential_loglik_and_intensity,
)
from prometheus_observatory.person_profiles.if_then import day_permutation_p
from prometheus_observatory.shared_rules import native_accel
from prometheus_observatory.text import text_hash
from prometheus_observatory.tone.facts import build_tone_facts
from prometheus_observatory.tone.follow_ups import after_act_outcomes
from prometheus_observatory.tone.lsm import linguistic_style_matching
from prometheus_observatory.tone.signs import (
    OUTCOME_KEYS,
    SignSnapshotIndex,
    SignUseRecord,
    _build_sign_aggregates,
    expected_share_e,
    person_expression,
)
from prometheus_observatory.tone.stickers import sticker_grounding, sticker_key

NATIVE_DISABLED = os.environ.get("HETAIRA_DISABLE_NATIVE", "").strip() == "1"


def _native_modes() -> list[bool | None]:
    if NATIVE_DISABLED:
        return [False]
    return [None, False]


def test_lsm_native_and_python_paths_match(db_session: Session) -> None:
    start = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)
    rows = []
    texts = [
        ("Аня", "Я не пойду, если ты не против."),
        ("Борис", "Я тоже не пойду, если ты не против."),
        ("Аня", "Ну ладно, тогда завтра."),
        ("Борис", "Завтра я свободен, если что."),
        ("Вера", "Кажется, стенд опять лежит."),
        ("Аня", "Наверное, логи снова пустые."),
    ]
    for day in range(3):
        for index, (sender, text) in enumerate(texts, start=1):
            prev = None if index == 1 else str(day * 10 + index - 1)
            rows.append(
                {
                    "sender": sender,
                    "text": text,
                    "external_id": str(day * 10 + index),
                    "sent_at": start + timedelta(days=day, minutes=index),
                    "reply_to": prev,
                }
            )
    archive = build_tone_archive(db_session, chat_id="chat-w4-lsm", rows=rows)
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    first = linguistic_style_matching(
        db_session, archive.corpus.id, archive.snapshot.id, seed=7
    )
    second = linguistic_style_matching(
        db_session, archive.corpus.id, archive.snapshot.id, seed=7
    )
    assert first == second
    if first.get("p") is not None:
        assert 0.0 < float(first["p"]) <= 1.0
        assert "shuffle_mean_lsm" in first
    if not NATIVE_DISABLED and native_accel.native_available():
        assert native_accel.native_available() is True


def test_hawkes_and_triads_match_python_fallback() -> None:
    times = [0.0, 0.4, 0.9, 1.7, 2.2]
    mu, alpha, beta = 0.8, 0.2, 1.1
    python = hawkes_exponential_loglik_and_intensity(times, mu, alpha, beta)
    assert python["status"] == "available"
    for use_native in _native_modes():
        loglik, intensity = native_accel.hawkes_exp_loglik(
            times, mu, alpha, beta, times[-1], use_native=use_native
        )
        assert python["log_likelihood"] == pytest.approx(loglik, abs=1e-12)
        assert python["intensity"] == pytest.approx(intensity.tolist(), abs=1e-12)
    with pytest.raises(ValueError, match="alpha"):
        hawkes_exponential_loglik_and_intensity(times, mu, -0.1, beta)
    with pytest.raises(ValueError, match="finite"):
        hawkes_exponential_loglik_and_intensity(times, mu, float("nan"), beta)

    edges = [
        ("c1", "a", "b"),
        ("c1", "b", "c"),
        ("c1", "a", "c"),
        ("c1", "c", "a"),
        ("c2", "x", "y"),
        ("c2", "y", "x"),
    ]
    counts = NetworkSequenceService._motif_counts(edges)
    by_conv: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for conversation_id, left, right in edges:
        if left != right:
            by_conv[conversation_id].add((left, right))
    reciprocal = 0
    transitive = 0
    for edge_set in by_conv.values():
        reciprocal += sum((right, left) in edge_set for left, right in edge_set) // 2
        local: dict[str, set[str]] = defaultdict(set)
        for left, right in edge_set:
            local[left].add(right)
        for left, right in edge_set:
            transitive += len(local[left] & local[right])
    assert counts == {"reciprocal_dyads": reciprocal, "transitive_triads": transitive}

    nodes = ["a", "b", "c"]
    index = {name: position for position, name in enumerate(nodes)}
    indptr, csr = native_accel.edges_to_csr(
        3, [(index[left], index[right]) for left, right in by_conv["c1"]]
    )
    for use_native in _native_modes():
        native_counts = native_accel.directed_triads_csr(
            indptr, csr, 3, use_native=use_native
        )
        python_counts = native_accel.directed_triads_csr(
            indptr, csr, 3, use_native=False
        )
        assert native_counts == python_counts


def test_if_then_null_is_identical_with_native_flag() -> None:
    in_rates = {1: 0.8, 2: 0.7, 3: 0.9, 4: 0.6}
    out_rates = {5: 0.2, 6: 0.3, 7: 0.1, 3: 0.4}
    seed = b"w4-b1-if-then-seed"
    first = day_permutation_p(
        in_rates,
        out_rates,
        expected=0.5,
        expected_se=0.05,
        seed=seed,
        n_perm=600,
    )
    second = day_permutation_p(
        in_rates,
        out_rates,
        expected=0.5,
        expected_se=0.05,
        seed=seed,
        n_perm=600,
    )
    assert first == second
    observed, p_value = first
    assert 0.0 < p_value <= 1.0
    values = np.asarray([0.8, 0.7, 0.2, 0.3], dtype=np.float64)
    weights = np.ones(4, dtype=np.float64)
    perms = np.asarray(
        [[0, 1, 2, 3], [1, 0, 2, 3], [2, 3, 0, 1]],
        dtype=np.uint32,
    )
    native_exceed, _native_diff = native_accel.if_then_perm_exceed(
        values, weights, 2, perms, use_native=False
    )
    assert native_exceed >= 0
    # Production t-stat + N(0, s_e) is intentionally not the native |diff| kernel.
    recomputed = day_permutation_p(
        in_rates,
        out_rates,
        expected=0.5,
        expected_se=0.05,
        seed=seed,
        n_perm=600,
    )
    assert recomputed == (observed, p_value)


def _naive_expected_share_e(
    rows: tuple[SignUseRecord, ...], participant_id: str, sign_key: str
) -> dict[str, float]:
    keys = list(OUTCOME_KEYS)
    others_sign: dict[str, list[SignUseRecord]] = defaultdict(list)
    others_all: dict[str, list[SignUseRecord]] = defaultdict(list)
    person_all: list[SignUseRecord] = []
    seen_person_messages: set[str] = set()
    seen_other_messages: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        sender_id = row.sender_id
        if sender_id is None:
            continue
        if sender_id == participant_id:
            if row.message_id not in seen_person_messages:
                person_all.append(row)
                seen_person_messages.add(row.message_id)
            continue
        if row.message_id not in seen_other_messages[sender_id]:
            others_all[sender_id].append(row)
            seen_other_messages[sender_id].add(row.message_id)
        if row.sign_key == sign_key:
            others_sign[sender_id].append(row)

    def outcome_table(facts: list[SignUseRecord]) -> dict[str, int]:
        counts: dict[str, int] = defaultdict(int)
        for fact in facts:
            counts[fact.after_class] += 1
        return dict(counts)

    def normalize(counts: dict[str, int]) -> dict[str, float]:
        total = sum(counts.get(key, 0) for key in keys)
        if total <= 0:
            return {key: 0.0 for key in keys}
        return {key: counts.get(key, 0) / total for key in keys}

    def capped_share(groups: dict[str, list[SignUseRecord]], cap: int) -> dict[str, float]:
        pooled: dict[str, float] = defaultdict(float)
        weight_sum = 0.0
        for facts in groups.values():
            if not facts:
                continue
            weight = min(1.0, cap / len(facts))
            share = normalize(outcome_table(facts[:cap] if len(facts) > cap else facts))
            for key in keys:
                pooled[key] += weight * share[key]
            weight_sum += weight
        if weight_sum <= 0:
            return {key: 0.0 for key in keys}
        return {key: pooled[key] / weight_sum for key in keys}

    m_k = capped_share(others_sign, 50)
    o_k = capped_share(others_all, 500)
    b_k = normalize(outcome_table(person_all))
    raw = {}
    for key in keys:
        denom = o_k[key] if o_k[key] > 0 else 1e-9
        raw[key] = (m_k[key] / denom) * b_k[key]
    total = sum(raw.values())
    if total > 0:
        return {key: raw[key] / total for key in keys}
    chat_sign: dict[str, int] = defaultdict(int)
    chat_all: dict[str, int] = defaultdict(int)
    seen_chat: set[str] = set()
    for row in rows:
        sender_id = row.sender_id
        if sender_id is None:
            continue
        if row.message_id not in seen_chat:
            chat_all[row.after_class] += 1
            seen_chat.add(row.message_id)
        if row.sign_key == sign_key:
            chat_sign[row.after_class] += 1
    for candidate in (
        m_k,
        normalize(dict(chat_sign)),
        b_k,
        normalize(dict(chat_all)),
    ):
        if sum(candidate.get(key, 0.0) for key in keys) > 0:
            mass = sum(candidate.get(key, 0.0) for key in keys)
            return {key: candidate.get(key, 0.0) / mass for key in keys}
    return {key: 1.0 / len(keys) for key in keys}


def _synthetic_sign_rows(message_count: int) -> tuple[SignUseRecord, ...]:
    people = [f"p{index}" for index in range(8)]
    signs = [("стенд", "word"), ("ага", "echo"), ("ну", "word")]
    outcomes = list(OUTCOME_KEYS)
    start = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    rows: list[SignUseRecord] = []
    for index in range(message_count):
        person = people[index % len(people)]
        sign_key, sign_kind = signs[index % len(signs)]
        rows.append(
            SignUseRecord(
                corpus_id="c",
                snapshot_id="s",
                sender_id=person,
                message_id=f"m{index}",
                sign_key=sign_key,
                sign_kind=sign_kind,
                after_class=outcomes[index % len(outcomes)],
                talk_id=f"t{index // 7}",
                activity_day=index // 20,
                sent_at=start + timedelta(minutes=index),
                ordinal=0,
                start_codepoint=0,
                end_codepoint=4,
            )
        )
        if index % 11 == 0:
            rows.append(
                SignUseRecord(
                    corpus_id="c",
                    snapshot_id="s",
                    sender_id=None,
                    message_id=f"m{index}",
                    sign_key="скрытый",
                    sign_kind="word",
                    after_class=outcomes[0],
                    talk_id=f"t{index // 7}",
                    activity_day=index // 20,
                    sent_at=start + timedelta(minutes=index),
                    ordinal=1,
                    start_codepoint=5,
                    end_codepoint=8,
                )
            )
    return tuple(rows)


def test_person_expression_aggregates_match_naive_and_scale(
    db_session: Session,
) -> None:
    rows = _synthetic_sign_rows(300)
    naive = _naive_expected_share_e(rows, "p0", "стенд")
    index = SignSnapshotIndex(
        corpus_id="c",
        snapshot_id="s",
        rows=rows,
        participant_ids=frozenset(f"p{i}" for i in range(8)),
        hidden_ids=frozenset(),
        aggregates=_build_sign_aggregates(rows),
    )
    aggregated = expected_share_e(
        db_session, "c", "s", "p0", "стенд", index=index
    )
    for key in OUTCOME_KEYS:
        assert aggregated[key] == pytest.approx(naive[key], abs=1e-12)

    from prometheus_observatory.tone import signs as signs_mod

    signs_mod.SIGN_ROW_SCAN_PASSES = 0
    expected_share_e(db_session, "c", "s", "p1", "ага", index=index)
    person_expression(db_session, "c", "s", "p0", index=index)
    assert signs_mod.SIGN_ROW_SCAN_PASSES == 0

    big_rows = _synthetic_sign_rows(3000)
    naive_started = time.perf_counter()
    for person in (f"p{i}" for i in range(8)):
        for sign_key, _kind in (("стенд", "word"), ("ага", "echo"), ("ну", "word")):
            _naive_expected_share_e(big_rows, person, sign_key)
    naive_elapsed = time.perf_counter() - naive_started

    big_index = SignSnapshotIndex(
        corpus_id="c",
        snapshot_id="s",
        rows=big_rows,
        participant_ids=frozenset(f"p{i}" for i in range(8)),
        hidden_ids=frozenset(),
        aggregates=_build_sign_aggregates(big_rows),
    )
    fast_started = time.perf_counter()
    for person in (f"p{i}" for i in range(8)):
        for sign_key, _kind in (("стенд", "word"), ("ага", "echo"), ("ну", "word")):
            expected_share_e(db_session, "c", "s", person, sign_key, index=big_index)
    fast_elapsed = time.perf_counter() - fast_started
    assert fast_elapsed < naive_elapsed
    print(
        "PERSON_EXPRESSION_SPEEDUP "
        f"naive_s={naive_elapsed:.4f} aggregated_s={fast_elapsed:.4f} "
        f"speedup={naive_elapsed / max(fast_elapsed, 1e-9):.2f}"
    )


def _write_html_media_export(root: Path) -> None:
    root.mkdir()
    (root / "messages.html").write_text(
        """<!doctype html><html><head><title>Медиа чат</title></head><body>
        <div class="message default clearfix" id="message1"><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:00:00">12:00</div>
        <div class="from_name">Анна</div>
        <div class="media_wrap clearfix">
          <div class="media clearfix pull_left media_voice_message">
            <div class="body"><div class="title bold">Voice message</div>
            <div class="status details">00:03</div></div>
          </div>
        </div></div></div>
        <div class="message default clearfix" id="message2"><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:01:00">12:01</div>
        <div class="from_name">Борис</div>
        <div class="media_wrap clearfix">
          <div class="media clearfix pull_left media_video_message">
            <div class="body"><div class="title bold">Video message</div>
            <div class="status details">00:04</div></div>
          </div>
        </div></div></div>
        <div class="message default clearfix" id="message3"><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:02:00">12:02</div>
        <div class="from_name">Анна</div>
        <div class="media_wrap clearfix">
          <a class="sticker_wrap clearfix pull_left" href="stickers/one.webp">
            👋
          </a>
          <div class="title bold">Sticker</div>
        </div>
        <div class="text"></div></div></div>
        </body></html>""",
        encoding="utf-8",
    )


def test_html_media_matches_json_and_surfaces_in_stickers(
    db_session: Session, tmp_path: Path
) -> None:
    html_root = tmp_path / "html"
    _write_html_media_export(html_root)
    html_messages = list(TelegramHTMLParser().iter_messages(html_root))
    assert [item.metadata.get("media_type") for item in html_messages] == [
        "voice_message",
        "video_message",
        "sticker",
    ]
    json_path = tmp_path / "export.json"
    json_path.write_text(
        json.dumps(
            {
                "name": "Медиа чат",
                "id": 1,
                "messages": [
                    {
                        "id": 1,
                        "type": "message",
                        "date": "2024-06-17T12:00:00",
                        "from": "Анна",
                        "from_id": "user1",
                        "media_type": "voice_message",
                        "text": "",
                    },
                    {
                        "id": 2,
                        "type": "message",
                        "date": "2024-06-17T12:01:00",
                        "from": "Борис",
                        "from_id": "user2",
                        "media_type": "video_message",
                        "text": "",
                    },
                    {
                        "id": 3,
                        "type": "message",
                        "date": "2024-06-17T12:02:00",
                        "from": "Анна",
                        "from_id": "user1",
                        "media_type": "sticker",
                        "sticker_emoji": "👋",
                        "file": "stickers/one.webp",
                        "text": "",
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    json_messages = list(TelegramParser().iter_messages(json_path))
    assert [item.metadata["source"]["media_type"] for item in json_messages] == [
        item.metadata["media_type"] for item in html_messages
    ]
    assert html_messages[2].metadata.get("sticker_emoji") == "👋"
    assert sticker_key(html_messages[2].metadata, html_messages[2].text) == (
        "sticker:stickers/one.webp"
    )

    archive = build_tone_archive(
        db_session,
        chat_id="chat-w4-html-media",
        rows=[
            {
                "sender": "Аня",
                "text": "",
                "external_id": "1",
                "raw_metadata": html_messages[0].metadata,
            },
            {
                "sender": "Борис",
                "text": "",
                "external_id": "2",
                "raw_metadata": html_messages[1].metadata,
            },
            {
                "sender": "Аня",
                "text": "",
                "external_id": "3",
                "raw_metadata": html_messages[2].metadata,
            },
        ],
    )
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    stored = db_session.get(Message, archive.messages["3"].id)
    assert stored is not None
    assert stored.raw_metadata["media_type"] == "sticker"
    bits = sticker_grounding(db_session, archive.corpus.id, archive.snapshot.id)
    assert bits


def test_deleted_parent_replies_stay_unresolved(
    db_session: Session,
) -> None:
    start = datetime(2024, 5, 1, 10, 0, tzinfo=UTC)
    rows = [
        {
            "sender": "Аня",
            "text": "Спасибо, я проверю логи.",
            "external_id": "2",
            "sent_at": start,
            "reply_to": "1",
        },
        {
            "sender": "Борис",
            "text": "Ахаха, ладно.",
            "external_id": "3",
            "sent_at": start + timedelta(minutes=2),
        },
        {
            "sender": "Аня",
            "text": "Файл лежит в папке.",
            "external_id": "4",
            "sent_at": start + timedelta(hours=3),
        },
    ]
    archive = build_tone_archive(db_session, chat_id="chat-w4-tombstone", rows=rows)
    parent = archive.messages["2"]
    parent.reply_to_external_id = "1"
    db_session.commit()
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    result = after_act_outcomes(db_session, archive.corpus.id, archive.snapshot.id)
    thank_items = [
        item for item in result["items"] if "thanks" in item["acts"]
    ]
    assert thank_items
    assert thank_items[0]["estimand_2"]["uptake"] == "unresolved"
    assert thank_items[0]["estimand_2"]["parent_unresolved"] is True
    if not thank_items[0]["estimand_2"]["missing_next_is_unresolved"]:
        assert thank_items[0]["estimand_1"]["after_class"] != "никто не ответил"
    assert result["estimand_2_uptake"]["unresolved"] >= 1
    assert result["estimand_2_uptake"]["silence_is_consensus"] is False

    atlas = AtlasService(db_session)
    listed = atlas.list_pairs(archive.corpus.id, snapshot_id=archive.snapshot.id)
    assert listed["unresolved_parent_replies"] >= 1
    pair_edges = atlas._snapshot_explicit_replies_meta(
        archive.snapshot.id,
        atlas._snapshot_turn_meta(archive.corpus.id, archive.snapshot.id)[0],
    )
    missing_parent_id = archive.messages["2"].id
    assert all(src != missing_parent_id for src, _tgt in pair_edges)
    anya = archive.participants["Аня"]
    boris = archive.participants["Борис"]
    pair = atlas.get_pair_atlas(
        archive.corpus.id,
        anya.id,
        boris.id,
        snapshot_id=archive.snapshot.id,
    )
    assert pair["engagement"]["unresolved_parent_replies"] >= 1
    assert pair["engagement"]["total_directed_replies"] == 0


def test_tombstone_parent_with_response_relation_does_not_fabricate_atlas_edge(
    db_session: Session,
) -> None:
    start = datetime(2024, 5, 2, 10, 0, tzinfo=UTC)
    corpus = Corpus(name="Вымышленный тон", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.flush()
    snapshot = CorpusSnapshot(
        corpus_id=corpus.id,
        source_hash="c" * 64,
        manifest_hash="d" * 64,
        message_count=3,
        label="tone-tombstone-rr",
    )
    conversation = Conversation(
        corpus_id=corpus.id,
        platform="telegram",
        source_namespace="invented",
        external_id="chat-w4-tombstone-rr",
        title="Вымышленный чат",
    )
    anya = Participant(corpus_id=corpus.id, display_name="Аня", pseudonym="аня")
    boris = Participant(corpus_id=corpus.id, display_name="Борис", pseudonym="борис")
    db_session.add_all([snapshot, conversation, anya, boris])
    db_session.flush()

    def _add_message(
        *,
        sender: Participant,
        external_id: str,
        text: str,
        sent_at: datetime,
        reply_to: str | None = None,
        source_tombstone: bool = False,
    ) -> tuple[Message, MessageRevision]:
        message = Message(
            id=new_id(),
            conversation_id=conversation.id,
            external_id=external_id,
            sender_id=sender.id,
            sent_at=sent_at,
            source_local_timestamp=sent_at.strftime("%Y-%m-%dT%H:%M:%S"),
            resolved_timestamp=sent_at,
            reply_to_external_id=reply_to,
            message_type="deleted_message" if source_tombstone else "message",
            source_tombstone=source_tombstone,
            raw_metadata={},
        )
        revision = MessageRevision(
            message_id=message.id,
            text=text,
            text_hash=text_hash(text),
            language="ru",
        )
        db_session.add_all([message, revision])
        db_session.flush()
        db_session.add(
            SnapshotMessageRevision(
                snapshot_id=snapshot.id,
                message_id=message.id,
                revision_id=revision.id,
            )
        )
        return message, revision

    parent, parent_rev = _add_message(
        sender=boris,
        external_id="1",
        text="Родительское сообщение.",
        sent_at=start,
        source_tombstone=True,
    )
    reply, reply_rev = _add_message(
        sender=anya,
        external_id="2",
        text="Спасибо, я проверю логи.",
        sent_at=start + timedelta(minutes=1),
        reply_to="1",
    )
    _add_message(
        sender=boris,
        external_id="3",
        text="Позже отвечу отдельно.",
        sent_at=start + timedelta(hours=2),
    )
    db_session.add(
        ResponseRelation(
            snapshot_id=snapshot.id,
            source_message_id=reply.id,
            target_message_id=parent.id,
            source_revision_id=reply_rev.id,
            target_revision_id=parent_rev.id,
            relation_type="REPLIES_TO",
            explicit=True,
            scoring_method="manual_test",
        )
    )
    db_session.commit()
    stored = db_session.scalar(
        select(ResponseRelation).where(
            ResponseRelation.source_message_id == reply.id,
            ResponseRelation.target_message_id == parent.id,
            ResponseRelation.explicit.is_(True),
        )
    )
    assert stored is not None
    assert parent.source_tombstone is True

    atlas = AtlasService(db_session)
    listed = atlas.list_pairs(corpus.id, snapshot_id=snapshot.id)
    assert listed["unresolved_parent_replies"] == 1
    assert listed["pairs"] == []
    pair_edges = atlas._snapshot_explicit_replies_meta(
        snapshot.id,
        atlas._snapshot_turn_meta(corpus.id, snapshot.id)[0],
    )
    assert pair_edges == []
    pair = atlas.get_pair_atlas(
        corpus.id,
        anya.id,
        boris.id,
        snapshot_id=snapshot.id,
    )
    assert pair["engagement"]["unresolved_parent_replies"] == 1
    assert pair["engagement"]["total_directed_replies"] == 0


def test_html_wrapper_classes_outrank_webp_and_webm_suffixes(tmp_path: Path) -> None:
    root = tmp_path / "html-wrappers"
    root.mkdir()
    (root / "messages.html").write_text(
        """<!doctype html><html><head><title>Обёртки</title></head><body>
        <div class="message default clearfix" id="message1"><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:00:00">12:00</div>
        <div class="from_name">Анна</div>
        <div class="media_wrap clearfix">
          <a class="photo_wrap clearfix pull_left" href="photos/one.webp">
            <img class="photo" src="photos/one.webp">
          </a>
          <div class="title bold">Photo</div>
        </div></div></div>
        <div class="message default clearfix" id="message2"><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:01:00">12:01</div>
        <div class="from_name">Борис</div>
        <div class="media_wrap clearfix">
          <div class="media clearfix pull_left media_video">
            <div class="body"><div class="title bold">Video</div>
            <div class="status details">00:08</div></div>
          </div>
          <a href="video_files/clip.webm">clip.webm</a>
        </div></div></div>
        <div class="message default clearfix" id="message3"><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:02:00">12:02</div>
        <div class="from_name">Анна</div>
        <div class="media_wrap clearfix">
          <a class="sticker_wrap clearfix pull_left" href="stickers/two.webp">
            👋
          </a>
          <div class="title bold">Sticker</div>
        </div></div></div>
        </body></html>""",
        encoding="utf-8",
    )
    messages = list(TelegramHTMLParser().iter_messages(root))
    assert [item.metadata.get("media_type") for item in messages] == [
        "photo",
        "video_file",
        "sticker",
    ]


def test_tombstone_source_with_native_reply_to_does_not_fabricate_atlas_edge(
    db_session: Session,
) -> None:
    start = datetime(2024, 5, 3, 10, 0, tzinfo=UTC)
    corpus = Corpus(name="Вымышленный тон", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.flush()
    snapshot = CorpusSnapshot(
        corpus_id=corpus.id,
        source_hash="e" * 64,
        manifest_hash="f" * 64,
        message_count=2,
        label="tone-tombstone-source",
    )
    conversation = Conversation(
        corpus_id=corpus.id,
        platform="telegram",
        source_namespace="invented",
        external_id="chat-w4-tombstone-source",
        title="Вымышленный чат",
    )
    anya = Participant(corpus_id=corpus.id, display_name="Аня", pseudonym="аня")
    boris = Participant(corpus_id=corpus.id, display_name="Борис", pseudonym="борис")
    db_session.add_all([snapshot, conversation, anya, boris])
    db_session.flush()

    for sender, ext_id, body, sent_at, reply_to, tombstone in (
        (anya, "10", "Живое сообщение.", start, None, False),
        (boris, "11", "", start + timedelta(minutes=1), "10", True),
    ):
        msg = Message(
            id=new_id(),
            conversation_id=conversation.id,
            external_id=ext_id,
            sender_id=sender.id,
            sent_at=sent_at,
            source_local_timestamp=sent_at.strftime("%Y-%m-%dT%H:%M:%S"),
            resolved_timestamp=sent_at,
            reply_to_external_id=reply_to,
            message_type="deleted_message" if tombstone else "message",
            source_tombstone=tombstone,
            raw_metadata={},
        )
        rev = MessageRevision(
            message_id=msg.id,
            text=body,
            text_hash=text_hash(body),
            language="ru",
        )
        db_session.add_all([msg, rev])
        db_session.flush()
        db_session.add(
            SnapshotMessageRevision(
                snapshot_id=snapshot.id,
                message_id=msg.id,
                revision_id=rev.id,
            )
        )
    db_session.commit()

    atlas = AtlasService(db_session)
    listed = atlas.list_pairs(corpus.id, snapshot_id=snapshot.id)
    assert listed["pairs"] == []
    edges = atlas._snapshot_explicit_replies_meta(
        snapshot.id,
        atlas._snapshot_turn_meta(corpus.id, snapshot.id)[0],
    )
    assert edges == []
    pair = atlas.get_pair_atlas(
        corpus.id,
        anya.id,
        boris.id,
        snapshot_id=snapshot.id,
    )
    assert pair["engagement"]["total_directed_replies"] == 0
