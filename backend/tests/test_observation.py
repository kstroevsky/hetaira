from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.importers import ImportService
from prometheus_observatory.importers.base import ObservationBoundaryMetadata
from prometheus_observatory.importers.service import PARSERS
from prometheus_observatory.models import (
    Conversation,
    Corpus,
    CorpusSnapshot,
    Message,
    MessageRevision,
    SnapshotMessageRevision,
    SourceCompletenessProfile,
    new_id,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.observation import ObservationCompletenessService


def make_corpus(session: Session, *, source_type: str = "mixed") -> Corpus:
    corpus = Corpus(
        name="Observation test",
        language="ru",
        source_type=source_type,
        privacy_policy="LOCAL_ONLY",
    )
    session.add(corpus)
    session.commit()
    return corpus


def import_file(
    session: Session,
    tmp_path: Path,
    corpus: Corpus,
    path: Path,
    *,
    platform: str,
    media_type: str,
):
    store = ContentAddressedStore(tmp_path / "objects")
    with path.open("rb") as source:
        stored = store.put_stream(source)
    return ImportService(session).import_object(
        corpus, stored, path.name, media_type, platform
    )


def write_telegram(path: Path, conversation_id: str = "obs-chat") -> None:
    path.write_text(
        json.dumps(
            {
                "id": conversation_id,
                "name": conversation_id,
                "messages": [
                    {
                        "id": 1,
                        "type": "message",
                        "date": "2026-01-01T10:00:00+00:00",
                        "edited_unixtime": "1767261660",
                        "from": "Анна",
                        "from_id": "user-anna",
                        "text": "Начало",
                        "reactions": [{"emoji": "👍", "count": 2}],
                    },
                    {
                        "id": 2,
                        "type": "message",
                        "date": "2026-01-01T10:02:00+00:00",
                        "from": "Борис",
                        "from_id": "user-boris",
                        "reply_to_message_id": 999,
                        "text": "Ответ на отсутствующую цель",
                    },
                    {
                        "id": 3,
                        "type": "deleted_message",
                        "date": "2026-01-01T10:03:00+00:00",
                        "text": "",
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def write_html_export(root: Path) -> None:
    root.mkdir()
    (root / "messages.html").write_text(
        """<!doctype html><html><head><title>OBS HTML</title></head><body>
        <div class="message default clearfix" id="message1"><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:00:00">12:00</div>
        <div class="from_name"><a href="https://t.me/a">A</a></div>
        <div class="text">One</div></div></div>
        <div class="message service" id="message2"><div class="body details">User joined</div></div>
        <div class="message default clearfix" id="message3"><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:02:00">12:02</div>
        <div class="from_name"><a href="https://t.me/b">B</a></div>
        <div class="reply_to details"><a href="#go_to_message1">this message</a></div>
        <div class="text">Two</div></div></div>
        </body></html>""",
        encoding="utf-8",
    )


def test_telegram_profile_keeps_unknown_cutoff_and_explicit_evidence(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = make_corpus(db_session, source_type="telegram")
    source = tmp_path / "telegram.json"
    write_telegram(source)
    imported = import_file(
        db_session,
        tmp_path,
        corpus,
        source,
        platform="telegram",
        media_type="application/json",
    )
    conversation = db_session.scalar(select(Conversation))
    assert conversation is not None

    artifacts = ObservationCompletenessService(db_session).build(
        imported.snapshot_id, conversation.id
    )
    window = artifacts.window
    profile = artifacts.profile

    assert window.export_cutoff_at is None
    assert window.export_cutoff_status == "UNKNOWN"
    assert window.end_at_cutoff is None
    assert window.starts_mid_conversation is None
    assert window.censor_at == window.observed_end_at
    assert window.censor_basis == "LAST_OBSERVED_EVENT_CONSERVATIVE"
    assert window.prior_history_status == "UNKNOWN_LEFT_TRUNCATION"
    assert profile.missing_reply_targets["status"] == "KNOWN"
    assert profile.missing_reply_targets["missing_target_count"] == 1
    assert profile.missing_reply_targets["missing_target_external_ids"] == ["999"]
    assert profile.tombstone_evidence["status"] == "KNOWN"
    assert profile.tombstone_evidence["evidenced_count"] == 1
    assert profile.edit_coverage["evidenced_count"] == 1
    assert profile.reaction_coverage["evidenced_count"] == 1
    assert profile.reaction_coverage["reaction_total"] == 2
    assert profile.unknown_senders["unknown_sender_count"] == 1


def test_trustworthy_source_boundary_controls_censoring_and_prior_history(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_parser = PARSERS["telegram"]
    cutoff = datetime(2026, 1, 1, 10, 30, tzinfo=UTC)

    class DocumentedBoundaryParser:
        platform = "telegram"

        def metadata(self, path: Path):
            metadata = original_parser.metadata(path)
            metadata.observation_boundary = ObservationBoundaryMetadata(
                export_cutoff_at=cutoff,
                export_cutoff_basis="source_native_export_header",
                export_cutoff_trustworthy=True,
                starts_mid_conversation=False,
                starts_mid_conversation_basis="source_native_full_history_marker",
                starts_mid_conversation_trustworthy=True,
                end_at_cutoff=False,
                end_at_cutoff_basis="source_native_export_completion_marker",
                end_at_cutoff_trustworthy=True,
            )
            return metadata

        def iter_messages(self, path: Path):
            yield from original_parser.iter_messages(path)

    monkeypatch.setitem(PARSERS, "telegram", DocumentedBoundaryParser())
    corpus = make_corpus(db_session, source_type="telegram")
    source = tmp_path / "documented-boundary.json"
    write_telegram(source)
    imported = import_file(
        db_session,
        tmp_path,
        corpus,
        source,
        platform="telegram",
        media_type="application/json",
    )
    conversation = db_session.scalar(select(Conversation))
    assert conversation is not None

    artifacts = ObservationCompletenessService(db_session).build(
        imported.snapshot_id, conversation.id
    )
    window = artifacts.window

    assert artifacts.profile.profile_version == "source-completeness-v3"
    assert window.export_cutoff_status == "KNOWN"
    assert ObservationCompletenessService._aware(window.export_cutoff_at) == cutoff
    assert ObservationCompletenessService._aware(window.censor_at) == cutoff
    assert window.censor_basis == "TRUSTWORTHY_DOCUMENTED_EXPORT_CUTOFF"
    assert window.starts_mid_conversation is False
    assert window.starts_mid_conversation_status == "KNOWN"
    assert window.end_at_cutoff is False
    assert window.end_at_cutoff_status == "KNOWN"
    assert window.prior_history_status == "COMPLETE"
    assert window.source_lineage["observation_boundary"]["export_cutoff"] == {
        "status": "KNOWN",
        "at": cutoff.isoformat(),
        "basis": "source_native_export_header",
    }


def test_conflicting_documented_cutoff_falls_back_without_overriding_observed_data() -> None:
    observed_end = datetime(2026, 1, 1, 10, 3, tzinfo=UTC)
    boundary, warnings = ObservationCompletenessService._window_boundary(
        observed_end=observed_end,
        metadata=ObservationBoundaryMetadata(
            export_cutoff_at=datetime(2026, 1, 1, 10, 2, tzinfo=UTC),
            export_cutoff_basis="contradictory_source_header",
            export_cutoff_trustworthy=True,
            end_at_cutoff=True,
            end_at_cutoff_basis="contradictory_source_header",
            end_at_cutoff_trustworthy=True,
        ),
    )

    assert boundary["export_cutoff_status"] == "UNKNOWN"
    assert boundary["export_cutoff_at"] is None
    assert boundary["censor_at"] == observed_end
    assert boundary["censor_basis"] == "LAST_OBSERVED_EVENT_CONSERVATIVE"
    assert boundary["end_at_cutoff_status"] == "UNKNOWN"
    assert "documented_export_cutoff_precedes_observed_end" in warnings
    assert "end_at_cutoff_requires_trustworthy_export_cutoff" in warnings


def test_known_zero_is_distinct_from_unavailable_whatsapp_structure(
    db_session: Session, tmp_path: Path
) -> None:
    telegram_corpus = make_corpus(db_session, source_type="telegram")
    telegram_path = tmp_path / "known-zero.json"
    telegram_path.write_text(
        json.dumps(
            {
                "id": "known-zero",
                "name": "known-zero",
                "messages": [
                    {
                        "id": 1,
                        "type": "message",
                        "date": "2026-01-01T10:00:00+00:00",
                        "from": "A",
                        "from_id": "a",
                        "text": "No reply or tombstone",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    telegram_import = import_file(
        db_session,
        tmp_path,
        telegram_corpus,
        telegram_path,
        platform="telegram",
        media_type="application/json",
    )
    telegram_conversation = db_session.scalar(
        select(Conversation).where(Conversation.corpus_id == telegram_corpus.id)
    )
    assert telegram_conversation is not None
    telegram_profile = ObservationCompletenessService(db_session).build(
        telegram_import.snapshot_id, telegram_conversation.id
    ).profile
    assert telegram_profile.missing_reply_targets["status"] == "KNOWN"
    assert telegram_profile.missing_reply_targets["missing_target_count"] == 0
    assert telegram_profile.tombstone_evidence == {
        "status": "KNOWN",
        "evidenced_count": 0,
        "basis": "explicit_source_tombstones_only",
    }

    whatsapp_corpus = make_corpus(db_session, source_type="whatsapp")
    whatsapp_path = tmp_path / "whatsapp.txt"
    whatsapp_path.write_text(
        "[01.01.2026, 10:00:00] A: Hello\n[01.01.2026, 10:01:00] B: Hi\n",
        encoding="utf-8",
    )
    whatsapp_import = import_file(
        db_session,
        tmp_path,
        whatsapp_corpus,
        whatsapp_path,
        platform="whatsapp",
        media_type="text/plain",
    )
    whatsapp_conversation = db_session.scalar(
        select(Conversation).where(Conversation.corpus_id == whatsapp_corpus.id)
    )
    assert whatsapp_conversation is not None
    whatsapp_profile = ObservationCompletenessService(db_session).build(
        whatsapp_import.snapshot_id, whatsapp_conversation.id
    ).profile
    assert whatsapp_profile.missing_reply_targets["status"] == "UNAVAILABLE"
    assert whatsapp_profile.tombstone_evidence["status"] == "UNAVAILABLE"
    assert whatsapp_profile.reaction_coverage["status"] == "UNAVAILABLE"
    assert whatsapp_profile.edit_coverage["status"] == "UNAVAILABLE"
    assert whatsapp_profile.join_leave_event_coverage["status"] == "UNAVAILABLE"
    assert whatsapp_profile.timestamp_confidence["minimum"] == 0.4
    assert whatsapp_profile.timestamp_confidence["below_full_confidence_count"] == 2


def test_html_service_evidence_does_not_become_membership_coverage(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = make_corpus(db_session, source_type="telegram_html")
    export = tmp_path / "html-export"
    write_html_export(export)
    store = ContentAddressedStore(tmp_path / "objects-html")
    stored = store.put_directory(export)
    imported = ImportService(db_session).import_object(
        corpus, stored, export.name, "application/x-tar", "telegram_html"
    )
    conversation = db_session.scalar(
        select(Conversation).where(Conversation.corpus_id == corpus.id)
    )
    assert conversation is not None
    profile = ObservationCompletenessService(db_session).build(
        imported.snapshot_id, conversation.id
    ).profile

    assert profile.join_leave_event_coverage["status"] == "UNKNOWN"
    assert profile.join_leave_event_coverage["service_event_count"] == 1
    assert profile.tombstone_evidence["status"] == "UNAVAILABLE"
    assert profile.edit_coverage["status"] == "UNAVAILABLE"
    assert profile.reaction_coverage["status"] == "KNOWN"
    assert profile.reaction_coverage["evidenced_count"] == 0
    assert profile.timestamp_confidence["minimum"] == 0.1
    assert profile.timestamp_confidence["below_full_confidence_count"] == 3


def test_inherited_conversation_uses_the_source_snapshot_that_supplied_it(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = make_corpus(db_session, source_type="telegram")
    first_path = tmp_path / "first.json"
    second_path = tmp_path / "second.json"
    write_telegram(first_path, conversation_id="first-chat")
    first = import_file(
        db_session,
        tmp_path,
        corpus,
        first_path,
        platform="telegram",
        media_type="application/json",
    )
    write_telegram(second_path, conversation_id="second-chat")
    second = import_file(
        db_session,
        tmp_path,
        corpus,
        second_path,
        platform="telegram",
        media_type="application/json",
    )
    first_conversation = db_session.scalar(
        select(Conversation).where(Conversation.external_id == "first-chat")
    )
    assert first_conversation is not None

    artifacts = ObservationCompletenessService(db_session).build(
        second.snapshot_id, first_conversation.id
    )
    assert artifacts.window.source_snapshot_id == first.snapshot_id
    assert artifacts.window.source_snapshot_id != second.snapshot_id
    assert artifacts.window.source_lineage["inherited_from_ancestor"] is True
    assert artifacts.window.source_lineage["selected_snapshot_id"] == second.snapshot_id


def test_observation_artifacts_are_idempotent_and_immutable(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = make_corpus(db_session, source_type="telegram")
    source = tmp_path / "immutable.json"
    write_telegram(source)
    imported = import_file(
        db_session,
        tmp_path,
        corpus,
        source,
        platform="telegram",
        media_type="application/json",
    )
    conversation = db_session.scalar(select(Conversation))
    assert conversation is not None
    service = ObservationCompletenessService(db_session)
    first = service.build(imported.snapshot_id, conversation.id)
    second = service.build(imported.snapshot_id, conversation.id)
    assert first.window.id == second.window.id
    assert first.profile.id == second.profile.id
    db_session.commit()

    first.window.censor_basis = "ACTUAL_END"
    with pytest.raises(ValueError, match="ObservationWindow is immutable"):
        db_session.commit()
    db_session.rollback()
    profile = db_session.get(SourceCompletenessProfile, first.profile.id)
    assert profile is not None
    profile.source_warnings = ["rewritten"]
    with pytest.raises(ValueError, match="SourceCompletenessProfile is immutable"):
        db_session.commit()


def test_missing_legacy_source_lineage_stays_unknown(db_session: Session) -> None:
    corpus = make_corpus(db_session)
    conversation = Conversation(
        id=new_id(),
        corpus_id=corpus.id,
        platform="legacy",
        source_namespace="legacy",
        external_id="legacy-chat",
        title="Legacy",
    )
    timestamp = datetime(2025, 1, 1, 12, 0, tzinfo=UTC)
    message = Message(
        id=new_id(),
        conversation_id=conversation.id,
        external_id="1",
        sender_id=None,
        sent_at=timestamp,
        source_local_timestamp="2025-01-01 12:00",
        source_timezone_assumption=None,
        resolved_timestamp=timestamp,
        resolution_confidence=0.5,
        reply_to_external_id=None,
        message_type="message",
        source_tombstone=False,
        raw_metadata={},
    )
    revision = MessageRevision(
        id=new_id(),
        message_id=message.id,
        revision_number=1,
        text="Legacy message",
        text_hash="legacy-hash",
        language="ru",
        edited_at=None,
        revision_kind="original",
    )
    snapshot = CorpusSnapshot(
        id=new_id(),
        corpus_id=corpus.id,
        source_hash="legacy-source",
        parent_snapshot_id=None,
        manifest_hash="legacy-manifest",
        message_count=1,
        label="legacy",
    )
    membership = SnapshotMessageRevision(
        id=new_id(),
        snapshot_id=snapshot.id,
        message_id=message.id,
        revision_id=revision.id,
    )
    db_session.add_all([conversation, message, revision, snapshot, membership])
    db_session.commit()

    artifacts = ObservationCompletenessService(db_session).build(snapshot.id, conversation.id)
    assert artifacts.window.source_lineage["status"] == "UNKNOWN"
    assert artifacts.profile.missing_reply_targets["status"] == "UNKNOWN"
    assert artifacts.profile.tombstone_evidence["status"] == "UNKNOWN"
    assert artifacts.profile.reaction_coverage["status"] == "UNKNOWN"
    assert artifacts.profile.edit_coverage["status"] == "UNKNOWN"
    assert artifacts.profile.join_leave_event_coverage["status"] == "UNKNOWN"
