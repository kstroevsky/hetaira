"""Wave 3 Track 3: UTF-16 spans, carry safety, missingness honesty, shared helpers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from tone_archive import build_tone_archive

from prometheus_observatory.archive_search import _utf16_offset_map
from prometheus_observatory.culture.lineages import (
    CultureRow,
    map_own_span_to_body,
    scan_snapshot_rows,
)
from prometheus_observatory.culture.lore import _origin_span
from prometheus_observatory.culture.norms_its import _daily_series, compute_its_for_event
from prometheus_observatory.epistemic.packets import _span_ref
from prometheus_observatory.models import ProfileSelfFactClaim
from prometheus_observatory.person_profiles import (
    alias_resolver,
    community_attrs,
    habits,
    if_then,
    multiplex,
    person_resolver,
    stories,
    topics,
    voice,
)
from prometheus_observatory.person_profiles._common import (
    canonical_map,
    join_facts,
    profile_off_ids,
)
from prometheus_observatory.person_profiles.fact_extract import run_fact_extraction
from prometheus_observatory.person_profiles.habits import (
    MEASURE_TREND,
    PersonDay,
    _kitagawa_asks,
    compute_habit_rows,
)
from prometheus_observatory.person_profiles.message_facts import replace_message_facts
from prometheus_observatory.person_profiles.scan import scan_snapshot
from prometheus_observatory.person_profiles.stories import _kitagawa_path
from prometheus_observatory.tone.change import compare_cue_periods
from prometheus_observatory.tone.facts import build_tone_facts
from prometheus_observatory.tone.tokens import nfc, utf16_offset

GOLDEN = "спасибо 😀 всё"


def test_golden_utf16_codepoint_map_agrees_across_emitters() -> None:
    text = nfc(GOLDEN)
    assert text == GOLDEN
    assert len(text) == 13
    offsets = _utf16_offset_map(text)
    assert offsets[-1] == 14
    assert utf16_offset(text, len(text)) == 14
    for index in range(len(text) + 1):
        assert utf16_offset(text, index) == offsets[index]
    emoji_at = text.index("😀")
    assert utf16_offset(text, emoji_at) == emoji_at
    assert utf16_offset(text, emoji_at + 1) == emoji_at + 2
    assert "е" != "ё"
    assert "всё" in text
    assert "все" not in text
    yo_at = text.index("ё")
    packet = _span_ref(
        message_id="m",
        revision_id="r",
        span_start=yo_at,
        span_end=yo_at + 1,
    )
    assert packet["span_start"] == yo_at
    assert packet["span_end"] == yo_at + 1
    assert text[packet["span_start"] : packet["span_end"]] == "ё"
    assert offsets[packet["span_end"]] - offsets[packet["span_start"]] == 1
    assert utf16_offset(text, packet["span_start"]) == offsets[yo_at]


def test_map_own_span_to_body_returns_none_when_unmapped() -> None:
    assert map_own_span_to_body("префикс спасибо хвост", "спасибо", 0, 7) == (8, 15)
    assert map_own_span_to_body("тело без совпадения", "спасибо", 0, 7) is None
    assert map_own_span_to_body("спасибо", "спасибо", -1, 3) is None
    mapped = map_own_span_to_body(GOLDEN, "😀", 0, 1)
    assert mapped is not None
    start, end = mapped
    assert GOLDEN[start:end] == "😀"
    assert utf16_offset(GOLDEN, end) - utf16_offset(GOLDEN, start) == 2


def _lore_origin(*, body: str, own: str) -> CultureRow:
    return CultureRow(
        message_id="m-lore",
        revision_id="r-lore",
        conversation_id="c-lore",
        external_id="1",
        sender_id="p-lore",
        sent_at=datetime(2024, 3, 1, 12, 0, tzinfo=UTC),
        reply_to_external_id=None,
        body=body,
        own=own,
        lemmas=(),
        spans=(),
        forwarded=False,
        activity_day=1,
        talk_id="t-lore",
        profile_off=False,
    )


def test_lore_origin_span_handles_unmapped_own_text() -> None:
    mapped = _lore_origin(body="префикс спасибо хвост", own="спасибо")
    assert _origin_span(mapped) == (8, 15)
    unmapped = _lore_origin(body="тело без совпадения", own="спасибо")
    assert map_own_span_to_body(unmapped.body, unmapped.own, 0, len(unmapped.own)) is None
    span = _origin_span(unmapped)
    assert span is None
    span_start = None if span is None else span[0]
    span_end = None if span is None else span[1]
    assert span_start is None
    assert span_end is None


def test_kitagawa_path_records_typed_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args, **_kwargs):
        raise RuntimeError("kitagawa exploded")

    monkeypatch.setattr(
        "prometheus_observatory.person_profiles.stories.compute_comparison_result",
        boom,
    )
    path = _kitagawa_path({"talk": [4, 2, 0]}, {"talk": [4, 1, 0]})
    assert path is not None
    assert path["available"] is False
    assert path["reason"] == "kitagawa_failed"
    assert path["error_type"] == "RuntimeError"


def test_kitagawa_asks_records_missingness_and_typed_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    early = [PersonDay(day=1, messages=4, questions=1)]
    late = [PersonDay(day=2, messages=4, questions=2)]
    ok = _kitagawa_asks(early, late, unresolved_sender_rows=3)
    assert ok is not None
    assert ok["missingness_policy"] == "complete_case_questions_only"
    assert ok["unresolved_sender_rows"] == 3

    def boom(*_args, **_kwargs):
        raise ValueError("asks kitagawa exploded")

    monkeypatch.setattr(
        "prometheus_observatory.person_profiles.habits.compute_comparison_result",
        boom,
    )
    failed = _kitagawa_asks(early, late, unresolved_sender_rows=3)
    assert failed is not None
    assert failed["available"] is False
    assert failed["reason"] == "kitagawa_failed"
    assert failed["error_type"] == "ValueError"
    assert failed["missingness_policy"] == "complete_case_questions_only"
    assert failed["unresolved_sender_rows"] == 3


def test_failed_kitagawa_period_trend_is_unavailable(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = build_tone_archive(
        db_session,
        chat_id="chat-kitagawa-w3",
        rows=[
            {
                "sender": "Аня",
                "text": "Привет, стенд сегодня живой?",
                "external_id": "1",
                "sent_at": datetime(2024, 3, 1, 12, 0, tzinfo=UTC),
            },
            {
                "sender": "Аня",
                "text": "Как дела на стенде?",
                "external_id": "2",
                "sent_at": datetime(2024, 3, 2, 12, 0, tzinfo=UTC),
            },
        ],
    )
    scan = scan_snapshot(db_session, archive.corpus.id, archive.snapshot.id)
    replace_message_facts(db_session, scan)
    db_session.commit()

    def boom(*_args, **_kwargs):
        raise RuntimeError("asks kitagawa exploded")

    monkeypatch.setattr(
        "prometheus_observatory.person_profiles.habits.compute_comparison_result",
        boom,
    )
    _measures, findings = compute_habit_rows(
        db_session, scan, run_id="kitagawa-failed-w3"
    )
    trend_findings = [item for item in findings if item["kind"] == MEASURE_TREND]
    assert trend_findings
    success_note = "within-stratum rate change separated from composition"
    for finding in trend_findings:
        assert finding["payload"]["note"] != success_note
        assert finding["payload"]["note"] == "kitagawa_failed: period comparison unavailable"
        assert finding["state"] == "unavailable"
        assert finding["payload"]["kitagawa"]["available"] is False
        assert finding["payload"]["kitagawa"]["reason"] == "kitagawa_failed"


def test_play_cues_failure_fail_closes_track_claims(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = build_tone_archive(
        db_session,
        chat_id="chat-play-fail",
        rows=[{"sender": "Аня", "text": "Я живу в Казани", "external_id": "1"}],
    )

    def boom(*_args, **_kwargs):
        raise RuntimeError("play_cues seam down")

    monkeypatch.setattr(
        "prometheus_observatory.person_profiles.fact_extract.play_cues",
        boom,
    )
    result = run_fact_extraction(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    assert result["status"] == "finished"
    assert result["summary"]["play_cues_status"] == "play_cues_unavailable"
    assert result["summary"]["play_cues_error_type"] == "RuntimeError"
    claims = list(
        db_session.scalars(
            select(ProfileSelfFactClaim).where(
                ProfileSelfFactClaim.run_id == result["run_id"]
            )
        )
    )
    assert claims
    assert all(row.state == "vetoed_play" for row in claims)
    assert all(row.state != "shown" for row in claims)


def test_compare_cue_periods_null_sender_honesty(db_session: Session) -> None:
    start = datetime(2024, 1, 2, 12, 0, tzinfo=UTC)
    rows = []
    index = 1
    people = ("Аня", "Борис", "Вера")
    for month in range(4):
        for day in range(8):
            rows.append(
                {
                    "sender": people[day % 3],
                    "text": "Ахаха, опять стенд." if day % 2 == 0 else "Стенд сегодня живой?",
                    "external_id": str(index),
                    "sent_at": start + timedelta(days=month * 31 + day),
                }
            )
            index += 1
    rows.append(
        {
            "sender": None,
            "text": "Ахаха без автора.",
            "external_id": str(index),
            "sent_at": start + timedelta(days=70),
        }
    )
    archive = build_tone_archive(db_session, chat_id="chat-change-w3", rows=rows)
    build_tone_facts(db_session, archive.corpus.id, archive.snapshot.id)
    db_session.commit()
    windows = dict(
        cue_name="laugh",
        before_start=datetime(2024, 1, 1, tzinfo=UTC),
        before_end=datetime(2024, 3, 1, tzinfo=UTC),
        after_start=datetime(2024, 3, 1, tzinfo=UTC),
        after_end=datetime(2024, 5, 1, tzinfo=UTC),
    )
    person = compare_cue_periods(
        db_session, archive.corpus.id, archive.snapshot.id, **windows
    )
    topic = compare_cue_periods(
        db_session,
        archive.corpus.id,
        archive.snapshot.id,
        stratum="topic",
        **windows,
    )
    assert person["null_senders_dropped"] is True
    assert person["unresolved_sender_messages"] >= 1
    if topic.get("status") != "unavailable":
        assert topic["null_senders_dropped"] is False
        assert topic["unresolved_sender_messages"] >= 1


def test_norms_its_missingness_policies_are_explicit() -> None:
    _y, _t, _weekday, _kept, missing = _daily_series([], "tak_ne_delayut")
    assert missing["missingness_policy"] == "complete_case_days_dropping_unresolved_only"


def test_shared_helpers_are_aliased_and_join_facts_uses_utc(db_session: Session) -> None:
    archive = build_tone_archive(db_session, chat_id="chat-helpers-w3")
    scan = scan_snapshot(db_session, archive.corpus.id, archive.snapshot.id)
    replace_message_facts(db_session, scan)
    db_session.commit()
    expected_map = canonical_map(db_session, archive.corpus.id)
    expected_off = profile_off_ids(db_session, archive.corpus.id)
    for module in (
        if_then,
        stories,
        multiplex,
        person_resolver,
        topics,
        voice,
        community_attrs,
        alias_resolver,
        habits,
    ):
        assert module._canonical_map(db_session, archive.corpus.id) == expected_map
    for module in (if_then, multiplex, person_resolver, topics, voice, habits):
        assert module._profile_off_ids(db_session, archive.corpus.id) == expected_off
    joined = join_facts(db_session, archive.corpus.id, archive.snapshot.id, scan)
    assert joined
    ordered = [
        (
            row.sent_at.replace(tzinfo=UTC) if row.sent_at.tzinfo is None else row.sent_at,
            row.message_id,
        )
        for _fact, row in joined
    ]
    assert ordered == sorted(ordered)
    for module in (if_then, topics, voice, habits):
        aliased = module._join_facts(db_session, scan)
        assert [row.message_id for _fact, row in aliased] == [
            row.message_id for _fact, row in joined
        ]


def test_its_payload_distinguishes_daily_and_manski_policies(db_session: Session) -> None:
    archive = build_tone_archive(db_session, chat_id="chat-its-w3")
    rows = scan_snapshot_rows(db_session, archive.corpus.id, archive.snapshot.id)
    payload = compute_its_for_event(
        rows,
        {"t0_day": rows[0].activity_day, "behaviour_key": "tak_ne_delayut"},
    )
    assert payload["missingness"]["missingness_policy"] == (
        "complete_case_days_dropping_unresolved_only"
    )
    assert payload["missingness_policy"]["daily_its"] == (
        "complete_case_days_dropping_unresolved_only"
    )
    assert payload["missingness_policy"]["kitagawa_manski"] == (
        "unresolved_stratum_manski_bounds"
    )
