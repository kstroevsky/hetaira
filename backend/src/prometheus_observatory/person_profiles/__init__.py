"""Participant profile F-1 engine: message facts, measurement gates, and core habits."""

from .gate import (
    KIND_CODE,
    KIND_FORWARDED,
    KIND_LINK,
    KIND_QUESTION,
    KIND_QUOTE,
    KIND_REPLY,
    KIND_STARTED_TALK,
    KIND_STORY,
    KIND_THANKS,
    RULES_VERSION,
)
from .service import (
    ProfileConflictError,
    ProfileNotFoundError,
    get_person_profile,
    get_profile_settings,
    record_correction,
    run_profile_f1,
    update_profile_settings,
)

__all__ = [
    "KIND_CODE",
    "KIND_FORWARDED",
    "KIND_LINK",
    "KIND_QUESTION",
    "KIND_QUOTE",
    "KIND_REPLY",
    "KIND_STARTED_TALK",
    "KIND_STORY",
    "KIND_THANKS",
    "RULES_VERSION",
    "ProfileConflictError",
    "ProfileNotFoundError",
    "get_person_profile",
    "get_profile_settings",
    "record_correction",
    "run_profile_f1",
    "update_profile_settings",
]
