"""Global list of people who must stay out of every later import."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Text, cast, func, or_, select
from sqlalchemy.orm import Session

from .export_filter import is_numbered_external_id, names_in_reactions
from .models import (
    Conversation,
    Corpus,
    CorpusSnapshot,
    ExcludedPerson,
    Message,
    ParticipantAccountLink,
    ParticipantIdentity,
    new_id,
)
from .person_removal import purge_person
from .read_cache import clear_all_read_caches

NO_NUMBER = "У этого участника нет номера. Найдите его в архиве из JSON."
CANNOT_VERIFY = "нельзя проверить"
INCOMPLETE = "Не закончено: старый архив нельзя проверить"
BARE_NUMBER = re.compile(r"^\d+$")
TELEGRAM_PLATFORMS = frozenset({"telegram", "telegram_html"})


class ExcludedPersonInvalid(ValueError):
    """The given id cannot be stored."""


class ExcludedPersonNotFound(LookupError):
    """No excluded-person row with this id."""


def as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def normalize_external_id(raw: str) -> str:
    text = (raw or "").strip()
    if BARE_NUMBER.fullmatch(text):
        text = f"user{text}"
    if text.startswith("username:"):
        raise ExcludedPersonInvalid(NO_NUMBER)
    if not is_numbered_external_id(text):
        raise ExcludedPersonInvalid(NO_NUMBER)
    return text


def list_excluded_ids(session: Session) -> frozenset[str]:
    return frozenset(session.scalars(select(ExcludedPerson.external_id)))


def excluded_participants(session: Session, corpus_id: str) -> frozenset[str]:
    """Participants of this archive who are on the exclusion list."""
    excluded = list_excluded_ids(session)
    if not excluded:
        return frozenset()
    return frozenset(
        session.scalars(
            select(ParticipantIdentity.participant_id).where(
                ParticipantIdentity.corpus_id == corpus_id,
                ParticipantIdentity.external_id.in_(sorted(excluded)),
            )
        )
    )


def excluded_after(session: Session, moment: datetime | None) -> bool:
    started = as_utc(moment)
    if started is None:
        return False
    for created in session.scalars(select(ExcludedPerson.created_at)):
        created_at = as_utc(created)
        if created_at is not None and created_at > started:
            return True
    return False


def _row_read(row: ExcludedPerson) -> dict[str, Any]:
    return {
        "id": row.id,
        "external_id": row.external_id,
        "created_at": row.created_at,
        "checked_corpus_ids": list(row.checked_corpus_ids or []),
    }


class ExcludedPeopleService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list_people(self) -> list[dict[str, Any]]:
        rows = list(
            self.session.scalars(
                select(ExcludedPerson).order_by(
                    ExcludedPerson.created_at.desc(), ExcludedPerson.id.desc()
                )
            )
        )
        return [_row_read(row) for row in rows]

    def add(
        self, *, participant_id: str | None = None, external_id: str | None = None
    ) -> dict[str, Any]:
        """Put a person on the list and take them out of what is stored, or change nothing."""
        try:
            result = self._add(participant_id=participant_id, external_id=external_id)
            purge_person(self.session, {item["external_id"] for item in result["stored"]})
            self.session.commit()
        except Exception:
            self.session.rollback()
            raise
        clear_all_read_caches()
        return result

    def _add(self, *, participant_id: str | None, external_id: str | None) -> dict[str, Any]:
        if bool(participant_id) == bool(external_id):
            raise ExcludedPersonInvalid("Нужен participant_id или номер участника.")
        stored: list[dict[str, Any]] = []
        skipped: list[str] = []
        if external_id is not None:
            stored.append(self._store(normalize_external_id(external_id)))
            return {"stored": stored, "skipped": skipped}
        assert participant_id is not None
        identity_ids = self._linked_participant_ids(participant_id)
        identities = list(
            self.session.scalars(
                select(ParticipantIdentity).where(
                    ParticipantIdentity.participant_id.in_(identity_ids)
                )
            )
        )
        if not identities:
            raise ExcludedPersonNotFound("participant not found")
        numbered = False
        for identity in identities:
            try:
                stored.append(self._store(normalize_external_id(identity.external_id)))
                numbered = True
            except ExcludedPersonInvalid:
                skipped.append(identity.external_id)
        if not numbered:
            raise ExcludedPersonInvalid(NO_NUMBER)
        return {"stored": stored, "skipped": skipped}

    def delete(self, person_id: str) -> None:
        row = self.session.get(ExcludedPerson, person_id)
        if row is None:
            raise ExcludedPersonNotFound("excluded person not found")
        self.session.delete(row)
        self.session.commit()

    def places(self, person_id: str) -> dict[str, Any]:
        row = self.session.get(ExcludedPerson, person_id)
        if row is None:
            raise ExcludedPersonNotFound("excluded person not found")
        checked = set(row.checked_corpus_ids or [])
        places: list[dict[str, Any]] = []
        unfinished = False
        for corpus in self.session.scalars(select(Corpus).order_by(Corpus.created_at, Corpus.id)):
            count = self._message_count(corpus.id, row.external_id)
            reactions = self._reaction_count(corpus.id, row.external_id)
            cannot_verify = self._cannot_verify(corpus.id)
            marked = corpus.id in checked
            show_note = cannot_verify and not marked
            if count == 0 and reactions == 0 and not show_note:
                continue
            latest_label = self.session.scalar(
                select(CorpusSnapshot.label)
                .where(CorpusSnapshot.corpus_id == corpus.id)
                .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
                .limit(1)
            )
            is_slice = corpus.source_type == "date_slice" or bool(
                latest_label and latest_label.startswith(("date-slice", "Срез "))
            )
            if show_note:
                unfinished = True
            places.append(
                {
                    "corpus_id": corpus.id,
                    "corpus_name": corpus.name,
                    "message_count": count,
                    "reaction_count": reactions,
                    "cannot_verify": show_note,
                    "cannot_verify_note": CANNOT_VERIFY if show_note else None,
                    "checked": marked,
                    "is_date_slice": is_slice,
                }
            )
        return {
            "id": row.id,
            "external_id": row.external_id,
            "places": places,
            "finished": not places,
            "incomplete_reason": INCOMPLETE if unfinished else None,
        }

    def mark_checked(self, person_id: str, corpus_id: str) -> dict[str, Any]:
        row = self.session.get(ExcludedPerson, person_id)
        if row is None:
            raise ExcludedPersonNotFound("excluded person not found")
        if self.session.get(Corpus, corpus_id) is None:
            raise ExcludedPersonNotFound("corpus not found")
        checked = list(row.checked_corpus_ids or [])
        if corpus_id not in checked:
            checked.append(corpus_id)
            row.checked_corpus_ids = checked
            self.session.commit()
        return self.places(person_id)

    def _store(self, external_id: str) -> dict[str, Any]:
        existing = self.session.scalar(
            select(ExcludedPerson).where(ExcludedPerson.external_id == external_id)
        )
        if existing is not None:
            return _row_read(existing)
        row = ExcludedPerson(id=new_id(), external_id=external_id, checked_corpus_ids=[])
        self.session.add(row)
        self.session.flush()
        return _row_read(row)

    def _linked_participant_ids(self, participant_id: str) -> set[str]:
        identity = self.session.scalar(
            select(ParticipantIdentity).where(
                ParticipantIdentity.participant_id == participant_id
            )
        )
        if identity is None:
            raise ExcludedPersonNotFound("participant not found")
        ids = {participant_id}
        frontier = [participant_id]
        while frontier:
            current = frontier.pop()
            links = self.session.scalars(
                select(ParticipantAccountLink).where(
                    ParticipantAccountLink.corpus_id == identity.corpus_id,
                    ParticipantAccountLink.status == "active",
                    ParticipantAccountLink.relation_kind == "same_person_confirmed",
                    or_(
                        ParticipantAccountLink.participant_a_id == current,
                        ParticipantAccountLink.participant_b_id == current,
                    ),
                )
            )
            for link in links:
                for linked_id in (link.participant_a_id, link.participant_b_id):
                    if linked_id not in ids:
                        ids.add(linked_id)
                        frontier.append(linked_id)
        return ids

    def _message_count(self, corpus_id: str, external_id: str) -> int:
        participant_ids = list(
            self.session.scalars(
                select(ParticipantIdentity.participant_id).where(
                    ParticipantIdentity.corpus_id == corpus_id,
                    ParticipantIdentity.external_id == external_id,
                )
            )
        )
        if not participant_ids:
            return 0
        return int(
            self.session.scalar(
                select(func.count())
                .select_from(Message)
                .join(Conversation, Message.conversation_id == Conversation.id)
                .where(
                    Conversation.corpus_id == corpus_id,
                    Message.sender_id.in_(participant_ids),
                )
            )
            or 0
        )

    def _reaction_count(self, corpus_id: str, external_id: str) -> int:
        """Messages whose stored export still names the person among those who reacted.

        The rows of `snapshot_message_reactors` go at once. The raw data stays until the archive
        is deleted, also when the person never wrote a message there.
        """
        found = self.session.execute(
            select(Message.raw_metadata)
            .join(Conversation, Message.conversation_id == Conversation.id)
            .where(
                Conversation.corpus_id == corpus_id,
                cast(Message.raw_metadata, Text).contains(f'"{external_id}"', autoescape=True),
            )
        )
        return sum(external_id in names_in_reactions(raw) for (raw,) in found)

    def _cannot_verify(self, corpus_id: str) -> bool:
        rows = self.session.execute(
            select(Message.message_type, Message.raw_metadata)
            .join(Conversation, Message.conversation_id == Conversation.id)
            .where(
                Conversation.corpus_id == corpus_id,
                Conversation.platform.in_(TELEGRAM_PLATFORMS),
            )
        )
        for message_type, raw in rows:
            if message_type == "service":
                continue
            sender = None if not isinstance(raw, dict) else raw.get("sender_external_id")
            sender_text = str(sender).strip() if sender is not None else ""
            if not is_numbered_external_id(sender_text):
                return True
        return False
