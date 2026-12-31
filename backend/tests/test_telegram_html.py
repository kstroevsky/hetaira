from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from prometheus_observatory.identity import ParticipantIdentityService
from prometheus_observatory.importers import (
    ExportInput,
    ExportMergeService,
    ImportService,
    TimeBasisConflictError,
)
from prometheus_observatory.importers.reactions import message_reactors, normalize_reactions
from prometheus_observatory.importers.telegram_html import TelegramHTMLParser
from prometheus_observatory.models import (
    Corpus,
    Message,
    Participant,
    ParticipantIdentity,
    ResponseRelation,
    SnapshotMessageReactor,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.schemas import ImportResult
from prometheus_observatory.workspace import WorkspaceService


def write_export(root: Path) -> None:
    root.mkdir()
    (root / "messages.html").write_text(
        """<!doctype html><html><head><title>Русский чат</title></head><body>
        <div class="message service"><div class="body details">17 June 2024</div></div>
        <div class="message default clearfix" id="message1"><div class="pull_left userpic_wrap">
        <img src="photos/author_42.jpg"></div><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:00:00">12:00</div>
        <div class="from_name">Анна</div><div class="text">Первое сообщение.</div></div></div>
        <div class="message default clearfix joined" id="message2"><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:01:00">12:01</div>
        <div class="reply_to details"><a href="#go_to_message1">this message</a></div>
        <div class="text">Продолжение<br>на новой строке.</div></div></div>
        <div class="message service" id="message3"><div class="body details">User joined</div></div>
        </body></html>""",
        encoding="utf-8",
    )
    (root / "messages2.html").write_text(
        """<!doctype html><html><head><title>Русский чат</title></head><body>
        <div class="message default clearfix" id="message4"><div class="pull_left userpic_wrap">
        <img src="photos/author_99.jpg"></div><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:02:00">12:02</div>
        <div class="from_name">Борис</div><div class="text">Ответ.</div>
        <div class="media_wrap clearfix"><div class="title bold">Photo</div>
        <div class="status details">Not included.</div></div></div></div>
        <div class="message default clearfix" id="message5"><div class="pull_left userpic_wrap">
        <div class="userpic userpic6"><div class="initials">DA</div></div></div><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:03:00">12:03</div>
        <div class="from_name">Deleted Account</div><div class="text">Первый удалённый.</div>
        </div></div>
        <div class="message default clearfix joined" id="message6"><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:04:00">12:04</div>
        <div class="text">Продолжение удалённого.</div></div></div>
        <div class="message default clearfix" id="message7"><div class="pull_left userpic_wrap">
        <div class="userpic userpic3"><div class="initials">DA</div></div></div><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:05:00">12:05</div>
        <div class="from_name">Deleted Account</div><div class="text">Другой удалённый.</div>
        </div></div>
        <div class="message default clearfix" id="message8"><div class="pull_left userpic_wrap">
        <div class="userpic userpic2"><div class="initials">SU</div></div></div><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:06:00">12:06</div>
        <div class="from_name"><a href="https://t.me/source_user">Source User</a></div>
        <div class="text">Аккаунт с логином.</div></div></div>
        <div class="message default clearfix" id="message9"><div class="pull_left userpic_wrap">
        <div class="userpic userpic4"><div class="initials">RN</div></div></div><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:07:00">12:07</div>
        <div class="from_name"><a href="https://t.me/source_user">Renamed User</a></div>
        <div class="text">Тот же логин после переименования.</div></div></div>
        <div class="message default clearfix" id="message10"><div class="pull_left userpic_wrap">
        <img src="photos/author_999.jpg"></div><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:08:00">12:08</div>
        <div class="from_name">Roster Bot</div><div class="text">
        The following users are approved:<br>
        - <code>5331440637</code>: Early Bird<br>- <code>1825173773</code>: Людвиг<br>
        - <code>12345</code>: Third User</div></div></div>
        <div class="message default clearfix" id="message11"><div class="pull_left userpic_wrap">
        <div class="userpic userpic5"><div class="initials">EB</div></div></div><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:09:00">12:09</div>
        <div class="from_name">Early Bird</div><div class="text">Сообщение без фотографии.</div>
        </div></div>
        <div class="message default clearfix" id="message12"><div class="pull_left userpic_wrap">
        <img src="photos/author_1825173773.jpg"></div><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:10:00">12:10</div>
        <div class="from_name">Undefined</div><div class="text">Сообщение после смены имени.</div>
        </div></div>
        </body></html>""",
        encoding="utf-8",
    )


def test_html_parser_preserves_joined_sender_reply_service_and_missing_media(
    tmp_path: Path,
) -> None:
    export = tmp_path / "export"
    write_export(export)
    parser = TelegramHTMLParser()
    metadata = parser.metadata(export)
    messages = list(parser.iter_messages(export))
    assert metadata.title == "Русский чат"
    assert [message.external_id for message in messages] == [
        "1",
        "2",
        "3",
        "4",
        "5",
        "6",
        "7",
        "8",
        "9",
        "10",
        "11",
        "12",
    ]
    assert messages[1].sender_external_id == messages[0].sender_external_id == "user42"
    assert messages[1].reply_to_external_id == "1"
    assert "\n" in messages[1].text
    assert messages[2].message_type == "service"
    assert messages[2].resolution_confidence == 0.1
    assert messages[3].attachments[0].metadata["included"] is False
    assert messages[4].sender_external_id is messages[5].sender_external_id is None
    assert messages[6].sender_external_id is None
    assert messages[4].sender_name == "Deleted Account"
    assert messages[4].metadata["source_sender_name"] == "Deleted Account"
    assert messages[4].metadata["sender_identity_basis"] == "unresolved_sender_run"
    assert messages[4].metadata["unresolved_sender_run_id"] == "message:5"
    assert messages[5].metadata["unresolved_sender_run_id"] == "message:5"
    assert messages[6].metadata["unresolved_sender_run_id"] == "message:7"
    assert messages[7].sender_external_id == messages[8].sender_external_id
    assert messages[7].sender_external_id == "username:source_user"
    assert messages[7].metadata["sender_identity_basis"] == "telegram_username"
    assert messages[10].sender_external_id == "user5331440637"
    assert messages[10].metadata["sender_identity_basis"] == "source_directory_mapping"
    assert messages[11].sender_external_id == "user1825173773"


def test_html_directory_is_content_addressed_and_importable(
    db_session: Session, tmp_path: Path
) -> None:
    export = tmp_path / "export"
    write_export(export)
    store = ContentAddressedStore(tmp_path / "objects")
    first = store.put_directory(export)
    second = store.put_directory(export)
    assert first.sha256 == second.sha256
    corpus = Corpus(
        name="HTML",
        language="ru",
        source_type="telegram_html",
        privacy_policy="LOCAL_ONLY",
    )
    db_session.add(corpus)
    db_session.commit()
    result = ImportService(db_session).import_object(
        corpus,
        first,
        export.name,
        "application/x-tar",
        "telegram_html",
    )
    assert result.imported_messages == 12
    assert db_session.scalar(select(func.count()).select_from(Participant)) == 6
    assert db_session.scalar(select(func.count()).select_from(Message)) == 12
    unresolved = db_session.scalar(select(Message).where(Message.external_id == "5"))
    assert unresolved is not None and unresolved.sender_id is None
    assert unresolved.raw_metadata["unresolved_sender_run_id"] == "message:5"
    rendered = {item.external_id: item for item in WorkspaceService(db_session).messages(corpus.id)}
    assert rendered["5"].sender_name == "Deleted Account"
    undefined_identity = db_session.scalar(
        select(ParticipantIdentity).where(ParticipantIdentity.external_id == "user1825173773")
    )
    assert undefined_identity is not None
    identity_profile = ParticipantIdentityService(db_session).profile(
        undefined_identity.participant_id
    )
    assert identity_profile["observed_names"] == [{"name": "Undefined", "messages": 1}]
    assert identity_profile["roster_aliases"][0]["alias"] == "Людвиг"
    assert identity_profile["roster_aliases"][0]["evidence_message_ids"]
    relation = db_session.scalar(select(ResponseRelation))
    assert relation is not None and relation.explicit is True


def test_telegram_swift_peer_id_unpacking_aligns_html_and_json_merge(
    db_session: Session, tmp_path: Path
) -> None:
    """TelegramSwift macOS HTML exports pack 64-bit user/channel PeerIds in author_<N>.jpg."""
    import json

    from prometheus_observatory.importers import ExportInput

    user64_id = (1 << 32) + 1_036_473_341  # 5331440637 (> 2^32)
    packed_user64 = (1 << 35) | (user64_id & 0xFFFFFFFF)
    channel_id = 1_456_789_012
    packed_channel = (2 << 32) | channel_id

    html_dir = tmp_path / "html_tswift"
    html_dir.mkdir()
    (html_dir / "messages.html").write_text(
        f"""<!doctype html><html><head><title>Общий чат</title></head><body>
        <div class="message service"><div class="body details">17 June 2024</div></div>
        <div class="message default clearfix" id="message1"><div class="pull_left userpic_wrap">
        <img src="photos/author_{packed_user64}.jpg"></div><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:00:00">12:00</div>
        <div class="from_name">Мария</div>
        <div class="text">Первая строка<br><br>Вторая строка</div></div></div>
        <div class="message default clearfix" id="message2"><div class="pull_left userpic_wrap">
        <img src="photos/author_{packed_channel}.jpg"></div><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:01:00">12:01</div>
        <div class="from_name">Канал</div><div class="text">Объявление канала.</div></div></div>
        <div class="message default clearfix" id="message3"><div class="pull_left userpic_wrap">
        <div class="userpic userpic6"><div class="initials">DA</div></div></div><div class="body">
        <div class="pull_right date details" title="17 June 2024, 12:02:00">12:02</div>
        <div class="from_name">Deleted Account</div>
        <div class="text">Реплика удалённого.</div></div></div>
        </body></html>""",
        encoding="utf-8",
    )

    json_path = tmp_path / "result.json"
    json_path.write_text(
        json.dumps(
            {
                "id": 999001,
                "name": "Общий чат",
                "type": "private_supergroup",
                "messages": [
                    {
                        "id": 1,
                        "type": "message",
                        "date": "2024-06-17T12:00:00",
                        "from": "Мария",
                        "from_id": f"user{user64_id}",
                        "text": "Первая строка\n\nВторая строка",
                    },
                    {
                        "id": 2,
                        "type": "message",
                        "date": "2024-06-17T12:01:00",
                        "from": "Канал",
                        "from_id": f"channel{channel_id}",
                        "text": "Объявление канала.",
                    },
                    {
                        "id": 3,
                        "type": "message",
                        "date": "2024-06-17T12:02:00",
                        "from": None,
                        "from_id": "user777000111",
                        "text": "Реплика удалённого.",
                    },
                    {
                        "id": 4,
                        "type": "message",
                        "date": "2024-06-17T12:03:00",
                        "from": None,
                        "from_id": "user888000222",
                        "text": "Второй удалённый.",
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # Verify parser directly unpacks TelegramSwift PeerIds
    parsed_html = list(TelegramHTMLParser().iter_messages(html_dir))
    assert parsed_html[0].sender_external_id == f"user{user64_id}"
    assert parsed_html[1].sender_external_id == f"channel{channel_id}"

    # Verify mixed-format merge + import unifies identities and assigns distinct deleted labels
    corpus = Corpus(name="Mixed", language="ru", privacy_policy="LOCAL_ONLY")
    db_session.add(corpus)
    db_session.commit()
    store = ContentAddressedStore(tmp_path / "objects")
    res = ImportService(db_session).import_merged_exports(
        corpus,
        [ExportInput(path=html_dir, label="html"), ExportInput(path=json_path, label="json")],
        store=store,
    )
    assert res.imported_messages == 4
    participants = list(
        db_session.scalars(select(Participant).where(Participant.corpus_id == corpus.id))
    )
    names = sorted(p.display_name for p in participants)
    assert len(participants) == 4
    assert "Мария" in names
    assert "Канал" in names
    deleted_names = [n for n in names if n.startswith("Удалённый аккаунт · ")]
    assert len(deleted_names) == 2
    assert len(set(deleted_names)) == 2
    assert "Системное сообщение" not in names



# The page that Telegram Desktop writes: another date, and reactions with small pictures


def _picture(name: str) -> str:
    letters = "".join(word[0] for word in name.split())
    return (
        '<div class="userpic userpic1" style="width: 20px; height: 20px">'
        f'<div class="initials" style="line-height: 20px" title="{name}">{letters}</div></div>'
    )


def _reaction(emoji: str, *people: str, count: int | None = None, paid: bool = False) -> str:
    pictures = f'<span class="userpics">{"".join(map(_picture, people))}</span>' if people else ""
    number = f'<span class="count">{count}</span>' if count is not None else ""
    kind = "reaction paid" if paid else "reaction"
    return f'<span class="{kind}"><span class="emoji">{emoji}</span>{pictures}{number}</span>'


def _desktop_message(
    number: int,
    title: str,
    *,
    sender: str | None = None,
    forwarded: str | None = None,
    body: str = "Текст",
    reactions: str = "",
) -> str:
    name = f'<div class="from_name">{sender}</div>' if sender else ""
    text = f'<div class="text">{body}</div>'
    if forwarded is not None:
        first = (
            f'<div class="from_name">{forwarded}<span class="date details" title="{title}">'
            " 01.02.2025 10:00:00</span></div>"
            if forwarded
            else ""
        )
        text = f'<div class="forwarded body">{first}{text}</div>'
    joined = "" if sender else " joined"
    return (
        f'<div class="message default clearfix{joined}" id="message{number}"><div class="body">'
        f'<div class="pull_right date details" title="{title}">10:00</div>{name}{text}'
        f'<span class="reactions">{reactions}</span></div></div>'
    )


def _desktop_export(root: Path, *messages: str) -> Path:
    root.mkdir()
    (root / "messages.html").write_text(
        "<!DOCTYPE html><html><head><title>Чат</title></head><body>"
        f'<div class="history">{"".join(messages)}</div></body></html>',
        encoding="utf-8",
    )
    return root


def _import_html(session: Session, corpus: Corpus, export: Path) -> ImportResult:
    stored = ContentAddressedStore(export.parent / "store").put_directory(export)
    return ImportService(session).import_object(
        corpus, stored, export.name, "application/x-tar", "telegram_html"
    )


def test_a_desktop_page_gives_the_exact_time(tmp_path: Path) -> None:
    export = _desktop_export(
        tmp_path / "exact",
        _desktop_message(1, "01.02.2025 10:00:00 UTC+03:00", sender="Аня Тест"),
        _desktop_message(2, "01.08.2025 10:00:00 UTC-03:30"),
    )
    first, second = TelegramHTMLParser().iter_messages(export)
    assert first.sent_at == datetime(2025, 2, 1, 7, 0, tzinfo=UTC)
    assert second.sent_at == datetime(2025, 8, 1, 13, 30, tzinfo=UTC)
    assert (first.source_timezone_assumption, first.resolution_confidence) == ("UNIX_UTC", 1.0)

    # One message without an offset, and the whole export stays on the local clock.
    mixed = _desktop_export(
        tmp_path / "mixed",
        _desktop_message(1, "01.02.2025 10:00:00 UTC+03:00", sender="Аня Тест"),
        _desktop_message(2, "17 June 2025, 12:00:00"),
    )
    first, second = TelegramHTMLParser().iter_messages(mixed)
    assert first.sent_at == datetime(2025, 2, 1, 10, 0, tzinfo=UTC)
    assert second.sent_at == datetime(2025, 6, 17, 12, 0, tzinfo=UTC)
    assert {first.source_timezone_assumption, second.source_timezone_assumption} == {
        "UTC_PLACEHOLDER_TIMEZONE_UNSPECIFIED"
    }


def test_a_desktop_reaction_is_not_mixed_with_names_and_numbers(tmp_path: Path) -> None:
    three = ("Аня Тест", "Боря Тест", "Вика Тест")
    link = '<a href = "stickers/one.tgs">\N{WAVING HAND SIGN}</a>'
    lost = '<a href="" onclick="return ShowNotLoadedEmoji();">\N{WAVING HAND SIGN}</a>'
    found = _reaction("👍", three[0]) + _reaction("❤", *three) + _reaction("😁", *three, count=7)
    found += _reaction("🔥", count=5) + _reaction(link, count=2) + _reaction(lost, count=4)
    found += _reaction("⭐", count=6, paid=True) + (
        '<span class="reaction">👏 <span class="count">3</span></span>'
    )
    export = _desktop_export(
        tmp_path / "export",
        _desktop_message(1, "01.02.2025 10:00:00 UTC+03:00", sender="Гена Тест", reactions=found),
    )
    (message,) = TelegramHTMLParser().iter_messages(export)
    reactions = normalize_reactions(message.metadata["reactions"])
    assert {item["emoji"]: item["count"] for item in reactions} == {
        "👍": 1,
        "❤": 3,
        "😁": 7,
        "🔥": 5,
        "stickers/one.tgs": 2,
        "cemoji:unknown": 4,
        "⭐": 6,
        "👏": 3,
    }
    named = message_reactors(message)
    assert [r.name for r in named if r.reaction_key == "❤"] == list(three)
    assert {r.external_id for r in named} == {None}


def test_a_forward_in_a_row_of_messages_stays_with_its_sender(tmp_path: Path) -> None:
    title = "01.02.2025 10:00:00 UTC+03:00"
    export = _desktop_export(
        tmp_path / "export",
        _desktop_message(1, title, sender="Аня Тест"),
        _desktop_message(2, title, forwarded="Чужой Канал"),
        _desktop_message(3, title, forwarded=""),
        _desktop_message(4, title),
    )
    messages = list(TelegramHTMLParser().iter_messages(export))
    assert {message.sender_name for message in messages} == {"Аня Тест"}
    assert [message.metadata["forwarded_from"] for message in messages] == [
        None,
        "Чужой Канал",
        "Чужой Канал",
        None,
    ]


def test_a_name_on_a_page_counts_only_when_one_person_has_it(
    db_session: Session, tmp_path: Path
) -> None:
    title = "01.02.2025 10:00:00 UTC+03:00"
    corpus = Corpus(name="Чат", language="ru")
    db_session.add(corpus)
    db_session.commit()

    def signed(number: int, user: str, name: str, **extra: str) -> str:
        link = f'<a href="https://t.me/{user}">{name}</a>'
        return _desktop_message(number, title, sender=link, **extra)

    export = _desktop_export(
        tmp_path / "export",
        signed(1, "anna_test", "Аня Тест"),
        signed(2, "first_boris", "Боря Тест"),
        signed(3, "other_boris", "Боря Тест"),
        signed(
            4,
            "gena_test",
            "Гена Тест",
            reactions=_reaction("👍", "Аня Тест", "Боря Тест", "Кто-то"),
        ),
    )
    done = _import_html(db_session, corpus, export)
    (row,) = db_session.scalars(select(SnapshotMessageReactor))
    assert (row.reactor_external_id, row.source) == ("username:anna_test", "html_title")
    assert row.participant_id is not None
    assert (done.reactions.total, done.reactions.named) == (3, 1)


def test_an_exact_page_does_not_join_an_archive_with_local_time(
    db_session: Session, tmp_path: Path
) -> None:
    corpus = Corpus(name="Чат", language="ru")
    db_session.add(corpus)
    db_session.commit()
    local = _desktop_message(1, "17 June 2025, 12:00:00", sender="Аня Тест")
    exact = _desktop_message(1, "01.02.2025 10:00:00 UTC+03:00", sender="Аня Тест")
    _import_html(db_session, corpus, _desktop_export(tmp_path / "local", local))
    with pytest.raises(TimeBasisConflictError):
        _import_html(db_session, corpus, _desktop_export(tmp_path / "exact", exact))


def test_a_merge_puts_an_exact_and_a_local_page_on_the_local_clock(tmp_path: Path) -> None:
    exact = _desktop_message(1, "17.06.2025 12:00:00 UTC+03:00", sender="Аня Тест", body="Да " * 9)
    local = _desktop_message(1, "17 June 2025, 12:00:00", sender="Аня Тест", body="Да " * 9)
    pages = [
        ExportInput(_desktop_export(tmp_path / name, message))
        for name, message in (("exact", exact), ("local", local))
    ]
    (record,) = ExportMergeService().merge(pages).messages
    assert record.sent_at == datetime(2025, 6, 17, 12, 0, tzinfo=UTC)
    (record,) = ExportMergeService().merge([pages[0], pages[0]]).messages
    assert record.sent_at == datetime(2025, 6, 17, 9, 0, tzinfo=UTC)
