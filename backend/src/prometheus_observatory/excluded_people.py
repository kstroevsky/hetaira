"""Global list of people who must stay out of every later import."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from .export_filter import is_numbered_external_id
from .models import ExcludedPerson

NO_NUMBER = "У этого участника нет номера. Найдите его в архиве из JSON."
BARE_NUMBER = re.compile(r"^\d+$")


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


def excluded_after(session: Session, moment: datetime | None) -> bool:
    started = as_utc(moment)
    if started is None:
        return False
    for created in session.scalars(select(ExcludedPerson.created_at)):
        created_at = as_utc(created)
        if created_at is not None and created_at > started:
            return True
    return False
