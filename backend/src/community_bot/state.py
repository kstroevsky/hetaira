"""Numbers-only SQLite state for the public bot."""

from __future__ import annotations

import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

SCHEMA_VERSION = 5
UPDATE_KEEP = timedelta(days=7)
DIGEST_KEEP = timedelta(days=1)
REPLY_KEEP = timedelta(days=14)
JOINED_KEEP = timedelta(days=14)
ACTION_KEEP = timedelta(days=90)
REMOVAL_KEEP = timedelta(days=90)
DESK_KEEP = timedelta(days=180)


def _iso(moment: datetime | None) -> str | None:
    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat()


def _parse(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


class State:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        created = not path.exists()
        self._db = sqlite3.connect(path)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA secure_delete=ON")
        self._db.execute("PRAGMA foreign_keys=ON")
        if created:
            os.chmod(path, 0o600)
        self._migrate()

    def close(self) -> None:
        self._db.close()

    def _migrate(self) -> None:
        version = int(self._db.execute("PRAGMA user_version").fetchone()[0])
        if version > SCHEMA_VERSION:
            raise RuntimeError("state file is newer than this program")
        if version < 1:
            self._db.executescript(
                """
                CREATE TABLE people (
                    user_id INTEGER PRIMARY KEY,
                    opted_out INTEGER NOT NULL DEFAULT 0,
                    helper INTEGER NOT NULL DEFAULT 0,
                    last_digest_message_id INTEGER,
                    previous_digest_message_id INTEGER,
                    last_digest_at TEXT,
                    joined_at TEXT,
                    updated_at TEXT
                );
                CREATE TABLE actions (
                    id INTEGER PRIMARY KEY,
                    at TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    user_id INTEGER,
                    message_id INTEGER,
                    result TEXT,
                    error_code INTEGER
                );
                CREATE TABLE removal_requests (
                    user_id INTEGER PRIMARY KEY,
                    at TEXT NOT NULL,
                    done_at TEXT
                );
                CREATE TABLE desk_cases (
                    id INTEGER PRIMARY KEY,
                    question_message_id INTEGER,
                    asked_at TEXT,
                    arm TEXT,
                    hinted_at TEXT,
                    suggested_user_ids TEXT,
                    owner_mark TEXT,
                    answered_within_24h INTEGER,
                    closed_at TEXT
                );
                CREATE TABLE settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            self._db.execute("PRAGMA user_version=1")
            self._db.commit()
            version = 1
        if version < 2:
            self._db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS desk_cases_question "
                "ON desk_cases(question_message_id)"
            )
            self._db.execute("PRAGMA user_version=2")
            self._db.commit()
            version = 2
        if version < 3:
            self._db.execute(
                """
                CREATE TABLE IF NOT EXISTS desk_replies (
                    question_message_id INTEGER PRIMARY KEY,
                    replied_at TEXT NOT NULL
                )
                """
            )
            self._db.execute("PRAGMA user_version=3")
            self._db.commit()
            version = 3
        if version < 4:
            self._db.execute(
                """
                CREATE TABLE IF NOT EXISTS hidden_senders (
                    sender_id INTEGER PRIMARY KEY,
                    hidden_at TEXT NOT NULL
                )
                """
            )
            self._db.execute("PRAGMA user_version=4")
            self._db.commit()
            version = 4
        if version < 5:
            desk_cols = {
                str(row[1]) for row in self._db.execute("PRAGMA table_info(desk_cases)")
            }
            removal_cols = {
                str(row[1])
                for row in self._db.execute("PRAGMA table_info(removal_requests)")
            }
            if "asker_user_id" not in desk_cols:
                self._db.execute("ALTER TABLE desk_cases ADD COLUMN asker_user_id INTEGER")
            if "notified_at" not in removal_cols:
                self._db.execute("ALTER TABLE removal_requests ADD COLUMN notified_at TEXT")
            self._db.executescript(
                """
                CREATE TABLE IF NOT EXISTS processed_updates (
                    update_id INTEGER PRIMARY KEY,
                    at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS pending_deletes (
                    chat_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    due_at TEXT NOT NULL,
                    PRIMARY KEY (chat_id, message_id)
                );
                CREATE TABLE IF NOT EXISTS digest_sends (
                    user_id INTEGER NOT NULL,
                    at TEXT NOT NULL
                );
                """
            )
            self._db.execute("PRAGMA user_version=5")
            self._db.commit()

    def get_setting(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row["value"])

    def set_setting(self, key: str, value: str) -> None:
        self._db.execute(
            """
            INSERT INTO settings(key, value) VALUES(?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )
        self._db.commit()

    def consent_at(self, gate: str) -> datetime | None:
        return _parse(self.get_setting(f"consent:{gate}"))

    def record_consent(self, gate: str, when: datetime) -> None:
        self.set_setting(f"consent:{gate}", _iso(when) or "")

    def paused(self) -> bool:
        return self.get_setting("paused") == "1"

    def set_paused(self, paused: bool) -> None:
        self.set_setting("paused", "1" if paused else "0")

    def person(self, user_id: int) -> sqlite3.Row | None:
        return self._db.execute("SELECT * FROM people WHERE user_id = ?", (user_id,)).fetchone()

    def ensure_person(self, user_id: int, now: datetime) -> sqlite3.Row:
        row = self.person(user_id)
        if row is None:
            self._db.execute(
                "INSERT INTO people(user_id, updated_at) VALUES(?, ?)",
                (user_id, _iso(now)),
            )
            self._db.commit()
            row = self.person(user_id)
        assert row is not None
        return row

    def opted_out(self, user_id: int) -> bool:
        row = self.person(user_id)
        return bool(row and row["opted_out"])

    def opted_out_ids(self) -> set[int]:
        rows = self._db.execute("SELECT user_id FROM people WHERE opted_out = 1").fetchall()
        return {int(row["user_id"]) for row in rows}

    def any_opted_out(self) -> bool:
        row = self._db.execute("SELECT 1 FROM people WHERE opted_out = 1 LIMIT 1").fetchone()
        if row is not None:
            return True
        hidden = self._db.execute("SELECT 1 FROM hidden_senders LIMIT 1").fetchone()
        return hidden is not None

    def hide_sender_id(self, sender_id: int, now: datetime) -> None:
        self._db.execute(
            """
            INSERT INTO hidden_senders(sender_id, hidden_at) VALUES(?, ?)
            ON CONFLICT(sender_id) DO UPDATE SET hidden_at = excluded.hidden_at
            """,
            (sender_id, _iso(now)),
        )
        self._db.commit()

    def sender_hidden(self, sender: str) -> bool:
        if not sender.startswith("chat:"):
            return False
        raw = sender[5:]
        if not raw.lstrip("-").isdigit():
            return False
        row = self._db.execute(
            "SELECT 1 FROM hidden_senders WHERE sender_id = ?",
            (int(raw),),
        ).fetchone()
        return row is not None

    def sender_blocked(self, sender: str) -> bool:
        if sender.isdigit():
            return self.opted_out(int(sender))
        return self.sender_hidden(sender)

    def set_opted_out(self, user_id: int, opted_out: bool, now: datetime) -> None:
        self.ensure_person(user_id, now)
        self._db.execute(
            "UPDATE people SET opted_out = ?, updated_at = ? WHERE user_id = ?",
            (1 if opted_out else 0, _iso(now), user_id),
        )
        self._db.commit()

    def set_joined_at(self, user_id: int, joined_at: datetime, now: datetime) -> None:
        self.ensure_person(user_id, now)
        self._db.execute(
            "UPDATE people SET joined_at = ?, updated_at = ? WHERE user_id = ?",
            (_iso(joined_at), _iso(now), user_id),
        )
        self._db.commit()

    def joined_at(self, user_id: int) -> datetime | None:
        row = self.person(user_id)
        return None if row is None else _parse(row["joined_at"])

    def digest_marks(self, user_id: int) -> tuple[int | None, int | None, datetime | None]:
        row = self.person(user_id)
        if row is None:
            return None, None, None
        last_id = row["last_digest_message_id"]
        previous = row["previous_digest_message_id"]
        return (
            int(last_id) if last_id is not None else None,
            int(previous) if previous is not None else None,
            _parse(row["last_digest_at"]),
        )

    def save_digest(
        self,
        user_id: int,
        *,
        newest_id: int | None,
        now: datetime,
        repeat: bool,
        period: bool,
    ) -> None:
        if period:
            return
        self.ensure_person(user_id, now)
        last_id, previous, last_at = self.digest_marks(user_id)
        if repeat:
            self._db.execute(
                """
                UPDATE people
                SET last_digest_message_id = ?, updated_at = ?
                WHERE user_id = ?
                """,
                (newest_id, _iso(now), user_id),
            )
        else:
            self._db.execute(
                """
                UPDATE people
                SET previous_digest_message_id = ?,
                    last_digest_message_id = ?,
                    last_digest_at = ?,
                    updated_at = ?
                WHERE user_id = ?
                """,
                (last_id, newest_id, _iso(now), _iso(now), user_id),
            )
        self._db.commit()
        del previous, last_at

    def forget_person(self, user_id: int, now: datetime) -> None:
        row = self.ensure_person(user_id, now)
        opted = int(row["opted_out"])
        joined = row["joined_at"]
        self._db.execute("DELETE FROM actions WHERE user_id = ?", (user_id,))
        self._db.execute(
            """
            UPDATE people
            SET helper = 0,
                last_digest_message_id = NULL,
                previous_digest_message_id = NULL,
                last_digest_at = NULL,
                opted_out = ?,
                joined_at = ?,
                updated_at = ?
            WHERE user_id = ?
            """,
            (opted, joined, _iso(now), user_id),
        )
        self._drop_desk_user(user_id)
        self._db.commit()

    def add_removal_request(self, user_id: int, now: datetime) -> bool:
        row = self._db.execute(
            "SELECT done_at FROM removal_requests WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        newly_opened = row is None or row["done_at"] is not None
        self._db.execute(
            """
            INSERT INTO removal_requests(user_id, at, done_at, notified_at)
            VALUES(?, ?, NULL, NULL)
            ON CONFLICT(user_id) DO UPDATE SET
                at = excluded.at,
                done_at = NULL,
                notified_at = CASE
                    WHEN removal_requests.done_at IS NOT NULL THEN NULL
                    ELSE removal_requests.notified_at
                END
            """,
            (user_id, _iso(now)),
        )
        self._db.commit()
        return newly_opened

    def mark_removal_notified(self, user_id: int, now: datetime) -> None:
        self._db.execute(
            """
            UPDATE removal_requests
            SET notified_at = ?
            WHERE user_id = ? AND done_at IS NULL
            """,
            (_iso(now), user_id),
        )
        self._db.commit()

    def unnotified_removal_ids(self) -> list[int]:
        rows = self._db.execute(
            """
            SELECT user_id FROM removal_requests
            WHERE done_at IS NULL AND notified_at IS NULL
            ORDER BY user_id
            """
        ).fetchall()
        return [int(row["user_id"]) for row in rows]

    def mark_removed(self, user_id: int, now: datetime) -> bool:
        cursor = self._db.execute(
            "UPDATE removal_requests SET done_at = ? WHERE user_id = ? AND done_at IS NULL",
            (_iso(now), user_id),
        )
        self._db.commit()
        return cursor.rowcount > 0

    def open_removal_ids(self) -> list[int]:
        rows = self._db.execute(
            "SELECT user_id FROM removal_requests WHERE done_at IS NULL ORDER BY user_id"
        ).fetchall()
        return [int(row["user_id"]) for row in rows]

    def log_action(
        self,
        *,
        at: datetime,
        kind: str,
        user_id: int | None = None,
        message_id: int | None = None,
        result: str | None = None,
        error_code: int | None = None,
    ) -> int:
        cursor = self._db.execute(
            """
            INSERT INTO actions(at, kind, user_id, message_id, result, error_code)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (_iso(at), kind, user_id, message_id, result, error_code),
        )
        self._db.commit()
        return int(cursor.lastrowid)

    def digest_users_since(self, since: datetime) -> int:
        row = self._db.execute(
            """
            SELECT COUNT(DISTINCT user_id) AS n
            FROM actions
            WHERE kind = 'digest' AND user_id IS NOT NULL AND at >= ?
            """,
            (_iso(since),),
        ).fetchone()
        return int(row["n"] if row else 0)

    def error_count_since(self, since: datetime) -> int:
        row = self._db.execute(
            """
            SELECT COUNT(*) AS n FROM actions
            WHERE at >= ? AND (error_code IS NOT NULL OR kind = 'broken_update')
            """,
            (_iso(since),),
        ).fetchone()
        return int(row["n"] if row else 0)

    def cleanup(self, now: datetime) -> None:
        joined_cut = _iso(now - JOINED_KEEP)
        action_cut = _iso(now - ACTION_KEEP)
        removal_cut = _iso(now - REMOVAL_KEEP)
        desk_cut = _iso(now - DESK_KEEP)
        reply_cut = _iso(now - REPLY_KEEP)
        self._db.execute(
            "UPDATE people SET joined_at = NULL WHERE joined_at IS NOT NULL AND joined_at < ?",
            (joined_cut,),
        )
        self._db.execute("DELETE FROM actions WHERE at < ?", (action_cut,))
        self._db.execute(
            "DELETE FROM removal_requests WHERE done_at IS NOT NULL AND done_at < ?",
            (removal_cut,),
        )
        self._archive_desk_outcomes(desk_cut)
        self._db.execute(
            "DELETE FROM desk_cases WHERE COALESCE(asked_at, closed_at) < ?",
            (desk_cut,),
        )
        self._db.execute(
            "DELETE FROM desk_replies WHERE replied_at < ?",
            (reply_cut,),
        )
        self._db.execute(
            "DELETE FROM processed_updates WHERE at < ?",
            (_iso(now - UPDATE_KEEP),),
        )
        self._db.execute(
            "DELETE FROM digest_sends WHERE at < ?",
            (_iso(now - DIGEST_KEEP),),
        )
        self._db.commit()

    def desk_outcome_tally(self) -> dict[str, int]:
        return {
            "hint_yes": self._setting_int("desk_tally_hint_yes"),
            "hint_n": self._setting_int("desk_tally_hint_n"),
            "hold_yes": self._setting_int("desk_tally_hold_yes"),
            "hold_n": self._setting_int("desk_tally_hold_n"),
        }

    def _setting_int(self, key: str) -> int:
        raw = self.get_setting(key)
        if raw is None or not raw.isdigit():
            return 0
        return int(raw)

    def _archive_desk_outcomes(self, desk_cut: str | None) -> None:
        if desk_cut is None:
            return
        rows = self._db.execute(
            """
            SELECT arm, answered_within_24h FROM desk_cases
            WHERE COALESCE(asked_at, closed_at) < ?
            ORDER BY id
            """,
            (desk_cut,),
        ).fetchall()
        tally = self.desk_outcome_tally()
        for row in rows:
            arm = row["arm"]
            answered = row["answered_within_24h"]
            if arm not in {"hint", "hold"} or answered not in (0, 1):
                continue
            tally[f"{arm}_n"] += 1
            if int(answered) == 1:
                tally[f"{arm}_yes"] += 1
        for key, value in tally.items():
            self._db.execute(
                """
                INSERT INTO settings(key, value) VALUES(?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (f"desk_tally_{key}", str(value)),
            )

    def drop_desk_user(self, user_id: int) -> None:
        self._drop_desk_user(user_id)
        self._db.commit()

    def set_desk_asker(self, case_id: int, user_id: int) -> None:
        self._db.execute(
            "UPDATE desk_cases SET asker_user_id = ? WHERE id = ?",
            (user_id, case_id),
        )
        self._db.commit()

    def desk_question_ids_for_asker(self, user_id: int) -> list[int]:
        rows = self._db.execute(
            """
            SELECT question_message_id FROM desk_cases
            WHERE asker_user_id = ? AND question_message_id IS NOT NULL
            """,
            (user_id,),
        ).fetchall()
        return [int(row["question_message_id"]) for row in rows]

    def unlink_desk_asker(self, user_id: int, now: datetime) -> None:
        stamp = _iso(now)
        self._db.execute(
            """
            UPDATE desk_cases
            SET closed_at = COALESCE(closed_at, ?),
                question_message_id = NULL,
                suggested_user_ids = '',
                asker_user_id = NULL
            WHERE asker_user_id = ?
            """,
            (stamp, user_id),
        )
        self._db.commit()

    def update_seen(self, update_id: int) -> bool:
        row = self._db.execute(
            "SELECT 1 FROM processed_updates WHERE update_id = ?",
            (update_id,),
        ).fetchone()
        return row is not None

    def mark_update(self, update_id: int, now: datetime) -> None:
        self._db.execute(
            """
            INSERT INTO processed_updates(update_id, at) VALUES(?, ?)
            ON CONFLICT(update_id) DO NOTHING
            """,
            (update_id, _iso(now)),
        )
        self._db.commit()

    def save_pending_delete(self, chat_id: int, message_id: int, due: datetime) -> None:
        self._db.execute(
            """
            INSERT INTO pending_deletes(chat_id, message_id, due_at) VALUES(?, ?, ?)
            ON CONFLICT(chat_id, message_id) DO UPDATE SET due_at = excluded.due_at
            """,
            (chat_id, message_id, _iso(due)),
        )
        self._db.commit()

    def drop_pending_delete(self, chat_id: int, message_id: int) -> None:
        self._db.execute(
            "DELETE FROM pending_deletes WHERE chat_id = ? AND message_id = ?",
            (chat_id, message_id),
        )
        self._db.commit()

    def list_pending_deletes(self) -> list[tuple[int, int, datetime]]:
        rows = self._db.execute(
            "SELECT chat_id, message_id, due_at FROM pending_deletes"
        ).fetchall()
        found: list[tuple[int, int, datetime]] = []
        for row in rows:
            due = _parse(row["due_at"])
            if due is None:
                continue
            found.append((int(row["chat_id"]), int(row["message_id"]), due))
        return found

    def record_digest_send(self, user_id: int, now: datetime) -> None:
        self._db.execute(
            "INSERT INTO digest_sends(user_id, at) VALUES(?, ?)",
            (user_id, _iso(now)),
        )
        self._db.commit()

    def digest_sends_since(self, user_id: int, since: datetime) -> list[datetime]:
        rows = self._db.execute(
            "SELECT at FROM digest_sends WHERE user_id = ? AND at >= ? ORDER BY at",
            (user_id, _iso(since)),
        ).fetchall()
        found: list[datetime] = []
        for row in rows:
            parsed = _parse(row["at"])
            if parsed is not None:
                found.append(parsed)
        return found

    def close_desk_questions(self, message_ids: list[int], now: datetime) -> None:
        if not message_ids:
            return
        stamp = _iso(now)
        for message_id in message_ids:
            self._db.execute(
                """
                UPDATE desk_cases
                SET closed_at = COALESCE(closed_at, ?)
                WHERE question_message_id = ? AND closed_at IS NULL
                """,
                (stamp, message_id),
            )
        self._db.commit()

    def forget_desk_questions(self, message_ids: list[int], now: datetime) -> None:
        self.close_desk_questions(message_ids, now)
        for message_id in message_ids:
            self._db.execute(
                """
                UPDATE desk_cases
                SET question_message_id = NULL, suggested_user_ids = ''
                WHERE question_message_id = ?
                """,
                (message_id,),
            )
            self._db.execute(
                "DELETE FROM actions WHERE message_id = ?",
                (message_id,),
            )
            self._db.execute(
                "DELETE FROM desk_replies WHERE question_message_id = ?",
                (message_id,),
            )
        self._db.commit()

    def desk_case_by_question(self, question_message_id: int) -> sqlite3.Row | None:
        return self._db.execute(
            "SELECT * FROM desk_cases WHERE question_message_id = ?",
            (question_message_id,),
        ).fetchone()

    def desk_case(self, case_id: int) -> sqlite3.Row | None:
        return self._db.execute(
            "SELECT * FROM desk_cases WHERE id = ?", (case_id,)
        ).fetchone()

    def desk_cases(self) -> list[sqlite3.Row]:
        return list(self._db.execute("SELECT * FROM desk_cases ORDER BY id").fetchall())

    def insert_desk_case(
        self,
        *,
        question_message_id: int,
        asked_at: datetime,
        arm: str,
        suggested_user_ids: str,
        asker_user_id: int | None = None,
    ) -> int:
        cursor = self._db.execute(
            """
            INSERT INTO desk_cases(
                question_message_id, asked_at, arm, hinted_at,
                suggested_user_ids, owner_mark, answered_within_24h, closed_at,
                asker_user_id
            ) VALUES(?, ?, ?, NULL, ?, NULL, NULL, NULL, ?)
            """,
            (
                question_message_id,
                _iso(asked_at),
                arm,
                suggested_user_ids,
                asker_user_id,
            ),
        )
        self._db.commit()
        return int(cursor.lastrowid)

    def mark_desk_hinted(self, case_id: int, now: datetime) -> None:
        self._db.execute(
            "UPDATE desk_cases SET hinted_at = ? WHERE id = ? AND hinted_at IS NULL",
            (_iso(now), case_id),
        )
        self._db.commit()

    def mark_desk_owner(self, case_id: int, mark: str) -> bool:
        cursor = self._db.execute(
            """
            UPDATE desk_cases SET owner_mark = ?
            WHERE id = ? AND owner_mark IS NULL
            """,
            (mark, case_id),
        )
        self._db.commit()
        return cursor.rowcount > 0

    def close_desk_case(
        self,
        case_id: int,
        now: datetime,
        *,
        answered: int | None,
    ) -> None:
        self._db.execute(
            """
            UPDATE desk_cases
            SET answered_within_24h = ?, closed_at = COALESCE(closed_at, ?)
            WHERE id = ?
            """,
            (answered, _iso(now), case_id),
        )
        self._db.commit()

    def set_desk_answered(self, case_id: int, answered: int | None) -> None:
        self._db.execute(
            "UPDATE desk_cases SET answered_within_24h = ? WHERE id = ?",
            (answered, case_id),
        )
        self._db.commit()

    def note_desk_reply(self, question_message_id: int, replied_at: datetime) -> None:
        self._db.execute(
            """
            INSERT INTO desk_replies(question_message_id, replied_at) VALUES(?, ?)
            ON CONFLICT(question_message_id) DO UPDATE SET
                replied_at = CASE
                    WHEN excluded.replied_at < desk_replies.replied_at
                    THEN excluded.replied_at
                    ELSE desk_replies.replied_at
                END
            """,
            (question_message_id, _iso(replied_at)),
        )
        self._db.commit()

    def desk_reply_at(self, question_message_id: int) -> datetime | None:
        row = self._db.execute(
            "SELECT replied_at FROM desk_replies WHERE question_message_id = ?",
            (question_message_id,),
        ).fetchone()
        return None if row is None else _parse(row["replied_at"])

    def _drop_desk_user(self, user_id: int) -> None:
        rows = self._db.execute("SELECT id, suggested_user_ids FROM desk_cases").fetchall()
        needle = str(user_id)
        for row in rows:
            raw = row["suggested_user_ids"] or ""
            ids = [part for part in str(raw).split(",") if part]
            if needle in ids:
                kept = ",".join(part for part in ids if part != needle)
                self._db.execute(
                    "UPDATE desk_cases SET suggested_user_ids = ? WHERE id = ?",
                    (kept, row["id"]),
                )

    def file_mode(self) -> int:
        return self.path.stat().st_mode & 0o777
