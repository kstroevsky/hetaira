"""Tool answers as data, in the form that ``output_schemas.py`` declares.

A client may show its model only this form, so it repeats what the text says: the same facts, the
caveats, and the same excerpts cut in the same places. Numbers are rounded as in the text, so that
check_claim accepts them. People and messages go by their short names (``@P1``, ``@M1``), never by
database identifiers.
"""

from __future__ import annotations

from datetime import datetime, time
from typing import Any

from .packer import PackedDossier, sanitize_inline_label
from .tool_schemas import to_float


def share(value: Any) -> float | None:
    """A share from 0 to 1, to the tenth of a percent that the text shows."""
    number = to_float(value)
    return None if number is None else round(round(number * 100, 1) / 100, 3)


def points(value: Any) -> float | None:
    number = to_float(value)
    return None if number is None else round(number, 1)


def person(alias: str, name: str) -> dict[str, str]:
    return {"alias": alias, "name": sanitize_inline_label(name, max_chars=48)}


def reply_rate(confirmed: Any, at_most: Any) -> dict[str, float | None]:
    return {"confirmed": share(confirmed), "at_most": share(at_most)}


def period(
    label: str, date_from: datetime | None, date_to_exclusive: datetime | None
) -> dict[str, dict[str, str | None]]:
    """The ``period`` field, or nothing when the answer covers the whole archive."""

    def day(moment: datetime | None) -> str | None:
        if moment is None:
            return None
        return (moment.date() if moment.time() == time() else moment).isoformat()

    if date_from is None and date_to_exclusive is None:
        return {}
    bounds = {"from": day(date_from), "to_exclusive": day(date_to_exclusive)}
    return {"period": {"label": sanitize_inline_label(label, max_chars=60), **bounds}}


def change(comparison: dict[str, Any]) -> dict[str, float | None]:
    bounds = comparison.get("missingness_bounds") or {}
    return {
        "before": share(comparison.get("pooled_before")),
        "after": share(comparison.get("pooled_after")),
        "change_pp": points(comparison.get("total_change_pp")),
        "lower_pp": points(bounds.get("diff_lower_pp")),
        "upper_pp": points(bounds.get("diff_upper_pp")),
    }


def sample(units: dict[str, Any]) -> dict[str, Any]:
    """What an ``@H*`` sample holds, counted in every unit."""
    return {
        "messages": units["message_count"],
        "conversations": units["distinct_conversations"],
        "episodes": units["distinct_episodes"],
        "participants": units["distinct_resolved_contributors"],
        "unresolved_sender_messages": units["unresolved_sender_messages"],
        "largest_author_share": share(units["dominant_contributor_share"]),
        "top_authors": [
            {
                "author": sanitize_inline_label(row["contributor"], max_chars=60),
                "messages": row["messages"],
            }
            for row in units["top_contributors"]
        ],
    }


def structured_result(packed: PackedDossier) -> dict[str, Any]:
    skeleton = packed.skeleton
    note = sanitize_inline_label(skeleton.scope_note, max_chars=240)
    return {
        "answered_by": skeleton.answered_by,
        **({"dossier_id": skeleton.dossier_id} if skeleton.dossier_id else {}),
        "title": sanitize_inline_label(skeleton.title, max_chars=96),
        "epistemic_level": skeleton.epistemic_level,
        "causal_status": skeleton.causal_status,
        **({"note": note} if note else {}),
        "facts": list(packed.facts),
        "limitations": [
            sanitize_inline_label(text, max_chars=240) for text in skeleton.limitations[:3]
        ],
        "excerpts": [
            {
                "alias": shown.card.alias,
                "date": shown.card.sent_at_date,
                "author": sanitize_inline_label(shown.card.sender_label, max_chars=60),
                "role": sanitize_inline_label(shown.card.role_tag, max_chars=32),
                "is_counterexample": shown.card.is_counterexample,
                "untrusted_text": shown.text,
            }
            for shown in packed.excerpts
        ],
        "omitted_excerpts": packed.omitted_excerpts,
        **({"handle_id": skeleton.handle_id} if skeleton.handle_id else {}),
        "next_steps": [
            {
                "call": sanitize_inline_label(step.tool_call, max_chars=110),
                "reason": sanitize_inline_label(step.reason, max_chars=80),
            }
            for step in skeleton.next_steps[:3]
        ],
        "data": skeleton.structured_payload,
    }
