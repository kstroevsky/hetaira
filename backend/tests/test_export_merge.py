from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tarfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from prometheus_observatory.api import router
from prometheus_observatory.archive_search import ArchiveSearchService
from prometheus_observatory.database import get_session
from prometheus_observatory.importers import (
    ExportInput,
    ExportMergeCompatibilityError,
    ExportMergeError,
    ExportMergeService,
    ImportService,
    write_merged_telegram_json,
)
from prometheus_observatory.importers.service import ImportInterrupted
from prometheus_observatory.importers.telegram import TelegramParser, telegram_time_basis
from prometheus_observatory.models import (
    AttachmentRef,
    Conversation,
    Corpus,
    Message,
    MessageRevision,
    ResponseRelation,
    SnapshotMessageObservation,
    SnapshotMessageRevision,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.source_reader import SourceReaderService

ROOT = Path(__file__).parents[2]


def _make_client(db_session: Session) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    return TestClient(app)


def _write_json_export(
    path: Path,
    messages: list[dict],
    *,
    chat_id: str = "chat-merge-1",
    name: str = "Архив группы",
) -> Path:
    payload = {"id": chat_id, "name": name, "type": "private_supergroup", "messages": messages}
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _html_page(title: str, body_nodes: str) -> str:
    return (
        f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{title}</title></head>"
        f"<body><div class='history'>{body_nodes}</div></body></html>"
    )


def _html_message(
    msg_id: int,
    date_title: str,
    text: str,
    *,
    sender_name: str | None = None,
    author_id: int | None = None,
    joined: bool = False,
    reply_to: int | None = None,
    reactions: list[tuple[str, int]] | None = None,
    media_href: str | None = None,
    media_title: str | None = None,
) -> str:
    classes = "message default clearfix" + (" joined" if joined else "")
    userpic = (
        f"<div class='userpic_wrap'><img src='photos/author_{author_id}.jpg'/></div>"
        if author_id is not None
        else ""
    )
    from_html = f"<div class='from_name'>{sender_name}</div>" if sender_name and not joined else ""
    reply_html = (
        f"<div class='reply_to details'>In reply to <a href='#go_to_message{reply_to}'>"
        f"this message</a></div>"
        if reply_to is not None
        else ""
    )
    rx_html = ""
    if reactions:
        spans = "".join(
            f"<span class='reaction'>{emoji}<span class='count'>{cnt}</span></span>"
            for emoji, cnt in reactions
        )
        rx_html = f"<span class='reactions'>{spans}</span>"
    media_html = ""
    if media_title:
        link = f"<a href='{media_href}'>download</a>" if media_href else ""
        media_html = (
            f"<div class='media_wrap'><div class='title'>{media_title}</div>"
            f"<div class='status'>{'Included' if media_href else 'Not included'}</div>"
            f"{link}</div>"
        )
    return (
        f"<div class='{classes}' id='message{msg_id}'>"
        f"{userpic}"
        f"<div class='body'>"
        f"<div class='pull_right date details' title='{date_title}'>10:00</div>"
        f"{from_html}{reply_html}"
        f"<div class='text'>{text}</div>{media_html}{rx_html}"
        f"</div></div>"
    )


def _sample_pair(tmp_path: Path) -> tuple[Path, Path]:
    exp1 = _write_json_export(
        tmp_path / "export_old.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "from": "Анна",
                "from_id": "user101",
                "text": "Исходная реплика",
                "reactions": [],
            },
            {
                "id": 2,
                "type": "message",
                "date": "2025-01-01T09:05:00+00:00",
                "from": "Борис",
                "from_id": "user102",
                "text": "Удалённое позже сообщение, важное для контекста.",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2025-01-01T09:10:00+00:00",
                "from": "Анна",
                "from_id": "user101",
                "text": "Текст до правки",
                "reactions": [{"emoji": "👍", "count": 1}],
            },
        ],
    )
    exp2 = _write_json_export(
        tmp_path / "export_new.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "from": "Анна Новая",
                "from_id": "user101",
                "text": "Исходная реплика",
                "reactions": [{"emoji": "🔥", "count": 2}],
            },
            # Note: id=2 was deleted before export_new!
            {
                "id": 3,
                "type": "message",
                "date": "2025-01-01T09:10:00+00:00",
                "edited": "2025-01-02T12:00:00+00:00",
                "from": "Анна Новая",
                "from_id": "user101",
                "text": "Текст после правки",
                "reactions": [{"emoji": "👍", "count": 3}],
            },
            {
                "id": 4,
                "type": "message",
                "date": "2025-01-03T10:00:00+00:00",
                "from": "Вера",
                "from_id": "user103",
                "reply_to_message_id": 2,
                "text": "Отвечаю на сообщение #2, которое позже удалили.",
            },
        ],
    )
    return exp1, exp2


def test_merge_is_chronologically_permutation_invariant_and_recovers_deleted_with_replies(
    tmp_path: Path,
) -> None:
    exp1, exp2 = _sample_pair(tmp_path)
    svc = ExportMergeService()

    res_forward = svc.merge([ExportInput(exp1, label="old"), ExportInput(exp2, label="new")])
    res_reverse = svc.merge([ExportInput(exp2, label="new"), ExportInput(exp1, label="old")])

    assert res_forward.manifest.merge_hash == res_reverse.manifest.merge_hash
    assert [m.external_id for m in res_forward.messages] == ["1", "2", "3", "4"]
    assert [m.external_id for m in res_reverse.messages] == ["1", "2", "3", "4"]

    counts = res_forward.manifest.counts
    assert counts["total_merged_messages"] == 4
    assert counts["recovered_deleted"] == 1
    assert counts["recovered_reply_targets"] == 1
    assert counts["added_in_newer"] == 1
    assert counts["edited"] == 1
    assert counts["metadata_updated"] == 1
    assert counts["sender_renamed"] == 2
    assert counts["reaction_updated"] == 2

    by_id = {m.external_id: m for m in res_forward.messages}
    assert by_id["2"].merge_status == "recovered_deleted"
    assert by_id["2"].absent_from_later_exports == [1]
    assert [r.text for r in by_id["3"].revisions] == ["Текст до правки", "Текст после правки"]
    assert len(by_id["1"].reaction_history) == 2
    assert by_id["1"].reactions == [{"emoji": "🔥", "count": 2}]
    assert [n["name"] for n in by_id["1"].observed_sender_names] == ["Анна", "Анна Новая"]


def test_merge_three_exports_preserves_edit_revert_and_backfilled_message(tmp_path: Path) -> None:
    e1 = _write_json_export(
        tmp_path / "e1.json",
        [
            {"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": "Версия A"},
            {"id": 10, "type": "message", "date": "2025-01-01T10:00:00+00:00", "text": "Грань 10"},
        ],
    )
    e2 = _write_json_export(
        tmp_path / "e2.json",
        [
            {"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": "Версия B"},
            # id=5 was absent from e1's range (1..10) and backfilled in e2!
            {"id": 5, "type": "message", "date": "2025-01-01T09:30:00+00:00", "text": "Догрузка"},
            {"id": 10, "type": "message", "date": "2025-01-01T10:00:00+00:00", "text": "Грань 10"},
            {"id": 11, "type": "message", "date": "2025-01-02T10:00:00+00:00", "text": "Новое 11"},
        ],
    )
    e3 = _write_json_export(
        tmp_path / "e3.json",
        [
            {"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": "Версия A"},
            {"id": 5, "type": "message", "date": "2025-01-01T09:30:00+00:00", "text": "Догрузка"},
            {"id": 10, "type": "message", "date": "2025-01-01T10:00:00+00:00", "text": "Грань 10"},
            {"id": 11, "type": "message", "date": "2025-01-02T10:00:00+00:00", "text": "Новое 11"},
            {"id": 12, "type": "message", "date": "2025-01-03T10:00:00+00:00", "text": "Новое 12"},
        ],
    )

    res = ExportMergeService().merge([ExportInput(e3), ExportInput(e1), ExportInput(e2)])
    by_id = {m.external_id: m for m in res.messages}
    assert [r.text for r in by_id["1"].revisions] == ["Версия A", "Версия B", "Версия A"]
    assert by_id["5"].merge_status == "backfilled_missing"
    assert by_id["5"].absent_from_earlier_exports == [0]


def test_merge_telegram_html_reconciles_deleted_account_identity_upgrades_and_media(
    tmp_path: Path,
) -> None:
    d1 = tmp_path / "html_old"
    d2 = tmp_path / "html_new"
    d1.mkdir()
    d2.mkdir()

    # Export 1: msg 1 has resolved user 555 ("Дмитрий"); msg 2 is unresolved; msg 3 deleted later;
    # msg 4 has included photo; msg 5 has user 777 (will conflict with 888 in d2).
    (d1 / "messages.html").write_text(
        _html_page(
            "Чат 2.0",
            "".join(
                [
                    _html_message(
                        1,
                        "01 January 2025, 09:00:00",
                        "Реплика Дмитрия",
                        sender_name="Дмитрий",
                        author_id=555,
                        reactions=[("❤️", 1)],
                    ),
                    _html_message(
                        2,
                        "01 January 2025, 09:01:00",
                        "Реплика без фото в 1-м экспорте",
                        sender_name="Елена",
                    ),
                    _html_message(
                        3,
                        "01 January 2025, 09:02:00",
                        "Удалённая реплика в HTML",
                        sender_name="Дмитрий",
                        author_id=555,
                    ),
                    _html_message(
                        4,
                        "01 January 2025, 09:03:00",
                        "Скриншот",
                        sender_name="Дмитрий",
                        author_id=555,
                        media_title="photo_4.jpg",
                        media_href="photos/photo_4.jpg",
                    ),
                    _html_message(
                        5,
                        "01 January 2025, 09:04:00",
                        "Спорный автор",
                        sender_name="Конфликт",
                        author_id=777,
                    ),
                ]
            ),
        ),
        encoding="utf-8",
    )

    # Export 2: Дмитрий became "Deleted Account" without author photo; Елена gained author_666;
    # msg 3 disappeared; msg 4 lost photo link; msg 6 replies to deleted msg 3!
    (d2 / "messages.html").write_text(
        _html_page(
            "Чат 2.0",
            "".join(
                [
                    _html_message(
                        1,
                        "01 January 2025, 09:00:00",
                        "Реплика Дмитрия",
                        sender_name="Deleted Account",
                        reactions=[("❤️", 4)],
                    ),
                    _html_message(
                        2,
                        "01 January 2025, 09:01:00",
                        "Реплика без фото в 1-м экспорте",
                        sender_name="Елена",
                        author_id=666,
                    ),
                    _html_message(
                        4,
                        "01 January 2025, 09:03:00",
                        "Скриншот",
                        sender_name="Deleted Account",
                        media_title="photo_4.jpg",
                        media_href=None,
                    ),
                    _html_message(
                        5,
                        "01 January 2025, 09:04:00",
                        "Спорный автор",
                        sender_name="Конфликт",
                        author_id=888,
                    ),
                    _html_message(
                        6,
                        "02 January 2025, 10:00:00",
                        "Ответ на удалённую реплику #3",
                        sender_name="Елена",
                        author_id=666,
                        reply_to=3,
                    ),
                ]
            ),
        ),
        encoding="utf-8",
    )

    res = ExportMergeService().merge([ExportInput(d2), ExportInput(d1)])
    by_id = {m.external_id: m for m in res.messages}

    # Msg 1 preserved user555 & readable name "Дмитрий" despite Deleted Account in export 2!
    assert by_id["1"].sender_external_id == "user555"
    assert by_id["1"].sender_name == "Дмитрий"
    assert by_id["1"].identity_preserved_from_older is True
    assert by_id["1"].became_deleted_account is True
    assert len(by_id["1"].reaction_history) == 2
    assert len(by_id["1"].reactions) == 1
    assert by_id["1"].reactions[0]["count"] == 4
    assert "❤️" in str(by_id["1"].reactions[0]["emoji"])

    # Msg 2 upgraded from unresolved -> user666!
    assert by_id["2"].sender_external_id == "user666"
    assert by_id["2"].identity_upgraded_from_newer is True

    # Msg 3 recovered and msg 6 reply counted!
    assert by_id["3"].merge_status == "recovered_deleted"
    assert res.manifest.counts["recovered_reply_targets"] == 1

    # Msg 4 retained included attachment path over placeholder!
    assert by_id["4"].media_reconciled is True
    assert any(a.path == "photos/photo_4.jpg" for a in by_id["4"].attachments)

    # Msg 5 recorded explicit identity conflict!
    assert by_id["5"].identity_conflict is True
    assert len(res.manifest.identity_conflicts) == 1


def test_merge_accepts_renamed_chat_with_high_overlap_and_rejects_unrelated_chats(
    tmp_path: Path,
) -> None:
    shared_msgs = [
        {
            "id": i,
            "type": "message",
            "date": f"2025-01-01T09:{i:02d}:00+00:00",
            "from": "Анна",
            "from_id": "u1",
            "text": f"Общая реплика #{i}",
        }
        for i in range(1, 11)
    ]
    a = _write_json_export(tmp_path / "a.json", shared_msgs, chat_id="id-old", name="Старое имя")
    b = _write_json_export(
        tmp_path / "b.json",
        [
            *shared_msgs,
            {
                "id": 11,
                "type": "message",
                "date": "2025-01-02T09:00:00+00:00",
                "from": "Анна",
                "from_id": "u1",
                "text": "Новая реплика",
            },
        ],
        chat_id="id-new",
        name="Новое имя",
    )
    ok = ExportMergeService().merge([ExportInput(a), ExportInput(b)])
    assert ok.manifest.compatibility_basis == "content_overlap_verified"
    assert "conversation_title_changed_across_exports" in ok.manifest.warnings

    unrelated = _write_json_export(
        tmp_path / "unrelated.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2024-05-05T12:00:00+00:00",
                "from": "Другой",
                "from_id": "u999",
                "text": "Совершенно другой чат",
            }
        ],
        chat_id="chat-other",
        name="Другой чат",
    )
    with pytest.raises(ExportMergeCompatibilityError):
        ExportMergeService().merge([ExportInput(a), ExportInput(unrelated)])

    with pytest.raises(ExportMergeError):
        ExportMergeService().merge([ExportInput(a)])


def test_merge_deduplicates_identical_exports_with_warning(tmp_path: Path) -> None:
    exp1, _ = _sample_pair(tmp_path)
    copy = tmp_path / "copy.json"
    copy.write_bytes(exp1.read_bytes())
    res = ExportMergeService().merge([ExportInput(exp1), ExportInput(copy)])
    assert res.manifest.counts["export_count"] == 1
    assert any("duplicate_identical_export_skipped" in w for w in res.manifest.warnings)


def test_portable_merged_json_round_trip_and_cli_prints_no_raw_text(tmp_path: Path) -> None:
    exp1, exp2 = _sample_pair(tmp_path)
    out_json = tmp_path / "merged.json"
    manifest_json = tmp_path / "manifest.json"

    proc = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "merge_telegram_exports.py"),
            str(exp2),
            str(exp1),
            "--out",
            str(out_json),
            "--manifest",
            str(manifest_json),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    stdout_manifest = json.loads(proc.stdout)
    assert stdout_manifest["counts"]["recovered_deleted"] == 1
    # Privacy check: CLI stdout never prints raw private message bodies!
    assert "Удалённое позже сообщение" not in proc.stdout
    assert "Текст после правки" not in proc.stdout

    parsed_msgs = list(TelegramParser().iter_messages(out_json))
    assert [m.external_id for m in parsed_msgs] == ["1", "2", "3", "4"]
    assert parsed_msgs[2].text == "Текст после правки"
    assert json.loads(manifest_json.read_text(encoding="utf-8"))["merge_hash"] == (
        stdout_manifest["merge_hash"]
    )


def test_import_merged_exports_creates_revisions_replies_observations_and_is_searchable(
    db_session: Session, tmp_path: Path
) -> None:
    exp1, exp2 = _sample_pair(tmp_path)
    corpus = Corpus(name="Слитый архив", language="ru")
    db_session.add(corpus)
    db_session.commit()
    store = ContentAddressedStore(tmp_path / "objects")

    res = ImportService(db_session).import_merged_exports(
        corpus,
        [ExportInput(exp2), ExportInput(exp1)],
        store=store,
    )
    assert res.imported_messages == 4
    assert res.merge_manifest["counts"]["recovered_deleted"] == 1
    assert res.merge_manifest["counts"]["recovered_reply_targets"] == 1

    # Message #3 has BOTH v1 ("Текст до правки") and v2 ("Текст после правки") revisions!
    msg3 = db_session.scalar(select(Message).where(Message.external_id == "3"))
    assert msg3 is not None
    revs3 = list(
        db_session.scalars(
            select(MessageRevision)
            .where(MessageRevision.message_id == msg3.id)
            .order_by(MessageRevision.revision_number.asc())
        )
    )
    assert [r.text for r in revs3] == ["Текст до правки", "Текст после правки"]

    # Message #4's explicit reply to recovered deleted message #2 is wired as REPLIES_TO!
    msg2 = db_session.scalar(select(Message).where(Message.external_id == "2"))
    msg4 = db_session.scalar(select(Message).where(Message.external_id == "4"))
    assert msg2 is not None and msg4 is not None
    rel = db_session.scalar(
        select(ResponseRelation).where(
            ResponseRelation.source_message_id == msg4.id,
            ResponseRelation.target_message_id == msg2.id,
            ResponseRelation.explicit.is_(True),
        )
    )
    assert rel is not None

    # SnapshotMessageObservation records exact presence_status & reactions for every message!
    obs2 = db_session.scalar(
        select(SnapshotMessageObservation).where(
            SnapshotMessageObservation.snapshot_id == res.snapshot_id,
            SnapshotMessageObservation.message_id == msg2.id,
        )
    )
    assert obs2 is not None and obs2.presence_status == "recovered_deleted"

    # ArchiveSearch + SourceReader work end-to-end on recovered deleted msg #2 and reply msg #4!
    hits = ArchiveSearchService(db_session).search_page(
        corpus.id, "Удалённое позже", snapshot_id=res.snapshot_id, mode="phrase"
    )
    assert len(hits.hits) == 1 and hits.hits[0].message_id == msg2.id

    src4 = SourceReaderService(db_session).read_scoped_source(
        corpus.id, res.snapshot_id, msg4.id
    )
    assert src4.reply_target_status == "resolved_in_snapshot"
    assert src4.reply_target is not None and src4.reply_target.message_id == msg2.id

    # Reimporting the exact same merged exports is idempotent on revisions (no duplicates)!
    res2 = ImportService(db_session).import_merged_exports(
        corpus,
        [ExportInput(exp1), ExportInput(exp2)],
        store=store,
    )
    revs3_after = list(
        db_session.scalars(
            select(MessageRevision).where(MessageRevision.message_id == msg3.id)
        )
    )
    assert len(revs3_after) == 2
    assert res2.snapshot_id != res.snapshot_id


def test_single_export_reaction_only_reimport_preserves_per_snapshot_observations_and_immutability(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Реакции", language="ru")
    db_session.add(corpus)
    db_session.commit()
    store = ContentAddressedStore(tmp_path / "objects")

    msg = {
        "id": 1,
        "type": "message",
        "date": "2025-01-01T09:00:00+00:00",
        "from": "Анна",
        "from_id": "u1",
        "text": "Реплика с меняющимися реакциями",
        "reactions": [],
    }
    p1 = {"id": "c-rx", "name": "Rx", "messages": [msg]}
    obj1 = store.put_stream(io.BytesIO(json.dumps(p1, ensure_ascii=False).encode()))
    s1 = (
        ImportService(db_session)
        .import_object(corpus, obj1, "s1.json", "application/json", "telegram")
        .snapshot_id
    )

    msg2 = {**msg, "reactions": [{"emoji": "👍", "count": 1}]}
    p2 = {"id": "c-rx", "name": "Rx", "messages": [msg2]}
    obj2 = store.put_stream(io.BytesIO(json.dumps(p2, ensure_ascii=False).encode()))
    s2 = (
        ImportService(db_session)
        .import_object(corpus, obj2, "s2.json", "application/json", "telegram")
        .snapshot_id
    )

    m_row = db_session.scalar(select(Message).where(Message.external_id == "1"))
    assert m_row is not None
    obs1 = db_session.scalar(
        select(SnapshotMessageObservation).where(
            SnapshotMessageObservation.snapshot_id == s1,
            SnapshotMessageObservation.message_id == m_row.id,
        )
    )
    obs2 = db_session.scalar(
        select(SnapshotMessageObservation).where(
            SnapshotMessageObservation.snapshot_id == s2,
            SnapshotMessageObservation.message_id == m_row.id,
        )
    )
    assert obs1 is not None and obs2 is not None
    assert obs1.reactions == []
    assert obs2.reactions == [{"emoji": "👍", "count": 1}]
    assert obs1.reactions_hash != obs2.reactions_hash

    # Immutability guard blocks mutating or deleting SnapshotMessageObservation!
    obs2.presence_status = "tampered"
    with pytest.raises(ValueError, match="immutable"):
        db_session.commit()
    db_session.rollback()


def test_resumable_import_records_observations_for_messages_before_and_after_checkpoint(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Resume Obs", language="ru")
    db_session.add(corpus)
    db_session.commit()
    store = ContentAddressedStore(tmp_path / "objects")

    rows = [
        {
            "id": i,
            "type": "message",
            "date": f"2025-01-01T09:{i:02d}:00+00:00",
            "from": "Анна",
            "from_id": "u1",
            "text": f"Сообщение {i}",
            "reactions": [{"emoji": "⭐", "count": i}],
        }
        for i in range(1, 6)
    ]
    obj = store.put_stream(
        io.BytesIO(json.dumps({"id": "c-res", "name": "R", "messages": rows}).encode())
    )
    svc = ImportService(db_session)
    with pytest.raises(ImportInterrupted) as exc_info:
        svc.import_object(
            corpus, obj, "r.json", "application/json", "telegram", interrupt_after=2
        )
    resumed = svc.resume_import(exc_info.value.run_id)
    observations = list(
        db_session.scalars(
            select(SnapshotMessageObservation).where(
                SnapshotMessageObservation.snapshot_id == resumed.snapshot_id
            )
        )
    )
    assert len(observations) == 5
    counts = sorted(o.reactions[0]["count"] for o in observations)
    assert counts == [1, 2, 3, 4, 5]


def test_http_multipart_merge_endpoint_json_and_tar_html_and_error_handling(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from prometheus_observatory import api as api_mod

    monkeypatch.setattr(api_mod.get_settings(), "object_store", tmp_path / "objects")
    corpus = Corpus(name="HTTP Merge", language="ru")
    db_session.add(corpus)
    db_session.commit()
    client = _make_client(db_session)

    exp1, exp2 = _sample_pair(tmp_path)
    res = client.post(
        f"/api/corpora/{corpus.id}/imports/merge",
        files=[
            ("files", ("exp2.json", exp2.read_bytes(), "application/json")),
            ("files", ("exp1.json", exp1.read_bytes(), "application/json")),
        ],
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["imported_messages"] == 4
    assert body["merge_manifest"]["counts"]["recovered_deleted"] == 1

    # Single file refused with 422
    one_file = client.post(
        f"/api/corpora/{corpus.id}/imports/merge",
        files=[("files", ("only1.json", exp1.read_bytes(), "application/json"))],
    )
    assert one_file.status_code == 422

    # Unknown corpus -> 404
    missing = client.post(
        "/api/corpora/does-not-exist/imports/merge",
        files=[
            ("files", ("exp1.json", exp1.read_bytes(), "application/json")),
            ("files", ("exp2.json", exp2.read_bytes(), "application/json")),
        ],
    )
    assert missing.status_code == 404

    # Telegram HTML tarball upload through HTTP multipart merge endpoint!
    t1 = tmp_path / "h1.tar"
    t2 = tmp_path / "h2.tar"
    for tar_path, nodes in [
        (
            t1,
            _html_message(1, "01 January 2025, 09:00:00", "Первая", sender_name="А", author_id=1)
            + _html_message(
                2, "01 January 2025, 09:01:00", "Удалена", sender_name="А", author_id=1
            ),
        ),
        (
            t2,
            _html_message(1, "01 January 2025, 09:00:00", "Первая", sender_name="А", author_id=1)
            + _html_message(3, "02 January 2025, 09:00:00", "Новая", sender_name="А", author_id=1),
        ),
    ]:
        html_bytes = _html_page("Tar Chat", nodes).encode("utf-8")
        with tarfile.open(tar_path, "w") as tf:
            info = tarfile.TarInfo(name="messages.html")
            info.size = len(html_bytes)
            tf.addfile(info, io.BytesIO(html_bytes))

    tar_res = client.post(
        f"/api/corpora/{corpus.id}/imports/merge?platform=telegram_html",
        files=[
            ("files", ("h1.tar", t1.read_bytes(), "application/x-tar")),
            ("files", ("h2.tar", t2.read_bytes(), "application/x-tar")),
        ],
    )
    assert tar_res.status_code == 200, tar_res.text
    assert tar_res.json()["merge_manifest"]["counts"]["recovered_deleted"] == 1
    assert tar_res.json()["merge_manifest"]["counts"]["total_merged_messages"] == 3


def test_sequential_single_imports_mark_vanished_messages_recovered_deleted_and_carry_other_convs(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Seq Del", language="ru")
    db_session.add(corpus)
    db_session.commit()
    store = ContentAddressedStore(tmp_path / "objects")

    # Import chat A with messages 1 and 2
    a1 = {
        "id": "chat-a",
        "name": "A",
        "messages": [
            {"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": "A1"},
            {"id": 2, "type": "message", "date": "2025-01-01T09:01:00+00:00", "text": "A2"},
        ],
    }
    s1 = (
        ImportService(db_session)
        .import_object(
            corpus,
            store.put_stream(io.BytesIO(json.dumps(a1).encode())),
            "a1.json",
            "application/json",
            "telegram",
        )
        .snapshot_id
    )
    # Import chat B (so chat A is carried_from_parent in s2!)
    b1 = {
        "id": "chat-b",
        "name": "B",
        "messages": [
            {"id": 1, "type": "message", "date": "2025-01-02T09:00:00+00:00", "text": "B1"}
        ],
    }
    s2 = (
        ImportService(db_session)
        .import_object(
            corpus,
            store.put_stream(io.BytesIO(json.dumps(b1).encode())),
            "b1.json",
            "application/json",
            "telegram",
        )
        .snapshot_id
    )
    # Reimport chat A with message 2 deleted!
    a2 = {
        "id": "chat-a",
        "name": "A",
        "messages": [
            {"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": "A1"},
            {"id": 3, "type": "message", "date": "2025-01-03T09:00:00+00:00", "text": "A3"},
        ],
    }
    s3 = (
        ImportService(db_session)
        .import_object(
            corpus,
            store.put_stream(io.BytesIO(json.dumps(a2).encode())),
            "a2.json",
            "application/json",
            "telegram",
        )
        .snapshot_id
    )
    assert s1 != s2 != s3
    obs_s2 = {
        o.presence_status
        for o in db_session.scalars(
            select(SnapshotMessageObservation).where(
                SnapshotMessageObservation.snapshot_id == s2
            )
        )
    }
    assert obs_s2 == {"observed", "carried_from_parent"}

    msg_a2 = db_session.scalar(select(Message).where(Message.external_id == "2"))
    assert msg_a2 is not None
    obs_a2_s3 = db_session.scalar(
        select(SnapshotMessageObservation).where(
            SnapshotMessageObservation.snapshot_id == s3,
            SnapshotMessageObservation.message_id == msg_a2.id,
        )
    )
    assert obs_a2_s3 is not None and obs_a2_s3.presence_status == "recovered_deleted"


def test_merge_prefers_explicit_header_over_joined_inheritance_on_page_boundary(
    tmp_path: Path,
) -> None:
    d1 = tmp_path / "j1"
    d2 = tmp_path / "j2"
    d1.mkdir()
    d2.mkdir()
    # In d1, msg 2 has an explicit from_name header ("Ольга", author 42).
    (d1 / "messages.html").write_text(
        _html_page(
            "Boundary",
            _html_message(1, "01 January 2025, 09:00:00", "M1", sender_name="Иван", author_id=10)
            + _html_message(
                2,
                "01 January 2025, 09:01:00",
                "M2",
                sender_name="Ольга",
                author_id=42,
                joined=False,
            ),
        ),
        encoding="utf-8",
    )
    # In d2, msg 2 is joined under Иван (same basis priority, but joined=True loses to explicit!).
    (d2 / "messages.html").write_text(
        _html_page(
            "Boundary",
            _html_message(1, "01 January 2025, 09:00:00", "M1", sender_name="Иван", author_id=10)
            + _html_message(2, "01 January 2025, 09:01:00", "M2", joined=True)
            + _html_message(3, "02 January 2025, 09:00:00", "M3", sender_name="Иван", author_id=10),
        ),
        encoding="utf-8",
    )
    res = ExportMergeService().merge([ExportInput(d1), ExportInput(d2)])
    by_id = {m.external_id: m for m in res.messages}
    assert by_id["2"].sender_external_id == "user42"
    assert by_id["2"].sender_name == "Ольга"
    assert by_id["2"].sender_renamed is False
    assert by_id["2"].identity_conflict is True


def test_merge_handles_zero_messages_and_missing_paths_cleanly(tmp_path: Path) -> None:
    empty = _write_json_export(tmp_path / "empty.json", [])
    other = _write_json_export(
        tmp_path / "one.json",
        [{"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": "x"}],
    )
    with pytest.raises(ExportMergeError, match="zero parseable messages"):
        ExportMergeService().merge([ExportInput(empty), ExportInput(other)])
    with pytest.raises(FileNotFoundError):
        ExportMergeService().merge([ExportInput(tmp_path / "missing.json"), ExportInput(other)])


def test_merge_preserves_explicit_input_order_when_requested(tmp_path: Path) -> None:
    e1 = _write_json_export(
        tmp_path / "first.json",
        [
            {"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": "Ввод 1"},
            {"id": 2, "type": "message", "date": "2025-01-05T09:00:00+00:00", "text": "Позже"},
        ],
    )
    e2 = _write_json_export(
        tmp_path / "second.json",
        [{"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": "Ввод 2"}],
    )
    res = ExportMergeService().merge(
        [ExportInput(e1), ExportInput(e2)], preserve_input_order=True
    )
    by_id = {m.external_id: m for m in res.messages}
    assert [r.text for r in by_id["1"].revisions] == ["Ввод 1", "Ввод 2"]


def test_merge_writes_manifest_and_preserves_reactions_on_deleted_messages(tmp_path: Path) -> None:
    e1 = _write_json_export(
        tmp_path / "r1.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "text": "Живое",
                "reactions": [{"emoji": "👍", "count": 1}],
            },
            {
                "id": 2,
                "type": "message",
                "date": "2025-01-01T09:05:00+00:00",
                "text": "Удалённое с реакцией",
                "reactions": [{"emoji": "🔥", "count": 7}],
            },
        ],
    )
    e2 = _write_json_export(
        tmp_path / "r2.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "text": "Живое",
                "reactions": [{"emoji": "👍", "count": 5}],
            },
            {
                "id": 3,
                "type": "message",
                "date": "2025-01-01T09:10:00+00:00",
                "text": "Новое позже",
            },
        ],
    )
    res = ExportMergeService().merge([ExportInput(e1), ExportInput(e2)])
    by_id = {m.external_id: m for m in res.messages}
    assert by_id["2"].reactions == [{"emoji": "🔥", "count": 7}]
    out = tmp_path / "out.json"
    write_merged_telegram_json(res, out)
    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["hetaira_merge_manifest"]["counts"]["recovered_deleted"] == 1
    assert written["messages"][1]["reactions"] == [{"emoji": "🔥", "count": 7}]


def test_merge_rejects_unrelated_default_title_html_and_empty_text_overlap(
    tmp_path: Path,
) -> None:
    # 1. Two unrelated HTML chats both using Telegram's default `<title>Exported Data</title>`
    cooking = tmp_path / "cooking_html"
    work = tmp_path / "work_html"
    cooking.mkdir()
    work.mkdir()
    (cooking / "messages.html").write_text(
        _html_page(
            "Exported Data",
            _html_message(1, "01 January 2023, 09:00:00", "Add 2 cups of flour", sender_name="Chef")
            + _html_message(2, "01 January 2023, 09:05:00", "Bake at 180C", sender_name="Chef"),
        ),
        encoding="utf-8",
    )
    (work / "messages.html").write_text(
        _html_page(
            "Exported Data",
            _html_message(
                1, "01 January 2025, 09:00:00", "Deploy prod cluster now", sender_name="CTO"
            )
            + _html_message(
                2, "01 January 2025, 09:05:00", "Rollback DB migration", sender_name="CTO"
            ),
        ),
        encoding="utf-8",
    )
    with pytest.raises(ExportMergeCompatibilityError):
        ExportMergeService().merge([ExportInput(cooking), ExportInput(work)])

    # Same day, same default title, completely different senders & texts must also be rejected!
    work_same_day = tmp_path / "work_same_day"
    work_same_day.mkdir()
    (work_same_day / "messages.html").write_text(
        _html_page(
            "Exported Data",
            _html_message(
                1, "01 January 2023, 14:15:00", "Deploy prod cluster now", sender_name="CTO"
            )
            + _html_message(
                2, "01 January 2023, 14:20:00", "Rollback DB migration", sender_name="CTO"
            ),
        ),
        encoding="utf-8",
    )
    with pytest.raises(ExportMergeCompatibilityError):
        ExportMergeService().merge([ExportInput(cooking), ExportInput(work_same_day)])

    # 2. Cross-ID JSON chats sharing only a single empty-text media message id=1 must be rejected!
    alpha = _write_json_export(
        tmp_path / "alpha.json",
        [
            {"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": ""},
            *[
                {
                    "id": i,
                    "type": "message",
                    "date": f"2025-01-01T09:{i:02d}:00+00:00",
                    "text": f"Alpha {i}",
                }
                for i in range(2, 10)
            ],
        ],
        chat_id="chat-alpha",
        name="Alpha",
    )
    beta = _write_json_export(
        tmp_path / "beta.json",
        [
            {"id": 1, "type": "message", "date": "2025-01-01T09:30:00+00:00", "text": ""},
            *[
                {
                    "id": i,
                    "type": "message",
                    "date": f"2025-01-01T10:{i - 20:02d}:00+00:00",
                    "text": f"Beta {i}",
                }
                for i in range(20, 28)
            ],
        ],
        chat_id="chat-beta",
        name="Beta",
    )
    with pytest.raises(ExportMergeCompatibilityError, match="non-empty overlapping"):
        ExportMergeService().merge([ExportInput(alpha), ExportInput(beta)])


def test_merge_auto_ordering_handles_same_max_sent_at_deletions_and_edits(
    tmp_path: Path,
) -> None:
    # 1. Deletion without a newer message (same max_sent_at & max_numeric_id, fewer messages in new)
    old = _write_json_export(
        tmp_path / "old_del.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "text": "Before edit",
                "reactions": [],
            },
            {
                "id": 2,
                "type": "message",
                "date": "2025-01-01T09:05:00+00:00",
                "text": "Will be deleted",
            },
            {"id": 3, "type": "message", "date": "2025-01-01T09:10:00+00:00", "text": "Last msg"},
        ],
    )
    new = _write_json_export(
        tmp_path / "new_del.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "edited": "2025-01-10T12:00:00+00:00",
                "text": "After edit",
                "reactions": [{"emoji": "👍", "count": 5}],
            },
            {"id": 3, "type": "message", "date": "2025-01-01T09:10:00+00:00", "text": "Last msg"},
        ],
    )
    for pair in ([old, new], [new, old]):
        res = ExportMergeService().merge([ExportInput(p) for p in pair])
        by_id = {m.external_id: m for m in res.messages}
        assert [r.text for r in by_id["1"].revisions] == ["Before edit", "After edit"]
        assert by_id["1"].reactions == [{"emoji": "👍", "count": 5}]
        assert by_id["2"].merge_status == "recovered_deleted"
        assert res.manifest.counts["recovered_deleted"] == 1

    # Even without any edit timestamp, post-deletion shrinkage must keep old before new!
    new_no_edit = _write_json_export(
        tmp_path / "new_del_no_edit.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "text": "Before edit",
            },
            {"id": 3, "type": "message", "date": "2025-01-01T09:10:00+00:00", "text": "Last msg"},
        ],
    )
    res_shrink = ExportMergeService().merge([ExportInput(new_no_edit), ExportInput(old)])
    assert res_shrink.manifest.counts["recovered_deleted"] == 1

    # 2. Edits on identical message sets across 10 hash variations must NEVER flip!
    for idx in range(10):
        a = _write_json_export(
            tmp_path / f"orig_{idx}.json",
            [
                {
                    "id": 1,
                    "type": "message",
                    "date": "2025-01-01T09:00:00+00:00",
                    "text": f"Original text {idx}",
                },
                {"id": 2, "type": "message", "date": "2025-01-06T09:00:00+00:00", "text": "Anchor"},
            ],
        )
        b = _write_json_export(
            tmp_path / f"edit_{idx}.json",
            [
                {
                    "id": 1,
                    "type": "message",
                    "date": "2025-01-01T09:00:00+00:00",
                    "edited": "2025-01-05T12:00:00+00:00",
                    "text": f"Edited text {idx}",
                },
                {"id": 2, "type": "message", "date": "2025-01-06T09:00:00+00:00", "text": "Anchor"},
            ],
        )
        merged = ExportMergeService().merge([ExportInput(b), ExportInput(a)])
        by_id = {m.external_id: m for m in merged.messages}
        assert [r.text for r in by_id["1"].revisions] == [
            f"Original text {idx}",
            f"Edited text {idx}",
        ]


def test_merge_reconciles_json_deleted_account_and_name_revert(tmp_path: Path) -> None:
    # 1. Telegram JSON `"from": null` deleted account keeps historical readable name!
    j1 = _write_json_export(
        tmp_path / "da1.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "from": "Дмитрий",
                "from_id": "user555",
                "text": "Привет",
            }
        ],
    )
    j2 = _write_json_export(
        tmp_path / "da2.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "from": None,
                "from_id": "user555",
                "text": "Привет",
            },
            {"id": 2, "type": "message", "date": "2025-01-02T09:00:00+00:00", "text": "Новое"},
        ],
    )
    res_da = ExportMergeService().merge([ExportInput(j1), ExportInput(j2)])
    by_id_da = {m.external_id: m for m in res_da.messages}
    assert by_id_da["1"].sender_name == "Дмитрий"
    assert by_id_da["1"].became_deleted_account is True
    assert by_id_da["1"].sender_renamed is False

    # 2. Name revert Alice -> Bob -> Alice resolves back to Alice!
    n1 = _write_json_export(
        tmp_path / "n1.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "from": "Alice",
                "from_id": "u1",
                "text": "Hi",
            }
        ],
    )
    n2 = _write_json_export(
        tmp_path / "n2.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "from": "Bob",
                "from_id": "u1",
                "text": "Hi",
            },
            {"id": 2, "type": "message", "date": "2025-01-02T09:00:00+00:00", "text": "M2"},
        ],
    )
    n3 = _write_json_export(
        tmp_path / "n3.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "from": "Alice",
                "from_id": "u1",
                "text": "Hi",
            },
            {"id": 2, "type": "message", "date": "2025-01-02T09:00:00+00:00", "text": "M2"},
            {"id": 3, "type": "message", "date": "2025-01-03T09:00:00+00:00", "text": "M3"},
        ],
    )
    res_rev = ExportMergeService().merge([ExportInput(n3), ExportInput(n1), ExportInput(n2)])
    by_id_rev = {m.external_id: m for m in res_rev.messages}
    assert by_id_rev["1"].sender_name == "Alice"
    assert by_id_rev["1"].sender_renamed is True


def test_http_merge_dedupes_source_hash_redacts_temp_paths_and_returns_422_on_malformed(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROMETHEUS_OBJECT_STORE", str(tmp_path / "obj"))
    from prometheus_observatory.config import get_settings

    get_settings.cache_clear()
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    client = TestClient(app, raise_server_exceptions=False)

    corpus = Corpus(name="HTTP Security Merge", language="ru")
    db_session.add(corpus)
    db_session.commit()

    exp1, exp2 = _sample_pair(tmp_path)
    # 1. Identical uploads twice -> identical source_hash & ZERO temp-dir path leaks!
    r1 = client.post(
        f"/api/corpora/{corpus.id}/imports/merge",
        files=[
            ("files", ("e1.json", exp1.read_bytes(), "application/json")),
            ("files", ("e2.json", exp2.read_bytes(), "application/json")),
        ],
    )
    r2 = client.post(
        f"/api/corpora/{corpus.id}/imports/merge",
        files=[
            ("files", ("e2.json", exp2.read_bytes(), "application/json")),
            ("files", ("e1.json", exp1.read_bytes(), "application/json")),
        ],
    )
    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json()["source_hash"] == r2.json()["source_hash"]
    for exp_summary in r1.json()["merge_manifest"]["exports"]:
        assert "/" not in exp_summary["path"] and "\\" not in exp_summary["path"]

    # 2. Very long filename (> 300 bytes) succeeds cleanly without OSError 500!
    long_name = ("a" * 300) + ".json"
    r_long = client.post(
        f"/api/corpora/{corpus.id}/imports/merge",
        files=[
            ("files", (long_name, exp1.read_bytes(), "application/json")),
            ("files", ("e2.json", exp2.read_bytes(), "application/json")),
        ],
    )
    assert r_long.status_code == 200

    # 3. Malformed JSON, truncated tar.gz, and HTML uploaded as JSON all return 422 (not 500)!
    bad_json = client.post(
        f"/api/corpora/{corpus.id}/imports/merge",
        files=[
            ("files", ("bad1.json", b"{not valid json", "application/json")),
            ("files", ("e2.json", exp2.read_bytes(), "application/json")),
        ],
    )
    assert bad_json.status_code == 422

    bad_tar = client.post(
        f"/api/corpora/{corpus.id}/imports/merge?platform=telegram_html",
        files=[
            ("files", ("trunc.tar.gz", b"\x1f\x8b\x08\x00truncated", "application/gzip")),
            ("files", ("trunc2.tar.gz", b"\x1f\x8b\x08\x00truncated", "application/gzip")),
        ],
    )
    assert bad_tar.status_code == 422

    html_as_json = client.post(
        f"/api/corpora/{corpus.id}/imports/merge?platform=telegram",
        files=[
            ("files", ("page.json", b"<html><body>hi</body></html>", "application/json")),
            ("files", ("e2.json", exp2.read_bytes(), "application/json")),
        ],
    )
    assert html_as_json.status_code == 422


def test_incremental_merge_preserves_aba_revisions_and_resumes_merged_html_runs(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Incremental ABA", language="ru")
    db_session.add(corpus)
    db_session.commit()
    store = ContentAddressedStore(tmp_path / "objects")
    svc = ImportService(db_session)
    svc.settings = svc.settings.model_copy(update={"import_batch_size": 2})

    # 1. Single-import e1 ("Version A"), then merge [e1, e2, e3] ("Version A" -> "B" -> "A")!
    e1 = _write_json_export(
        tmp_path / "aba1.json",
        [{"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": "Version A"}],
    )
    e2 = _write_json_export(
        tmp_path / "aba2.json",
        [
            {"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": "Version B"},
            {"id": 2, "type": "message", "date": "2025-01-02T09:00:00+00:00", "text": "M2"},
        ],
    )
    e3 = _write_json_export(
        tmp_path / "aba3.json",
        [
            {"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": "Version A"},
            {"id": 2, "type": "message", "date": "2025-01-02T09:00:00+00:00", "text": "M2"},
            {"id": 3, "type": "message", "date": "2025-01-03T09:00:00+00:00", "text": "M3"},
        ],
    )
    with e1.open("rb") as fh:
        svc.import_object(
            corpus, store.put_stream(fh), "aba1.json", "application/json", "telegram"
        )
    svc.import_merged_exports(
        corpus, [ExportInput(e1), ExportInput(e2), ExportInput(e3)], store=store
    )
    msg1 = db_session.scalar(select(Message).where(Message.external_id == "1"))
    assert msg1 is not None
    revs1 = [
        r.text
        for r in db_session.scalars(
            select(MessageRevision)
            .where(MessageRevision.message_id == msg1.id)
            .order_by(MessageRevision.revision_number.asc())
        )
    ]
    assert revs1 == ["Version A", "Version B", "Version A"]

    # 2. Interrupted merged telegram_html ImportRun resumes cleanly with all revisions & presence!
    html_corpus = Corpus(name="Resumable HTML Merge", language="ru")
    db_session.add(html_corpus)
    db_session.commit()
    d1, d2 = tmp_path / "rh1", tmp_path / "rh2"
    d1.mkdir()
    d2.mkdir()
    (d1 / "messages.html").write_text(
        _html_page(
            "Resume HTML",
            _html_message(1, "01 January 2025, 09:00:00", "До", sender_name="А", author_id=1)
            + _html_message(
                2, "01 January 2025, 09:01:00", "Удалена", sender_name="А", author_id=1
            ),
        ),
        encoding="utf-8",
    )
    (d2 / "messages.html").write_text(
        _html_page(
            "Resume HTML",
            _html_message(1, "01 January 2025, 09:00:00", "После", sender_name="А", author_id=1)
            + _html_message(
                3, "02 January 2025, 09:00:00", "Ответ", sender_name="Б", author_id=2, reply_to=2
            )
            + _html_message(4, "02 January 2025, 09:05:00", "Четв", sender_name="Б", author_id=2),
        ),
        encoding="utf-8",
    )
    with pytest.raises(ImportInterrupted) as exc_info:
        svc.import_merged_exports(
            html_corpus, [ExportInput(d1), ExportInput(d2)], store=store, interrupt_after=2
        )
    resumed = svc.resume_import(exc_info.value.run_id)
    assert resumed.imported_messages == 4
    assert resumed.snapshot_id is not None

    obs = {
        db_session.get(Message, o.message_id).external_id: o.presence_status  # type: ignore[union-attr]
        for o in db_session.scalars(
            select(SnapshotMessageObservation).where(
                SnapshotMessageObservation.snapshot_id == resumed.snapshot_id
            )
        )
    }
    assert obs == {"1": "observed", "2": "recovered_deleted", "3": "observed", "4": "observed"}


def test_merge_handles_unicode_superscript_ids_and_media_only_tombstones(tmp_path: Path) -> None:
    e1 = _write_json_export(
        tmp_path / "edge1.json",
        [
            {
                "id": "2²",
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "text": "Суперскрипт",
            },
            {
                "id": 10,
                "type": "message",
                "date": "2025-01-01T09:05:00+00:00",
                "text": "",
                "photo": "photos/p.jpg",
            },
        ],
    )
    e2 = _write_json_export(
        tmp_path / "edge2.json",
        [
            {
                "id": "2²",
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "text": "Суперскрипт",
            },
            {
                "id": 10,
                "type": "deleted_message",
                "date": "2025-01-01T09:05:00+00:00",
                "text": "",
            },
            {"id": 11, "type": "message", "date": "2025-01-02T09:00:00+00:00", "text": "Новое"},
        ],
    )
    res = ExportMergeService().merge([ExportInput(e1), ExportInput(e2)])
    by_id = {m.external_id: m for m in res.messages}
    assert by_id["2²"].latest_text == "Суперскрипт"
    assert by_id["10"].tombstone is True
    assert by_id["10"].merge_status == "tombstoned"
    assert [r.revision_kind for r in by_id["10"].revisions] == ["original", "deleted"]


def test_merge_pairwise_ordering_handles_deleted_edited_partial_history_and_cross_tz(
    tmp_path: Path,
) -> None:
    # (a) Deleting a previously-edited message must NOT invert chronological order!
    old_a = _write_json_export(
        tmp_path / "old_del_edit.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "text": "Before edit",
                "reactions": [],
            },
            {
                "id": 2,
                "type": "message",
                "date": "2025-01-02T09:00:00+00:00",
                "edited": "2025-01-09T10:00:00+00:00",
                "text": "Edited then deleted",
            },
            {"id": 3, "type": "message", "date": "2025-01-05T09:00:00+00:00", "text": "Tail"},
        ],
    )
    new_a = _write_json_export(
        tmp_path / "new_del_edit.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "edited": "2025-01-08T10:00:00+00:00",
                "text": "After edit",
                "reactions": [{"emoji": "👍", "count": 5}],
            },
            {"id": 3, "type": "message", "date": "2025-01-05T09:00:00+00:00", "text": "Tail"},
        ],
    )
    res_a = ExportMergeService().merge([ExportInput(new_a), ExportInput(old_a)])
    by_id_a = {m.external_id: m for m in res_a.messages}
    assert [r.text for r in by_id_a["1"].revisions] == ["Before edit", "After edit"]
    assert by_id_a["2"].merge_status == "recovered_deleted"

    # Even if msg 1 is unedited and only gains reactions after msg 2 is deleted!
    new_a2 = _write_json_export(
        tmp_path / "new_del_rx.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "text": "Before edit",
                "reactions": [{"emoji": "🔥", "count": 9}],
            },
            {"id": 3, "type": "message", "date": "2025-01-05T09:00:00+00:00", "text": "Tail"},
        ],
    )
    res_a2 = ExportMergeService().merge([ExportInput(new_a2), ExportInput(old_a)])
    assert res_a2.manifest.counts["recovered_deleted"] == 1

    # (b) Older partial HTML export (id=50..55, "Alice") vs newer full HTML export (id=1..55,
    #     "Deleted Account") must order [partial_old, full_new]!
    p_old = tmp_path / "partial_old"
    f_new = tmp_path / "full_new"
    p_old.mkdir()
    f_new.mkdir()
    (p_old / "messages.html").write_text(
        _html_page(
            "History Chat",
            "".join(
                _html_message(
                    i, f"15 January 2025, 09:{i - 50:02d}:00", f"Msg {i}", sender_name="Alice"
                )
                for i in range(50, 56)
            ),
        ),
        encoding="utf-8",
    )
    (f_new / "messages.html").write_text(
        _html_page(
            "History Chat",
            "".join(
                _html_message(
                    i, f"01 January 2025, 09:{i:02d}:00", f"Early {i}", sender_name="Bob"
                )
                for i in range(1, 10)
            )
            + "".join(
                _html_message(
                    i,
                    f"15 January 2025, 09:{i - 50:02d}:00",
                    f"Msg {i}" if i != 50 else "Msg 50 edited",
                    sender_name="Deleted Account",
                )
                for i in range(50, 56)
            ),
        ),
        encoding="utf-8",
    )
    res_b = ExportMergeService().merge([ExportInput(f_new), ExportInput(p_old)])
    by_id_b = {m.external_id: m for m in res_b.messages}
    assert [r.text for r in by_id_b["50"].revisions] == ["Msg 50", "Msg 50 edited"]
    assert by_id_b["50"].sender_name == "Alice"
    assert by_id_b["50"].became_deleted_account is True

    # (c) Cross-platform HTML (UTC+3 local placeholder) + newer JSON (UTC+0, higher max_id)!
    html_tz = tmp_path / "html_utc3"
    html_tz.mkdir()
    (html_tz / "messages.html").write_text(
        _html_page(
            "TZ Chat",
            "".join(
                _html_message(
                    i, f"01 January 2025, 12:0{i}:00", f"Turn {i}", sender_name="Анна", author_id=1
                )
                for i in range(1, 6)
            ),
        ),
        encoding="utf-8",
    )
    json_tz = _write_json_export(
        tmp_path / "json_utc0.json",
        [
            *[
                {
                    "id": i,
                    "type": "message",
                    "date": f"2025-01-01T09:0{i}:00+00:00",
                    "from": "Анна",
                    "from_id": "user1",
                    "text": f"Turn {i}",
                }
                for i in range(1, 6)
            ],
            {
                "id": 6,
                "type": "message",
                "date": "2025-01-01T10:00:00+00:00",
                "from": "Анна",
                "from_id": "user1",
                "text": "New turn 6",
            },
        ],
        chat_id="tz-chat-json",
        name="TZ Chat",
    )
    res_c = ExportMergeService().merge([ExportInput(json_tz), ExportInput(html_tz)])
    by_id_c = {m.external_id: m for m in res_c.messages}
    assert by_id_c["6"].merge_status == "added_in_newer"
    assert res_c.manifest.counts["recovered_deleted"] == 0


def test_merge_rejects_default_html_empty_media_and_service_message_overlaps(
    tmp_path: Path,
) -> None:
    # (a) Empty-text media-only overlap on default <title>Exported Data</title>
    m1, m2 = tmp_path / "media_cook", tmp_path / "media_ops"
    m1.mkdir()
    m2.mkdir()
    (m1 / "messages.html").write_text(
        _html_page(
            "Exported Data",
            _html_message(
                1,
                "01 January 2025, 09:00:00",
                "",
                sender_name="Chef",
                author_id=111,
                media_title="cake.jpg",
                media_href="photos/cake.jpg",
            ),
        ),
        encoding="utf-8",
    )
    (m2 / "messages.html").write_text(
        _html_page(
            "Exported Data",
            _html_message(
                1,
                "01 January 2025, 17:23:00",
                "",
                sender_name="CTO",
                author_id=999,
                media_title="incident.png",
                media_href="photos/incident.png",
            ),
        ),
        encoding="utf-8",
    )
    with pytest.raises(ExportMergeCompatibilityError):
        ExportMergeService().merge([ExportInput(m1), ExportInput(m2)])

    # (b) Same-day service-message overlap on default <title>Exported Data</title>
    s1, s2 = tmp_path / "svc_cook", tmp_path / "svc_ops"
    s1.mkdir()
    s2.mkdir()
    (s1 / "messages.html").write_text(
        _html_page(
            "Exported Data",
            "<div class='message service' id='message-1'>"
            "<div class='body details'>01 January 2025</div></div>"
            "<div class='message service' id='message1'>"
            "<div class='body details'>Chef created group Cooking Club</div></div>",
        ),
        encoding="utf-8",
    )
    (s2 / "messages.html").write_text(
        _html_page(
            "Exported Data",
            "<div class='message service' id='message-1'>"
            "<div class='body details'>01 January 2025</div></div>"
            "<div class='message service' id='message1'>"
            "<div class='body details'>CTO created group Prod Ops</div></div>",
        ),
        encoding="utf-8",
    )
    with pytest.raises(ExportMergeCompatibilityError):
        ExportMergeService().merge([ExportInput(s1), ExportInput(s2)])


def test_merged_telegram_html_works_with_observation_profiles_and_opportunity_sets(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROMETHEUS_OBJECT_STORE", str(tmp_path / "obs_obj"))
    from prometheus_observatory.config import get_settings

    get_settings.cache_clear()
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    client = TestClient(app)

    corpus = Corpus(name="Merged HTML Obs", language="ru")
    db_session.add(corpus)
    db_session.commit()
    store = ContentAddressedStore(tmp_path / "obs_obj")

    d1, d2 = tmp_path / "obs_h1", tmp_path / "obs_h2"
    d1.mkdir()
    d2.mkdir()
    (d1 / "messages.html").write_text(
        _html_page(
            "Obs Chat",
            _html_message(1, "01 January 2025, 09:00:00", "Первая", sender_name="А", author_id=1)
            + _html_message(
                2, "01 January 2025, 09:05:00", "Удалена", sender_name="Б", author_id=2
            ),
        ),
        encoding="utf-8",
    )
    (d2 / "messages.html").write_text(
        _html_page(
            "Obs Chat",
            _html_message(
                1, "01 January 2025, 09:00:00", "Первая правка", sender_name="А", author_id=1
            )
            + _html_message(
                3,
                "01 January 2025, 09:10:00",
                "Ответ на 2",
                sender_name="А",
                author_id=1,
                reply_to=2,
            ),
        ),
        encoding="utf-8",
    )
    merged = ImportService(db_session).import_merged_exports(
        corpus, [ExportInput(d1), ExportInput(d2)], store=store
    )
    prof = client.post(
        f"/api/corpora/{corpus.id}/observation-profiles",
        json={"snapshot_id": merged.snapshot_id},
    )
    assert prof.status_code == 201, prof.text
    opp = client.post(
        f"/api/corpora/{corpus.id}/opportunity-sets",
        json={"snapshot_id": merged.snapshot_id},
    )
    assert opp.status_code == 201, opp.text


def test_http_merge_returns_422_and_redacts_paths_on_malformed_shapes_and_xz(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROMETHEUS_OBJECT_STORE", str(tmp_path / "obj_sec2"))
    from prometheus_observatory.config import get_settings

    get_settings.cache_clear()
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    client = TestClient(app, raise_server_exceptions=False)

    corpus = Corpus(name="HTTP Shape Validation", language="ru")
    db_session.add(corpus)
    db_session.commit()
    _, exp2 = _sample_pair(tmp_path)

    bad_payloads = [
        ("bad_int_msg.json", b'{"id":"c1","messages":[123]}', "auto"),
        (
            "bad_date_int.json",
            b'{"id":"c1","messages":[{"id":1,"date":12345,"text":"hi"}]}',
            "auto",
        ),
        (
            "bad_unix_list.json",
            b'{"id":"c1","messages":[{"id":1,"date":null,"date_unixtime":[],"text":"hi"}]}',
            "auto",
        ),
        (
            "bad_text_list.json",
            b'{"id":"c1","messages":[{"id":1,"date":"2025-01-01T09:00:00Z","text":[123]}]}',
            "auto",
        ),
        ("empty_msgs.json", b'{"id":"c1","messages":[]}', "auto"),
        ("unknown.txt", b"hello", "auto"),
    ]
    for fname, raw_bytes, plat in bad_payloads:
        resp = client.post(
            f"/api/corpora/{corpus.id}/imports/merge?platform={plat}",
            files=[
                ("files", (fname, raw_bytes, "application/octet-stream")),
                ("files", ("e2.json", exp2.read_bytes(), "application/json")),
            ],
        )
        assert resp.status_code == 422, f"{fname} returned {resp.status_code}: {resp.text}"
        detail = str(resp.json().get("detail", ""))
        assert "/tmp" not in detail and "/var/folders" not in detail

    # Tar containing 0-byte messages.html -> 422 (not 500)!
    empty_html_tar = io.BytesIO()
    with tarfile.open(fileobj=empty_html_tar, mode="w") as tf:
        info = tarfile.TarInfo(name="messages.html")
        info.size = 0
        tf.addfile(info, io.BytesIO(b""))
    resp_empty_html = client.post(
        f"/api/corpora/{corpus.id}/imports/merge?platform=telegram_html",
        files=[
            ("files", ("empty.tar", empty_html_tar.getvalue(), "application/x-tar")),
            ("files", ("empty2.tar", empty_html_tar.getvalue(), "application/x-tar")),
        ],
    )
    assert resp_empty_html.status_code == 422

    # Corrupted .tar.xz -> 422 (not 500)!
    import lzma

    corrupt_xz = lzma.compress(b"x" * 1024)[:20] + b"\xff\xffcorrupt"
    resp_xz = client.post(
        f"/api/corpora/{corpus.id}/imports/merge?platform=telegram_html",
        files=[
            ("files", ("bad.tar.xz", corrupt_xz, "application/x-xz")),
            ("files", ("bad2.tar.xz", corrupt_xz, "application/x-xz")),
        ],
    )
    assert resp_xz.status_code == 422


def test_merge_sender_reconciliation_retains_same_id_joined_rename_and_blocks_cross_sender(
    tmp_path: Path,
) -> None:
    # (a) Same sender_external_id (user101) renamed to "Анна Новая" on a joined=True message!
    r1, r2 = tmp_path / "ren1", tmp_path / "ren2"
    r1.mkdir()
    r2.mkdir()
    (r1 / "messages.html").write_text(
        _html_page(
            "Rename Joined",
            _html_message(1, "01 January 2025, 09:00:00", "M1", sender_name="Анна", author_id=101)
            + _html_message(
                2, "01 January 2025, 09:01:00", "M2", sender_name="Анна", author_id=101
            ),
        ),
        encoding="utf-8",
    )
    (r2 / "messages.html").write_text(
        _html_page(
            "Rename Joined",
            _html_message(
                1, "01 January 2025, 09:00:00", "M1", sender_name="Анна Новая", author_id=101
            )
            + _html_message(2, "01 January 2025, 09:01:00", "M2", joined=True)
            + _html_message(
                3, "02 January 2025, 09:00:00", "M3", sender_name="Анна Новая", author_id=101
            ),
        ),
        encoding="utf-8",
    )
    res_ren = ExportMergeService().merge([ExportInput(r1), ExportInput(r2)])
    by_id_ren = {m.external_id: m for m in res_ren.messages}
    assert by_id_ren["2"].sender_external_id == "user101"
    assert by_id_ren["2"].sender_name == "Анна Новая"
    assert by_id_ren["2"].sender_renamed is True

    # (b) Explicit unresolved "Ольга" (None) vs joined=True "Иван" (user10) must NOT mix ID & name!
    c1, c2 = tmp_path / "conf1", tmp_path / "conf2"
    c1.mkdir()
    c2.mkdir()
    (c1 / "messages.html").write_text(
        _html_page(
            "Unresolved Joined Conflict",
            _html_message(1, "01 January 2025, 09:00:00", "M1", sender_name="Иван", author_id=10)
            + _html_message(2, "01 January 2025, 09:01:00", "M2", sender_name="Ольга"),
        ),
        encoding="utf-8",
    )
    (c2 / "messages.html").write_text(
        _html_page(
            "Unresolved Joined Conflict",
            _html_message(1, "01 January 2025, 09:00:00", "M1", sender_name="Иван", author_id=10)
            + _html_message(2, "01 January 2025, 09:01:00", "M2", joined=True)
            + _html_message(3, "02 January 2025, 09:00:00", "M3", sender_name="Иван", author_id=10),
        ),
        encoding="utf-8",
    )
    res_conf = ExportMergeService().merge([ExportInput(c1), ExportInput(c2)])
    by_id_conf = {m.external_id: m for m in res_conf.messages}
    assert by_id_conf["2"].sender_name == "Ольга"
    assert by_id_conf["2"].sender_external_id is None
    assert by_id_conf["2"].identity_conflict is True


def test_subset_merge_reimport_does_not_regress_revisions_and_interrupt_after_fires_below_batch(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Subset & Interrupt", language="ru")
    db_session.add(corpus)
    db_session.commit()
    store = ContentAddressedStore(tmp_path / "obj_sub")

    e1 = _write_json_export(
        tmp_path / "s1.json",
        [{"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": "A"}],
    )
    e2 = _write_json_export(
        tmp_path / "s2.json",
        [
            {"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": "B"},
            {"id": 2, "type": "message", "date": "2025-01-02T09:00:00+00:00", "text": "M2"},
        ],
    )
    e3 = _write_json_export(
        tmp_path / "s3.json",
        [
            {"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": "A"},
            {"id": 2, "type": "message", "date": "2025-01-02T09:00:00+00:00", "text": "M2"},
            {"id": 3, "type": "message", "date": "2025-01-03T09:00:00+00:00", "text": "M3"},
        ],
    )
    svc = ImportService(db_session)
    # Ingest full [e1, e2, e3] -> ['A', 'B', 'A'], then re-ingest older subset [e1, e2]!
    svc.import_merged_exports(
        corpus, [ExportInput(e1), ExportInput(e2), ExportInput(e3)], store=store
    )
    svc.import_merged_exports(corpus, [ExportInput(e1), ExportInput(e2)], store=store)
    msg1 = db_session.scalar(select(Message).where(Message.external_id == "1"))
    assert msg1 is not None
    revs1 = [
        r.text
        for r in db_session.scalars(
            select(MessageRevision)
            .where(MessageRevision.message_id == msg1.id)
            .order_by(MessageRevision.revision_number.asc())
        )
    ]
    assert revs1 == ["A", "B", "A"]

    # interrupt_after=1 MUST fire even with default import_batch_size (500)!
    c2 = Corpus(name="Default Batch Interrupt", language="ru")
    db_session.add(c2)
    db_session.commit()
    with pytest.raises(ImportInterrupted) as exc_info:
        svc.import_merged_exports(
            c2, [ExportInput(e1), ExportInput(e2), ExportInput(e3)], store=store, interrupt_after=1
        )
    resumed = svc.resume_import(exc_info.value.run_id)
    assert resumed.imported_messages == 3


def test_mixed_json_edited_and_newer_html_orders_chronologically_and_reuses_conversation(
    db_session: Session, tmp_path: Path
) -> None:
    # Finding 1 & Finding 4: Older JSON (IDs 1..2 with edited_at) + newer HTML (IDs 1..5).
    j_old = _write_json_export(
        tmp_path / "mix_old.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "edited": "2025-01-01T09:02:30+00:00",
                "from": "Анна",
                "from_id": "user1",
                "text": "Первая правка",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2025-01-01T09:01:00+00:00",
                "from": "Борис",
                "from_id": "user2",
                "text": "Второе сообщение",
            },
        ],
        chat_id="mix-chat-1",
        name="Mixed Chat",
    )
    h_new = tmp_path / "mix_new_html"
    h_new.mkdir()
    (h_new / "messages.html").write_text(
        _html_page(
            "Mixed Chat",
            _html_message(
                1, "01 January 2025, 09:00:00", "Первая правка", sender_name="Анна", author_id=1
            )
            + _html_message(
                2, "01 January 2025, 09:01:00", "Второе сообщение", sender_name="Борис", author_id=2
            )
            + _html_message(
                3, "01 January 2025, 09:05:00", "Третье", sender_name="Анна", author_id=1
            )
            + _html_message(
                4, "01 January 2025, 09:06:00", "Четвёртое", sender_name="Борис", author_id=2
            )
            + _html_message(
                5, "01 January 2025, 09:07:00", "Пятое", sender_name="Анна", author_id=1
            ),
        ),
        encoding="utf-8",
    )
    for pair in ([j_old, h_new], [h_new, j_old]):
        res = ExportMergeService().merge([ExportInput(p) for p in pair])
        assert res.manifest.counts["recovered_deleted"] == 0
        assert [e.platform for e in res.manifest.exports] == ["telegram", "telegram_html"]
        by_id = {m.external_id: m for m in res.messages}
        assert by_id["3"].merge_status == "added_in_newer"
        assert by_id["5"].merge_status == "added_in_newer"

    # Incremental JSON import followed by mixed JSON+HTML merge must stay ONE 5-message chat!
    corpus = Corpus(name="Mixed Incremental", language="ru")
    db_session.add(corpus)
    db_session.commit()
    store = ContentAddressedStore(tmp_path / "obj_mix")
    svc = ImportService(db_session)
    with j_old.open("rb") as fh:
        svc.import_object(
            corpus, store.put_stream(fh), "mix_old.json", "application/json", "telegram"
        )
    svc.import_merged_exports(corpus, [ExportInput(j_old), ExportInput(h_new)], store=store)
    convs = list(
        db_session.scalars(select(Conversation).where(Conversation.corpus_id == corpus.id))
    )
    msgs = list(
        db_session.scalars(
            select(Message)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.corpus_id == corpus.id)
        )
    )
    assert len(convs) == 1
    assert len(msgs) == 5


def test_incremental_repeated_edit_timestamps_and_recovered_reply_and_attachment(
    db_session: Session, tmp_path: Path
) -> None:
    # Finding 2 ([A1, B2, A3] -> [A3, B4]) & Finding 6 (reused message gains reply + attachment).
    corpus = Corpus(name="Repeated Edits & Backfill", language="ru")
    db_session.add(corpus)
    db_session.commit()
    store = ContentAddressedStore(tmp_path / "obj_rep")
    svc = ImportService(db_session)

    a1 = _write_json_export(
        tmp_path / "r1.json",
        [
            {"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": "A"},
            {"id": 2, "type": "message", "date": "2025-01-01T09:01:00+00:00", "text": "M2"},
        ],
    )
    b2 = _write_json_export(
        tmp_path / "r2.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "edited": "2025-01-01T10:00:00+00:00",
                "text": "B",
            },
            {"id": 2, "type": "message", "date": "2025-01-01T09:01:00+00:00", "text": "M2"},
            {"id": 3, "type": "message", "date": "2025-01-02T09:00:00+00:00", "text": "M3"},
        ],
    )
    a3 = _write_json_export(
        tmp_path / "r3.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "edited": "2025-01-01T11:00:00+00:00",
                "text": "A",
            },
            {"id": 2, "type": "message", "date": "2025-01-01T09:01:00+00:00", "text": "M2"},
            {"id": 3, "type": "message", "date": "2025-01-02T09:00:00+00:00", "text": "M3"},
            {"id": 4, "type": "message", "date": "2025-01-03T09:00:00+00:00", "text": "M4"},
        ],
    )
    b4 = _write_json_export(
        tmp_path / "r4.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "edited": "2025-01-01T12:00:00+00:00",
                "text": "B",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2025-01-01T09:01:00+00:00",
                "reply_to_message_id": 1,
                "photo": "photos/2.jpg",
                "text": "M2",
            },
            {"id": 3, "type": "message", "date": "2025-01-02T09:00:00+00:00", "text": "M3"},
            {"id": 4, "type": "message", "date": "2025-01-03T09:00:00+00:00", "text": "M4"},
            {"id": 5, "type": "message", "date": "2025-01-04T09:00:00+00:00", "text": "M5"},
        ],
    )
    svc.import_merged_exports(
        corpus, [ExportInput(a1), ExportInput(b2), ExportInput(a3)], store=store
    )
    res2 = svc.import_merged_exports(corpus, [ExportInput(a3), ExportInput(b4)], store=store)

    msg1 = db_session.scalar(select(Message).where(Message.external_id == "1"))
    msg2 = db_session.scalar(select(Message).where(Message.external_id == "2"))
    assert msg1 is not None and msg2 is not None
    revs1 = [
        r.text
        for r in db_session.scalars(
            select(MessageRevision)
            .where(MessageRevision.message_id == msg1.id)
            .order_by(MessageRevision.revision_number.asc())
        )
    ]
    assert revs1 == ["A", "B", "A", "B"]

    obs1 = db_session.scalar(
        select(SnapshotMessageObservation).where(
            SnapshotMessageObservation.snapshot_id == res2.snapshot_id,
            SnapshotMessageObservation.message_id == msg1.id,
        )
    )
    assert obs1 is not None
    obs1_rev = db_session.get(MessageRevision, obs1.revision_id)
    assert obs1_rev is not None and obs1_rev.text == "B"

    # Reused message 2 now has materialized ResponseRelation, AttachmentRef, and observation meta
    # (without mutating immutable Message rows)!
    obs2 = db_session.scalar(
        select(SnapshotMessageObservation).where(
            SnapshotMessageObservation.snapshot_id == res2.snapshot_id,
            SnapshotMessageObservation.message_id == msg2.id,
        )
    )
    assert obs2 is not None and obs2.merge_provenance.get("reply_to_external_id") == "1"
    rel = db_session.scalar(
        select(ResponseRelation).where(
            ResponseRelation.source_message_id == msg2.id,
            ResponseRelation.target_message_id == msg1.id,
            ResponseRelation.explicit.is_(True),
        )
    )
    assert rel is not None
    atts = list(
        db_session.scalars(select(AttachmentRef).where(AttachmentRef.message_id == msg2.id))
    )
    assert [a.path for a in atts] == ["photos/2.jpg"]


def test_interrupted_import_does_not_contaminate_subsequent_snapshot(
    db_session: Session, tmp_path: Path
) -> None:
    # Finding 3: Interrupt first merge after ID 1, then complete another merge with ONLY IDs 2..3!
    corpus = Corpus(name="Interrupted Isolation", language="ru")
    db_session.add(corpus)
    db_session.commit()
    store = ContentAddressedStore(tmp_path / "obj_iso")
    svc = ImportService(db_session)

    m1a = _write_json_export(
        tmp_path / "i1a.json",
        [
            {"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": "Orphan 1"},
            {"id": 2, "type": "message", "date": "2025-01-01T09:01:00+00:00", "text": "Msg 2"},
        ],
    )
    m1b = _write_json_export(
        tmp_path / "i1b.json",
        [
            {"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": "Orphan 1"},
            {"id": 2, "type": "message", "date": "2025-01-01T09:01:00+00:00", "text": "Msg 2"},
            {"id": 3, "type": "message", "date": "2025-01-02T09:00:00+00:00", "text": "Msg 3"},
        ],
    )
    with pytest.raises(ImportInterrupted):
        svc.import_merged_exports(
            corpus, [ExportInput(m1a), ExportInput(m1b)], store=store, interrupt_after=1
        )

    m2a = _write_json_export(
        tmp_path / "i2a.json",
        [{"id": 2, "type": "message", "date": "2025-01-01T09:01:00+00:00", "text": "Msg 2"}],
    )
    m2b = _write_json_export(
        tmp_path / "i2b.json",
        [
            {"id": 2, "type": "message", "date": "2025-01-01T09:01:00+00:00", "text": "Msg 2"},
            {"id": 3, "type": "message", "date": "2025-01-02T09:00:00+00:00", "text": "Msg 3"},
        ],
    )
    res2 = svc.import_merged_exports(corpus, [ExportInput(m2a), ExportInput(m2b)], store=store)
    snap_ext_ids = sorted(
        db_session.get(Message, row.message_id).external_id  # type: ignore[union-attr]
        for row in db_session.scalars(
            select(SnapshotMessageRevision).where(
                SnapshotMessageRevision.snapshot_id == res2.snapshot_id
            )
        )
    )
    assert snap_ext_ids == ["2", "3"]
    assert res2.merge_manifest["counts"]["total_merged_messages"] == 2


def test_rejects_short_commonplace_cross_id_overlap_and_marks_partial_coverage_honestly(
    tmp_path: Path,
) -> None:
    # Finding 5: Two unrelated 2-msg JSON chats sharing only id=1 "ok", conflicting IDs, ~11h apart
    c1 = _write_json_export(
        tmp_path / "ok1.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T08:00:00+00:00",
                "from": "Alice",
                "from_id": "u_a",
                "text": "ok",
            },
            {
                "id": 2,
                "type": "message",
                "date": "2025-01-01T08:05:00+00:00",
                "from": "Alice",
                "from_id": "u_a",
                "text": "Topic A",
            },
        ],
        chat_id="unrelated-a",
        name="Chat A",
    )
    c2 = _write_json_export(
        tmp_path / "ok2.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T18:47:00+00:00",
                "from": "Bob",
                "from_id": "u_b",
                "text": "ok",
            },
            {
                "id": 3,
                "type": "message",
                "date": "2025-01-01T18:55:00+00:00",
                "from": "Bob",
                "from_id": "u_b",
                "text": "Topic B",
            },
        ],
        chat_id="unrelated-b",
        name="Chat B",
    )
    with pytest.raises(ExportMergeCompatibilityError):
        ExportMergeService().merge([ExportInput(c1), ExportInput(c2)])

    # Finding 7: Partial newer export [3, 4] merged with [1, 2, 3] must NOT mark 1..2 deleted!
    p1 = _write_json_export(
        tmp_path / "cov1.json",
        [
            {"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": "M1"},
            {"id": 2, "type": "message", "date": "2025-01-01T09:05:00+00:00", "text": "M2"},
            {"id": 3, "type": "message", "date": "2025-01-01T09:10:00+00:00", "text": "M3"},
        ],
    )
    p2 = _write_json_export(
        tmp_path / "cov2.json",
        [
            {"id": 3, "type": "message", "date": "2025-01-01T09:10:00+00:00", "text": "M3"},
            {"id": 4, "type": "message", "date": "2025-01-02T09:10:00+00:00", "text": "M4"},
        ],
    )
    res_cov = ExportMergeService().merge([ExportInput(p1), ExportInput(p2)])
    by_id = {m.external_id: m for m in res_cov.messages}
    assert res_cov.manifest.counts["recovered_deleted"] == 0
    assert res_cov.manifest.counts["outside_later_coverage"] == 2
    assert by_id["1"].merge_status == "outside_later_coverage"
    assert by_id["2"].presence_status == "outside_later_coverage"


def test_merge_artifact_sha256_is_hashseed_invariant_and_http_rejects_overflow_and_decimal(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Finding 8: PYTHONHASHSEED=1 vs 2 with 6 sender conflicts must yield identical SHA-256!
    e1 = _write_json_export(
        tmp_path / "hs1.json",
        [
            {
                "id": i,
                "type": "message",
                "date": f"2025-01-01T09:{i:02d}:00+00:00",
                "from": "A",
                "from_id": f"ua_{i}",
                "text": f"Shared text {i}",
            }
            for i in range(1, 7)
        ],
    )
    e2 = _write_json_export(
        tmp_path / "hs2.json",
        [
            *[
                {
                    "id": i,
                    "type": "message",
                    "date": f"2025-01-01T09:{i:02d}:00+00:00",
                    "from": "B",
                    "from_id": f"ub_{i}",
                    "text": f"Shared text {i}",
                }
                for i in range(1, 7)
            ],
            {"id": 7, "type": "message", "date": "2025-01-02T09:00:00+00:00", "text": "Tail"},
        ],
    )
    probe = (
        "import hashlib, pathlib, sys; "
        "from prometheus_observatory.importers import ("
        "ExportInput, ExportMergeService, write_merged_telegram_json); "
        "res = ExportMergeService().merge("
        "[ExportInput(pathlib.Path(sys.argv[1]), label='e1.json'), "
        "ExportInput(pathlib.Path(sys.argv[2]), label='e2.json')], "
        "include_filesystem_paths=False); "
        "out = pathlib.Path(sys.argv[3]); "
        "write_merged_telegram_json(res, out); "
        "print(hashlib.sha256(out.read_bytes()).hexdigest())"
    )
    hashes: list[str] = []
    for seed in ("1", "2"):
        out_path = tmp_path / f"seed_{seed}.json"
        proc = subprocess.run(
            [sys.executable, "-c", probe, str(e1), str(e2), str(out_path)],
            cwd=ROOT,
            env={**os.environ, "PYTHONHASHSEED": seed},
            capture_output=True,
            text=True,
            check=True,
        )
        hashes.append(proc.stdout.strip())
    assert hashes[0] == hashes[1]

    # Finding 9: OverflowError date_unixtime and Decimal attachment width: 4.5 return HTTP 422!
    monkeypatch.setenv("PROMETHEUS_OBJECT_STORE", str(tmp_path / "obj_ovf"))
    from prometheus_observatory.config import get_settings

    get_settings.cache_clear()
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    client = TestClient(app, raise_server_exceptions=False)
    corpus = Corpus(name="HTTP Overflow & Decimal", language="ru")
    db_session.add(corpus)
    db_session.commit()
    _, exp2 = _sample_pair(tmp_path)

    overflow_payload = json.dumps(
        {
            "id": "chat-merge-1",
            "messages": [{"id": 1, "type": "message", "date_unixtime": "99999999999999999999"}],
        }
    ).encode("utf-8")
    r_ovf = client.post(
        f"/api/corpora/{corpus.id}/imports/merge",
        files=[
            ("files", ("ovf.json", overflow_payload, "application/json")),
            ("files", ("e2.json", exp2.read_bytes(), "application/json")),
        ],
    )
    assert r_ovf.status_code == 422

    decimal_payload = json.dumps(
        {
            "id": "chat-merge-1",
            "messages": [
                {
                    "id": 1,
                    "type": "message",
                    "date": "2025-01-01T09:00:00+00:00",
                    "photo": "photos/1.jpg",
                    "width": 4.5,
                    "text": "Photo",
                }
            ],
        }
    ).encode("utf-8")
    r_dec = client.post(
        f"/api/corpora/{corpus.id}/imports/merge",
        files=[
            ("files", ("dec.json", decimal_payload, "application/json")),
            ("files", ("e2.json", exp2.read_bytes(), "application/json")),
        ],
    )
    assert r_dec.status_code == 422


def test_interrupted_revisions_noncontiguous_subsets_and_incremental_partial_coverage(
    db_session: Session, tmp_path: Path
) -> None:
    # 1. Interrupted merge writing [A, B] must NOT contaminate a later completed merge with only A!
    c1 = Corpus(name="Interrupted Rev Isolation", language="ru")
    db_session.add(c1)
    db_session.commit()
    store = ContentAddressedStore(tmp_path / "obj_r4")
    svc = ImportService(db_session)

    a_only = _write_json_export(
        tmp_path / "ir_a.json",
        [
            {"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": "A"},
            {"id": 2, "type": "message", "date": "2025-01-01T09:01:00+00:00", "text": "M2"},
        ],
    )
    b_edit = _write_json_export(
        tmp_path / "ir_b.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "edited": "2025-01-01T10:00:00+00:00",
                "text": "B",
            },
            {"id": 2, "type": "message", "date": "2025-01-01T09:01:00+00:00", "text": "M2"},
            {"id": 3, "type": "message", "date": "2025-01-02T09:00:00+00:00", "text": "M3"},
        ],
    )
    a_later = _write_json_export(
        tmp_path / "ir_a2.json",
        [
            {"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": "A"},
            {"id": 2, "type": "message", "date": "2025-01-01T09:01:00+00:00", "text": "M2"},
            {"id": 4, "type": "message", "date": "2025-01-03T09:00:00+00:00", "text": "M4"},
        ],
    )
    with pytest.raises(ImportInterrupted):
        svc.import_merged_exports(
            c1, [ExportInput(a_only), ExportInput(b_edit)], store=store, interrupt_after=1
        )
    res_clean = svc.import_merged_exports(
        c1, [ExportInput(a_only), ExportInput(a_later)], store=store
    )
    msg1 = db_session.scalar(
        select(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.corpus_id == c1.id, Message.external_id == "1")
    )
    assert msg1 is not None
    snap_rev1 = db_session.scalar(
        select(SnapshotMessageRevision).where(
            SnapshotMessageRevision.snapshot_id == res_clean.snapshot_id,
            SnapshotMessageRevision.message_id == msg1.id,
        )
    )
    assert snap_rev1 is not None
    chosen_rev = db_session.get(MessageRevision, snap_rev1.revision_id)
    assert chosen_rev is not None and chosen_rev.text == "A"

    # 2. Noncontiguous subset reimport [A1, B2, C3, D4] -> [A1, C3] preserves [A,B,C,D] & head D!
    c2 = Corpus(name="Noncontiguous Subset", language="ru")
    db_session.add(c2)
    db_session.commit()
    files_abcd = []
    for idx, (txt, ed) in enumerate(
        [
            ("A", None),
            ("B", "2025-01-01T10:00:00+00:00"),
            ("C", "2025-01-01T11:00:00+00:00"),
            ("D", "2025-01-01T12:00:00+00:00"),
        ],
        start=1,
    ):
        msg_row: dict = {
            "id": 1,
            "type": "message",
            "date": "2025-01-01T09:00:00+00:00",
            "text": txt,
        }
        if ed:
            msg_row["edited"] = ed
        files_abcd.append(
            _write_json_export(
                tmp_path / f"sub_{idx}.json",
                [
                    msg_row,
                    {
                        "id": idx + 1,
                        "type": "message",
                        "date": f"2025-01-0{idx}T09:05:00+00:00",
                        "text": f"T{idx}",
                    },
                ],
            )
        )
    svc.import_merged_exports(c2, [ExportInput(p) for p in files_abcd], store=store)
    res_sub = svc.import_merged_exports(
        c2, [ExportInput(files_abcd[0]), ExportInput(files_abcd[2])], store=store
    )
    msg1_c2 = db_session.scalar(
        select(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.corpus_id == c2.id, Message.external_id == "1")
    )
    assert msg1_c2 is not None
    revs_c2 = [
        r.text
        for r in db_session.scalars(
            select(MessageRevision)
            .where(MessageRevision.message_id == msg1_c2.id)
            .order_by(MessageRevision.revision_number.asc())
        )
    ]
    assert revs_c2 == ["A", "B", "C", "D"]
    snap_sub = db_session.scalar(
        select(SnapshotMessageRevision).where(
            SnapshotMessageRevision.snapshot_id == res_sub.snapshot_id,
            SnapshotMessageRevision.message_id == msg1_c2.id,
        )
    )
    assert snap_sub is not None
    sub_rev = db_session.get(MessageRevision, snap_sub.revision_id)
    assert sub_rev is not None and sub_rev.text == "D"

    # 3. Incremental partial merge: initial [1, 2, 3], then merge [3, 4] + [4, 5] -> 1, 2 are
    #    outside_later_coverage (NOT recovered_deleted)!
    c3 = Corpus(name="Incremental Partial Coverage", language="ru")
    db_session.add(c3)
    db_session.commit()
    init_123 = _write_json_export(
        tmp_path / "inc_123.json",
        [
            {"id": i, "type": "message", "date": f"2025-01-01T09:0{i}:00+00:00", "text": f"M{i}"}
            for i in (1, 2, 3)
        ],
    )
    part_34 = _write_json_export(
        tmp_path / "inc_34.json",
        [
            {"id": 3, "type": "message", "date": "2025-01-01T09:03:00+00:00", "text": "M3"},
            {"id": 4, "type": "message", "date": "2025-01-02T09:00:00+00:00", "text": "M4"},
        ],
    )
    part_45 = _write_json_export(
        tmp_path / "inc_45.json",
        [
            {"id": 4, "type": "message", "date": "2025-01-02T09:00:00+00:00", "text": "M4"},
            {"id": 5, "type": "message", "date": "2025-01-03T09:00:00+00:00", "text": "M5"},
        ],
    )
    with init_123.open("rb") as fh:
        svc.import_object(
            c3, store.put_stream(fh), "inc_123.json", "application/json", "telegram"
        )
    res_part = svc.import_merged_exports(
        c3, [ExportInput(part_34), ExportInput(part_45)], store=store
    )
    obs_by_ext = {
        db_session.get(Message, o.message_id).external_id: o.presence_status  # type: ignore[union-attr]
        for o in db_session.scalars(
            select(SnapshotMessageObservation).where(
                SnapshotMessageObservation.snapshot_id == res_part.snapshot_id
            )
        )
    }
    assert obs_by_ext["1"] == "outside_later_coverage"
    assert obs_by_ext["2"] == "outside_later_coverage"
    assert obs_by_ext["3"] == "outside_later_coverage"


def test_default_html_weak_ok_rejected_and_bad_mime_and_null_rev_count_safe(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Default <title>Exported Data</title> HTML chats sharing only "ok", conflicting IDs, 10h
    #    apart MUST be rejected!
    h1, h2 = tmp_path / "ok_h1", tmp_path / "ok_h2"
    h1.mkdir()
    h2.mkdir()
    (h1 / "messages.html").write_text(
        _html_page(
            "Exported Data",
            _html_message(1, "01 January 2025, 08:00:00", "ok", sender_name="А", author_id=1)
            + _html_message(2, "01 January 2025, 08:05:00", "Чат 1", sender_name="А", author_id=1),
        ),
        encoding="utf-8",
    )
    (h2 / "messages.html").write_text(
        _html_page(
            "Exported Data",
            _html_message(1, "01 January 2025, 18:00:00", "ok", sender_name="Б", author_id=2)
            + _html_message(3, "01 January 2025, 18:05:00", "Чат 2", sender_name="Б", author_id=2),
        ),
        encoding="utf-8",
    )
    with pytest.raises(ExportMergeCompatibilityError):
        ExportMergeService().merge([ExportInput(h1), ExportInput(h2)])

    # 2. Malformed attachment mime_type (list / object) returns HTTP 422 (not 500)!
    monkeypatch.setenv("PROMETHEUS_OBJECT_STORE", str(tmp_path / "obj_mime"))
    from prometheus_observatory.config import get_settings

    get_settings.cache_clear()
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_session] = lambda: db_session
    client = TestClient(app, raise_server_exceptions=False)

    corpus = Corpus(name="MIME & Obs Profile Safety", language="ru")
    db_session.add(corpus)
    db_session.commit()
    _, exp2 = _sample_pair(tmp_path)

    for bad_mime in (["image/jpeg"], {"type": "image/jpeg"}):
        payload = json.dumps(
            {
                "id": "chat-merge-1",
                "messages": [
                    {
                        "id": 1,
                        "type": "message",
                        "date": "2025-01-01T09:00:00+00:00",
                        "photo": "photo.jpg",
                        "mime_type": bad_mime,
                        "text": "Photo",
                    }
                ],
            }
        ).encode("utf-8")
        resp = client.post(
            f"/api/corpora/{corpus.id}/imports/merge",
            files=[
                ("files", ("mime.json", payload, "application/json")),
                ("files", ("e2.json", exp2.read_bytes(), "application/json")),
            ],
        )
        assert resp.status_code == 422

    # 3. Ordinary Telegram JSON containing `"hetaira_merge": {"revision_count": null}` MUST NOT
    #    crash POST /observation-profiles!
    ordinary_with_null = json.dumps(
        {
            "id": "ordinary-null-meta",
            "name": "Ordinary",
            "messages": [
                {
                    "id": 1,
                    "type": "message",
                    "date": "2025-01-01T09:00:00+00:00",
                    "from": "Анна",
                    "from_id": "u1",
                    "text": "Привет",
                    "hetaira_merge": {"revision_count": None},
                }
            ],
        }
    ).encode("utf-8")
    store = ContentAddressedStore(tmp_path / "obj_mime")
    imp = ImportService(db_session).import_object(
        corpus,
        store.put_stream(io.BytesIO(ordinary_with_null)),
        "ord.json",
        "application/json",
        "telegram",
    )
    prof = client.post(
        f"/api/corpora/{corpus.id}/observation-profiles",
        json={"snapshot_id": imp.snapshot_id},
    )
    assert prof.status_code == 201, prof.text


def test_successive_unrelated_default_html_merges_stay_isolated_in_same_corpus(
    db_session: Session, tmp_path: Path
) -> None:
    # Finding 1: Two internally compatible pairs of unrelated "Exported Data" HTML chats imported
    # sequentially into the SAME corpus MUST remain two distinct conversations!
    corpus = Corpus(name="Two Default HTML Chats", language="ru")
    db_session.add(corpus)
    db_session.commit()
    store = ContentAddressedStore(tmp_path / "obj_two_html")
    svc = ImportService(db_session)

    cook1, cook2 = tmp_path / "ck1", tmp_path / "ck2"
    ops1, ops2 = tmp_path / "op1", tmp_path / "op2"
    for d in (cook1, cook2, ops1, ops2):
        d.mkdir()
    (cook1 / "messages.html").write_text(
        _html_page(
            "Exported Data",
            _html_message(1, "01 January 2023, 09:00:00", "Flour", sender_name="Chef", author_id=1)
            + _html_message(
                2, "01 January 2023, 09:05:00", "Bake", sender_name="Chef", author_id=1
            ),
        ),
        encoding="utf-8",
    )
    (cook2 / "messages.html").write_text(
        _html_page(
            "Exported Data",
            _html_message(1, "01 January 2023, 09:00:00", "Flour", sender_name="Chef", author_id=1)
            + _html_message(
                2, "01 January 2023, 09:05:00", "Bake", sender_name="Chef", author_id=1
            )
            + _html_message(
                3, "01 January 2023, 09:10:00", "Serve", sender_name="Chef", author_id=1
            ),
        ),
        encoding="utf-8",
    )
    (ops1 / "messages.html").write_text(
        _html_page(
            "Exported Data",
            _html_message(
                1, "01 January 2025, 09:00:00", "Deploy", sender_name="CTO", author_id=99
            )
            + _html_message(
                2, "01 January 2025, 09:05:00", "Monitor", sender_name="CTO", author_id=99
            ),
        ),
        encoding="utf-8",
    )
    (ops2 / "messages.html").write_text(
        _html_page(
            "Exported Data",
            _html_message(
                1, "01 January 2025, 09:00:00", "Deploy", sender_name="CTO", author_id=99
            )
            + _html_message(
                2, "01 January 2025, 09:05:00", "Monitor", sender_name="CTO", author_id=99
            )
            + _html_message(
                3, "01 January 2025, 09:10:00", "Rollback", sender_name="CTO", author_id=99
            ),
        ),
        encoding="utf-8",
    )
    svc.import_merged_exports(corpus, [ExportInput(cook1), ExportInput(cook2)], store=store)
    svc.import_merged_exports(corpus, [ExportInput(ops1), ExportInput(ops2)], store=store)

    convs = list(
        db_session.scalars(select(Conversation).where(Conversation.corpus_id == corpus.id))
    )
    assert len(convs) == 2
    for conv in convs:
        msg1 = db_session.scalar(
            select(Message).where(Message.conversation_id == conv.id, Message.external_id == "1")
        )
        assert msg1 is not None
        revs = list(
            db_session.scalars(select(MessageRevision).where(MessageRevision.message_id == msg1.id))
        )
        assert len(revs) == 1


def test_interrupted_revert_timestamp_lcs_recovery_and_disjoint_coverage_windows(
    db_session: Session, tmp_path: Path
) -> None:
    store = ContentAddressedStore(tmp_path / "obj_r5")
    svc = ImportService(db_session)

    # Finding 2: Interrupt [A1(None), B2(T2), A3(T3)], then complete unedited A1(None)!
    c_ir = Corpus(name="Interrupted Revert TS", language="ru")
    db_session.add(c_ir)
    db_session.commit()
    f_a1 = _write_json_export(
        tmp_path / "ir5_a1.json",
        [{"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": "A"}],
    )
    f_b2 = _write_json_export(
        tmp_path / "ir5_b2.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "edited": "2025-01-01T10:00:00+00:00",
                "text": "B",
            },
            {"id": 2, "type": "message", "date": "2025-01-02T09:00:00+00:00", "text": "M2"},
        ],
    )
    f_a3 = _write_json_export(
        tmp_path / "ir5_a3.json",
        [
            {
                "id": 1,
                "type": "message",
                "date": "2025-01-01T09:00:00+00:00",
                "edited": "2025-01-01T11:00:00+00:00",
                "text": "A",
            },
            {"id": 2, "type": "message", "date": "2025-01-02T09:00:00+00:00", "text": "M2"},
            {"id": 3, "type": "message", "date": "2025-01-03T09:00:00+00:00", "text": "M3"},
        ],
    )
    f_a1_only = _write_json_export(
        tmp_path / "ir5_a1_only.json",
        [
            {"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": "A"},
            {"id": 4, "type": "message", "date": "2025-01-04T09:00:00+00:00", "text": "M4"},
        ],
    )
    with pytest.raises(ImportInterrupted):
        svc.import_merged_exports(
            c_ir,
            [ExportInput(f_a1), ExportInput(f_b2), ExportInput(f_a3)],
            store=store,
            interrupt_after=1,
        )
    res_ir = svc.import_merged_exports(
        c_ir, [ExportInput(f_a1), ExportInput(f_a1_only)], store=store
    )
    msg1_ir = db_session.scalar(
        select(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.corpus_id == c_ir.id, Message.external_id == "1")
    )
    assert msg1_ir is not None
    sr_ir = db_session.scalar(
        select(SnapshotMessageRevision).where(
            SnapshotMessageRevision.snapshot_id == res_ir.snapshot_id,
            SnapshotMessageRevision.message_id == msg1_ir.id,
        )
    )
    assert sr_ir is not None
    rev_ir = db_session.get(MessageRevision, sr_ir.revision_id)
    assert rev_ir is not None and rev_ir.revision_number == 1 and rev_ir.edited_at is None

    # Finding 3 ([A,B,C,D] + [A,C,E] -> [A,B,C,D,E]) & Finding 4 ([A,C] + [A,B,C] preserves B)!
    def _mk_rev_export(name: str, txt: str, ed: str | None, tail_id: int) -> Path:
        m: dict = {"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": txt}
        if ed:
            m["edited"] = ed
        return _write_json_export(
            tmp_path / name,
            [
                m,
                {
                    "id": tail_id,
                    "type": "message",
                    "date": f"2025-01-0{tail_id}T09:00:00+00:00",
                    "text": f"T{tail_id}",
                },
            ],
        )

    fa = _mk_rev_export("lcs_a.json", "A", None, 2)
    fb = _mk_rev_export("lcs_b.json", "B", "2025-01-01T10:00:00+00:00", 3)
    fc = _mk_rev_export("lcs_c.json", "C", "2025-01-01T11:00:00+00:00", 4)
    fd = _mk_rev_export("lcs_d.json", "D", "2025-01-01T12:00:00+00:00", 5)
    fe = _mk_rev_export("lcs_e.json", "E", "2025-01-01T13:00:00+00:00", 6)

    c_f3 = Corpus(name="LCS Subset Plus New", language="ru")
    db_session.add(c_f3)
    db_session.commit()
    svc.import_merged_exports(
        c_f3, [ExportInput(p) for p in (fa, fb, fc, fd)], store=store
    )
    svc.import_merged_exports(c_f3, [ExportInput(p) for p in (fa, fc, fe)], store=store)
    msg1_f3 = db_session.scalar(
        select(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.corpus_id == c_f3.id, Message.external_id == "1")
    )
    assert msg1_f3 is not None
    revs_f3 = [
        r.text
        for r in db_session.scalars(
            select(MessageRevision)
            .where(MessageRevision.message_id == msg1_f3.id)
            .order_by(MessageRevision.revision_number.asc())
        )
    ]
    assert revs_f3 == ["A", "B", "C", "D", "E"]

    c_f4 = Corpus(name="LCS Recovered Middle", language="ru")
    db_session.add(c_f4)
    db_session.commit()
    svc.import_merged_exports(c_f4, [ExportInput(fa), ExportInput(fc)], store=store)
    res_f4 = svc.import_merged_exports(
        c_f4, [ExportInput(fa), ExportInput(fb), ExportInput(fc)], store=store
    )
    msg1_f4 = db_session.scalar(
        select(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.corpus_id == c_f4.id, Message.external_id == "1")
    )
    assert msg1_f4 is not None
    revs_f4 = [
        r.text
        for r in db_session.scalars(
            select(MessageRevision)
            .where(MessageRevision.message_id == msg1_f4.id)
            .order_by(MessageRevision.revision_number.asc())
        )
    ]
    assert set(revs_f4) == {"A", "B", "C"} and len(revs_f4) == 3
    sr_f4 = db_session.scalar(
        select(SnapshotMessageRevision).where(
            SnapshotMessageRevision.snapshot_id == res_f4.snapshot_id,
            SnapshotMessageRevision.message_id == msg1_f4.id,
        )
    )
    assert sr_f4 is not None
    head_f4 = db_session.get(MessageRevision, sr_f4.revision_id)
    assert head_f4 is not None and head_f4.text == "C"

    # Finding 5: [1..6] then disjoint [1,2] + [5,6] -> 3 and 4 MUST be outside_later_coverage!
    c_f5 = Corpus(name="Disjoint Windows", language="ru")
    db_session.add(c_f5)
    db_session.commit()
    full_16 = _write_json_export(
        tmp_path / "dw_16.json",
        [
            {"id": i, "type": "message", "date": f"2025-01-01T09:0{i}:00+00:00", "text": f"M{i}"}
            for i in range(1, 7)
        ],
    )
    win_12 = _write_json_export(
        tmp_path / "dw_12.json",
        [
            {"id": 1, "type": "message", "date": "2025-01-01T09:01:00+00:00", "text": "M1"},
            {"id": 2, "type": "message", "date": "2025-01-01T09:02:00+00:00", "text": "M2"},
        ],
    )
    win_56 = _write_json_export(
        tmp_path / "dw_56.json",
        [
            {"id": 5, "type": "message", "date": "2025-01-01T09:05:00+00:00", "text": "M5"},
            {"id": 6, "type": "message", "date": "2025-01-01T09:06:00+00:00", "text": "M6"},
        ],
    )
    with full_16.open("rb") as fh:
        svc.import_object(
            c_f5, store.put_stream(fh), "dw_16.json", "application/json", "telegram"
        )
    res_dw = svc.import_merged_exports(
        c_f5, [ExportInput(win_12), ExportInput(win_56)], store=store
    )
    obs_dw = {
        db_session.get(Message, o.message_id).external_id: o.presence_status  # type: ignore[union-attr]
        for o in db_session.scalars(
            select(SnapshotMessageObservation).where(
                SnapshotMessageObservation.snapshot_id == res_dw.snapshot_id
            )
        )
    }
    assert obs_dw["3"] == "outside_later_coverage"
    assert obs_dw["4"] == "outside_later_coverage"


def test_same_author_unrelated_default_html_isolated_and_three_stage_recovery_deduped(
    db_session: Session, tmp_path: Path
) -> None:
    store = ContentAddressedStore(tmp_path / "obj_r6")
    svc = ImportService(db_session)

    # Finding 1: Two unrelated default-title HTML pairs with SAME author_id, different names/text,
    # and inconsistent integer-hour offsets MUST stay 2 conversations with 6 single-revision msgs!
    corpus = Corpus(name="Same Author Unrelated Default HTML", language="ru")
    db_session.add(corpus)
    db_session.commit()
    p1a, p1b, p2a, p2b = (
        tmp_path / "sa1a",
        tmp_path / "sa1b",
        tmp_path / "sa2a",
        tmp_path / "sa2b",
    )
    for d in (p1a, p1b, p2a, p2b):
        d.mkdir()
    (p1a / "messages.html").write_text(
        _html_page(
            "Exported Data",
            _html_message(
                1, "01 January 2025, 09:00:00", "Alpha 1", sender_name="Chef", author_id=7
            )
            + _html_message(
                2, "01 January 2025, 10:00:00", "Alpha 2", sender_name="Chef", author_id=7
            ),
        ),
        encoding="utf-8",
    )
    (p1b / "messages.html").write_text(
        _html_page(
            "Exported Data",
            _html_message(
                1, "01 January 2025, 09:00:00", "Alpha 1", sender_name="Chef", author_id=7
            )
            + _html_message(
                2, "01 January 2025, 10:00:00", "Alpha 2", sender_name="Chef", author_id=7
            )
            + _html_message(
                3, "01 January 2025, 11:00:00", "Alpha 3", sender_name="Chef", author_id=7
            ),
        ),
        encoding="utf-8",
    )
    (p2a / "messages.html").write_text(
        _html_page(
            "Exported Data",
            _html_message(1, "01 January 2025, 10:00:00", "Beta 1", sender_name="CTO", author_id=7)
            + _html_message(
                2, "01 January 2025, 13:00:00", "Beta 2", sender_name="CTO", author_id=7
            ),
        ),
        encoding="utf-8",
    )
    (p2b / "messages.html").write_text(
        _html_page(
            "Exported Data",
            _html_message(1, "01 January 2025, 10:00:00", "Beta 1", sender_name="CTO", author_id=7)
            + _html_message(
                2, "01 January 2025, 13:00:00", "Beta 2", sender_name="CTO", author_id=7
            )
            + _html_message(
                3, "01 January 2025, 16:00:00", "Beta 3", sender_name="CTO", author_id=7
            ),
        ),
        encoding="utf-8",
    )
    svc.import_merged_exports(corpus, [ExportInput(p1a), ExportInput(p1b)], store=store)
    svc.import_merged_exports(corpus, [ExportInput(p2a), ExportInput(p2b)], store=store)
    convs = list(
        db_session.scalars(select(Conversation).where(Conversation.corpus_id == corpus.id))
    )
    assert len(convs) == 2
    msgs = list(
        db_session.scalars(
            select(Message)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.corpus_id == corpus.id)
        )
    )
    assert len(msgs) == 6
    for msg in msgs:
        revs = list(
            db_session.scalars(select(MessageRevision).where(MessageRevision.message_id == msg.id))
        )
        assert len(revs) == 1

    # Finding 2: [A,C] -> [A,B,C] -> [A,B,C,D] retains EXACTLY 4 distinct revisions with head D!
    def _mk(name: str, txt: str, ed: str | None, tail_id: int) -> Path:
        m: dict = {"id": 1, "type": "message", "date": "2025-01-01T09:00:00+00:00", "text": txt}
        if ed:
            m["edited"] = ed
        return _write_json_export(
            tmp_path / name,
            [
                m,
                {
                    "id": tail_id,
                    "type": "message",
                    "date": f"2025-01-0{tail_id}T09:00:00+00:00",
                    "text": f"T{tail_id}",
                },
            ],
        )

    c_3st = Corpus(name="Three Stage Recovery", language="ru")
    db_session.add(c_3st)
    db_session.commit()
    fa = _mk("st3_a.json", "A", None, 2)
    fb = _mk("st3_b.json", "B", "2025-01-01T10:00:00+00:00", 3)
    fc = _mk("st3_c.json", "C", "2025-01-01T11:00:00+00:00", 4)
    fd = _mk("st3_d.json", "D", "2025-01-01T12:00:00+00:00", 5)

    svc.import_merged_exports(c_3st, [ExportInput(fa), ExportInput(fc)], store=store)
    svc.import_merged_exports(
        c_3st, [ExportInput(fa), ExportInput(fb), ExportInput(fc)], store=store
    )
    res_d = svc.import_merged_exports(
        c_3st, [ExportInput(fa), ExportInput(fb), ExportInput(fc), ExportInput(fd)], store=store
    )
    msg1 = db_session.scalar(
        select(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.corpus_id == c_3st.id, Message.external_id == "1")
    )
    assert msg1 is not None
    revs = [
        r.text
        for r in db_session.scalars(
            select(MessageRevision)
            .where(MessageRevision.message_id == msg1.id)
            .order_by(MessageRevision.revision_number.asc())
        )
    ]
    assert len(revs) == 4 and set(revs) == {"A", "B", "C", "D"}
    sr_d = db_session.scalar(
        select(SnapshotMessageRevision).where(
            SnapshotMessageRevision.snapshot_id == res_d.snapshot_id,
            SnapshotMessageRevision.message_id == msg1.id,
        )
    )
    assert sr_d is not None
    head_d = db_session.get(MessageRevision, sr_d.revision_id)
    assert head_d is not None and head_d.text == "D"

    # Also verify tied B/C edit timestamps AND only-D timestamped three-stage recovery!
    for label, b_ts, c_ts, d_ts in (
        (
            "tied_bc",
            "2025-01-01T10:00:00+00:00",
            "2025-01-01T10:00:00+00:00",
            "2025-01-01T12:00:00+00:00",
        ),
        ("only_d", None, None, "2025-01-01T12:00:00+00:00"),
    ):
        c_var = Corpus(name=f"Three Stage {label}", language="ru")
        db_session.add(c_var)
        db_session.commit()
        va = _mk(f"{label}_a.json", "A", None, 2)
        vb = _mk(f"{label}_b.json", "B", b_ts, 3)
        vc = _mk(f"{label}_c.json", "C", c_ts, 4)
        vd = _mk(f"{label}_d.json", "D", d_ts, 5)
        svc.import_merged_exports(c_var, [ExportInput(va), ExportInput(vc)], store=store)
        svc.import_merged_exports(
            c_var, [ExportInput(va), ExportInput(vb), ExportInput(vc)], store=store
        )
        res_var = svc.import_merged_exports(
            c_var,
            [ExportInput(va), ExportInput(vb), ExportInput(vc), ExportInput(vd)],
            store=store,
        )
        m_var = db_session.scalar(
            select(Message)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.corpus_id == c_var.id, Message.external_id == "1")
        )
        assert m_var is not None
        revs_var = [
            r.text
            for r in db_session.scalars(
                select(MessageRevision)
                .where(MessageRevision.message_id == m_var.id)
                .order_by(MessageRevision.revision_number.asc())
            )
        ]
        assert len(revs_var) == 4 and set(revs_var) == {"A", "B", "C", "D"}
        sr_var = db_session.scalar(
            select(SnapshotMessageRevision).where(
                SnapshotMessageRevision.snapshot_id == res_var.snapshot_id,
                SnapshotMessageRevision.message_id == m_var.id,
            )
        )
        assert sr_var is not None
        head_var = db_session.get(MessageRevision, sr_var.revision_id)
        assert head_var is not None and head_var.text == "D"

    # Also verify post-recovery revert [A,C] -> [A,B,C] -> [C,A] with identical edit timestamps!
    c_rev = Corpus(name="Post-Recovery Revert", language="ru")
    db_session.add(c_rev)
    db_session.commit()
    same_ts = "2025-01-01T10:00:00+00:00"
    ra = _mk("pr_a1.json", "A", same_ts, 2)
    rb = _mk("pr_b2.json", "B", same_ts, 3)
    rc = _mk("pr_c3.json", "C", same_ts, 4)
    ra_revert = _mk("pr_a4.json", "A", same_ts, 5)
    svc.import_merged_exports(c_rev, [ExportInput(ra), ExportInput(rc)], store=store)
    svc.import_merged_exports(
        c_rev, [ExportInput(ra), ExportInput(rb), ExportInput(rc)], store=store
    )
    res_pr = svc.import_merged_exports(
        c_rev, [ExportInput(rc), ExportInput(ra_revert)], store=store
    )
    m_pr = db_session.scalar(
        select(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.corpus_id == c_rev.id, Message.external_id == "1")
    )
    assert m_pr is not None
    revs_pr = [
        r.text
        for r in db_session.scalars(
            select(MessageRevision)
            .where(MessageRevision.message_id == m_pr.id)
            .order_by(MessageRevision.revision_number.asc())
        )
    ]
    assert revs_pr == ["A", "C", "B", "A"]
    sr_pr = db_session.scalar(
        select(SnapshotMessageRevision).where(
            SnapshotMessageRevision.snapshot_id == res_pr.snapshot_id,
            SnapshotMessageRevision.message_id == m_pr.id,
        )
    )
    assert sr_pr is not None
    head_pr = db_session.get(MessageRevision, sr_pr.revision_id)
    assert head_pr is not None and head_pr.text == "A" and head_pr.revision_number == 4

    # And consecutive post-recovery reverts [A,C] -> [A,B,C] -> [C,A,B] with identical timestamps!
    c_cr = Corpus(name="Consecutive Post-Recovery Reverts", language="ru")
    db_session.add(c_cr)
    db_session.commit()
    rb_revert = _mk("pr_b5.json", "B", same_ts, 6)
    svc.import_merged_exports(c_cr, [ExportInput(ra), ExportInput(rc)], store=store)
    svc.import_merged_exports(
        c_cr, [ExportInput(ra), ExportInput(rb), ExportInput(rc)], store=store
    )
    res_cr = svc.import_merged_exports(
        c_cr, [ExportInput(rc), ExportInput(ra_revert), ExportInput(rb_revert)], store=store
    )
    m_cr = db_session.scalar(
        select(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.corpus_id == c_cr.id, Message.external_id == "1")
    )
    assert m_cr is not None
    revs_cr = [
        r.text
        for r in db_session.scalars(
            select(MessageRevision)
            .where(MessageRevision.message_id == m_cr.id)
            .order_by(MessageRevision.revision_number.asc())
        )
    ]
    assert revs_cr == ["A", "C", "B", "A", "B"]
    sr_cr = db_session.scalar(
        select(SnapshotMessageRevision).where(
            SnapshotMessageRevision.snapshot_id == res_cr.snapshot_id,
            SnapshotMessageRevision.message_id == m_cr.id,
        )
    )
    assert sr_cr is not None
    head_cr = db_session.get(MessageRevision, sr_cr.revision_id)
    assert head_cr is not None and head_cr.text == "B" and head_cr.revision_number == 5


_CLOCK_START = datetime(2025, 1, 1, 6, 0, tzinfo=UTC)


def _clock_messages(count: int = 3, *, exact: bool = True) -> list[dict]:
    """Messages whose local ``date`` runs three hours ahead of ``date_unixtime``."""
    messages = []
    for index in range(count):
        moment = _CLOCK_START + timedelta(minutes=index)
        message = {
            "id": index + 1,
            "type": "message",
            "date": (moment + timedelta(hours=3)).replace(tzinfo=None).isoformat(),
            "from": "Анна",
            "from_id": "user1",
            "text": f"Сообщение номер {index + 1} для проверки часов",
        }
        if exact:
            message["date_unixtime"] = str(int(moment.timestamp()))
        messages.append(message)
    return messages


def _clock_html(directory: Path, count: int = 3) -> Path:
    directory.mkdir()
    body = "".join(
        _html_message(
            index + 1,
            f"01 January 2025, 09:{index:02d}:00",
            f"Сообщение номер {index + 1} для проверки часов",
            sender_name="Анна",
            author_id=1,
        )
        for index in range(count)
    )
    (directory / "messages.html").write_text(_html_page("Архив группы", body), encoding="utf-8")
    return directory


def test_merge_of_json_and_html_keeps_the_local_times(tmp_path: Path) -> None:
    html = _clock_html(tmp_path / "html", 4)
    with_numbers = _write_json_export(tmp_path / "numbers.json", _clock_messages())
    without_numbers = _write_json_export(
        tmp_path / "plain.json", _clock_messages(exact=False)
    )
    service = ExportMergeService()
    merged = service.merge([ExportInput(with_numbers), ExportInput(html)])
    before = service.merge([ExportInput(without_numbers), ExportInput(html)])

    def times(result):
        return [
            (m.external_id, m.sent_at, m.source_local_timestamp, m.source_timezone_assumption)
            for m in result.messages
        ]

    assert times(merged) == times(before)
    assert merged.messages[0].sent_at == datetime(2025, 1, 1, 9, 0, tzinfo=UTC)


def test_merge_is_exact_only_when_every_file_is_exact(tmp_path: Path) -> None:
    old = _write_json_export(tmp_path / "old.json", _clock_messages(3))
    new = _write_json_export(tmp_path / "new.json", _clock_messages(4))
    local = _write_json_export(tmp_path / "local.json", _clock_messages(4, exact=False))
    service = ExportMergeService()

    exact = service.merge([ExportInput(old), ExportInput(new)])
    assert exact.messages[0].sent_at == _CLOCK_START
    assert {m.source_timezone_assumption for m in exact.messages} == {"UNIX_UTC"}

    mixed = service.merge([ExportInput(old), ExportInput(local)])
    assert mixed.messages[0].sent_at == datetime(2025, 1, 1, 9, 0, tzinfo=UTC)
    assert {m.source_timezone_assumption for m in mixed.messages} == {
        "UTC_ASSUMED_FROM_TELEGRAM_EXPORT"
    }


@pytest.mark.parametrize("exact", [True, False])
def test_merged_file_imported_again_keeps_its_time_assumption(
    db_session: Session, tmp_path: Path, exact: bool
) -> None:
    old = _write_json_export(tmp_path / "old.json", _clock_messages(3, exact=exact))
    new = _write_json_export(tmp_path / "new.json", _clock_messages(4, exact=exact))
    result = ExportMergeService().merge([ExportInput(old), ExportInput(new)])
    merged = write_merged_telegram_json(result, tmp_path / "merged.json")
    assert telegram_time_basis(merged) == ("exact" if exact else "local")

    corpus = Corpus(name="Повторный импорт", language="ru")
    db_session.add(corpus)
    db_session.commit()
    stored = ContentAddressedStore(tmp_path / "objects").put_bytes(merged.read_bytes())
    ImportService(db_session).import_object(
        corpus, stored, "merged.json", "application/json", "telegram"
    )
    rows = {row.external_id: row for row in db_session.scalars(select(Message))}
    for record in result.messages:
        row = rows[record.external_id]
        assert row.sent_at.replace(tzinfo=UTC) == record.sent_at
        assert row.source_timezone_assumption == record.source_timezone_assumption
        assert row.source_local_timestamp == record.source_local_timestamp
        assert row.resolution_confidence == record.resolution_confidence


@pytest.mark.parametrize("first_exact", [True, False])
def test_merge_route_refuses_another_clock(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first_exact: bool
) -> None:
    from prometheus_observatory.config import get_settings

    monkeypatch.setenv("PROMETHEUS_OBJECT_STORE", str(tmp_path / "objects"))
    get_settings.cache_clear()
    try:
        corpus = Corpus(name="Часы", language="ru")
        db_session.add(corpus)
        db_session.commit()
        store = ContentAddressedStore(tmp_path / "objects")
        first = _write_json_export(
            tmp_path / "first.json", _clock_messages(2, exact=first_exact)
        )
        stored = store.put_bytes(first.read_bytes())
        ImportService(db_session).import_object(
            corpus, stored, "first.json", "application/json", "telegram"
        )
        old = _write_json_export(tmp_path / "old.json", _clock_messages(3, exact=not first_exact))
        new = _write_json_export(tmp_path / "new.json", _clock_messages(4, exact=not first_exact))

        response = _make_client(db_session).post(
            f"/api/corpora/{corpus.id}/imports/merge",
            files=[
                ("files", (path.name, path.read_bytes(), "application/json"))
                for path in (old, new)
            ],
        )
        assert response.status_code == 409
        assert response.json()["detail"] == {
            "code": "telegram_time_basis_conflict",
            "message": "В этом корпусе время сообщений записано по-другому. "
            "Импортируйте этот экспорт в новый корпус.",
        }
        assert len(db_session.scalars(select(Message)).all()) == 2
        assert [path for path in store.root.rglob("*") if path.is_file()] == [stored.path]
    finally:
        get_settings.cache_clear()
