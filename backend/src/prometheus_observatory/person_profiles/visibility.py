"""Read-time visibility policy for the nine fact domains.

Hiding never deletes rows. ``public_safe_view`` drops sensitive domains and
applies ``is_harmless()``. ``profile_off`` and reserved recognition trials
suppress person-level fact payloads.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..excluded_people import excluded_participants
from ..models import (
    Conversation,
    Corpus,
    CorpusVisibilityPolicy,
    Message,
    MessageRevision,
    PersonProfileSettings,
    PortraitTrial,
    ProfilePeerFactClaim,
    ProfileSelfFactClaim,
    SnapshotMessageRevision,
    new_id,
    now_utc,
)
from ..person_rules.harmless import is_harmless
from ..shared_rules.morphology import get_morph_analyzer
from .fact_extract import DOMAINS, PROVENANCE_PEER, PROVENANCE_SELF
from .fact_reconcile import latest_reviews, reviewed_claim_payload

_TOKEN = re.compile(r"[0-9A-Za-zА-Яа-яЁё]+", re.UNICODE)
DEFAULT_READ_STATES = frozenset({"shown", "confirmed"})

DEFAULT_DOMAINS_VISIBLE: dict[str, bool] = {domain: True for domain in DOMAINS}
PUBLIC_SAFE_HIDDEN = frozenset({"health", "substance", "relation", "faith", "politics"})


class VisibilityError(ValueError):
    """Invalid visibility-policy update."""


def _require_corpus(session: Session, corpus_id: str) -> Corpus:
    corpus = session.get(Corpus, corpus_id)
    if corpus is None:
        raise LookupError("corpus_not_found")
    return corpus


def default_policy_values() -> dict[str, Any]:
    return {
        "domains_visible": dict(DEFAULT_DOMAINS_VISIBLE),
        "public_safe_view": False,
        "hours_visible": True,
        "local_schema_extract": False,
    }


def get_visibility_policy(session: Session, corpus_id: str) -> dict[str, Any]:
    _require_corpus(session, corpus_id)
    row = session.execute(
        select(CorpusVisibilityPolicy).where(CorpusVisibilityPolicy.corpus_id == corpus_id)
    ).scalar_one_or_none()
    if row is None:
        values = default_policy_values()
        values["corpus_id"] = corpus_id
        values["updated_at"] = None
        return values
    domains = dict(DEFAULT_DOMAINS_VISIBLE)
    stored = row.domains_visible or {}
    if isinstance(stored, dict):
        for key in DOMAINS:
            if key in stored:
                domains[key] = bool(stored[key])
    return {
        "corpus_id": corpus_id,
        "domains_visible": domains,
        "public_safe_view": bool(row.public_safe_view),
        "hours_visible": bool(row.hours_visible),
        "local_schema_extract": bool(row.local_schema_extract),
        "updated_at": row.updated_at,
    }


def update_visibility_policy(
    session: Session,
    corpus_id: str,
    *,
    domains_visible: dict[str, bool] | None = None,
    public_safe_view: bool | None = None,
    hours_visible: bool | None = None,
    local_schema_extract: bool | None = None,
    updated_at: datetime | None = None,
) -> dict[str, Any]:
    _require_corpus(session, corpus_id)
    if domains_visible is not None:
        missing = [key for key in DOMAINS if key not in domains_visible]
        extra = [key for key in domains_visible if key not in DOMAINS]
        if missing or extra:
            raise VisibilityError("domains_visible_requires_nine_keys")
        if any(not isinstance(domains_visible[key], bool) for key in DOMAINS):
            raise VisibilityError("domains_visible_must_be_bool")
    for flag, name in (
        (public_safe_view, "public_safe_view"),
        (hours_visible, "hours_visible"),
        (local_schema_extract, "local_schema_extract"),
    ):
        if flag is not None and not isinstance(flag, bool):
            raise VisibilityError(f"{name}_must_be_bool")

    row = session.execute(
        select(CorpusVisibilityPolicy).where(CorpusVisibilityPolicy.corpus_id == corpus_id)
    ).scalar_one_or_none()
    current = get_visibility_policy(session, corpus_id)
    domains = (
        {key: bool(domains_visible[key]) for key in DOMAINS}
        if domains_visible is not None
        else dict(current["domains_visible"])
    )
    stamp = updated_at or now_utc()
    if row is None:
        row = CorpusVisibilityPolicy(
            id=new_id(),
            corpus_id=corpus_id,
            domains_visible=domains,
            public_safe_view=(
                bool(public_safe_view)
                if public_safe_view is not None
                else bool(current["public_safe_view"])
            ),
            hours_visible=(
                bool(hours_visible) if hours_visible is not None else bool(current["hours_visible"])
            ),
            local_schema_extract=(
                bool(local_schema_extract)
                if local_schema_extract is not None
                else bool(current["local_schema_extract"])
            ),
            updated_at=stamp,
        )
        session.add(row)
    else:
        row.domains_visible = domains
        if public_safe_view is not None:
            row.public_safe_view = public_safe_view
        if hours_visible is not None:
            row.hours_visible = hours_visible
        if local_schema_extract is not None:
            row.local_schema_extract = local_schema_extract
        row.updated_at = stamp
    session.flush()
    return get_visibility_policy(session, corpus_id)


def _profile_off(session: Session, corpus_id: str, participant_id: str) -> bool:
    row = session.execute(
        select(PersonProfileSettings).where(
            PersonProfileSettings.corpus_id == corpus_id,
            PersonProfileSettings.participant_id == participant_id,
        )
    ).scalar_one_or_none()
    return bool(row is not None and row.profile_off)


def _reserved(session: Session, corpus_id: str, snapshot_id: str, participant_id: str) -> bool:
    row = session.execute(
        select(PortraitTrial.id).where(
            PortraitTrial.corpus_id == corpus_id,
            PortraitTrial.snapshot_id == snapshot_id,
            PortraitTrial.participant_id == participant_id,
            PortraitTrial.state == "reserved",
        )
    ).first()
    return row is not None


def hidden_person_ids(
    session: Session, corpus_id: str, snapshot_id: str | None = None
) -> frozenset[str]:
    """excluded_participants ∪ profile_off ∪ reserved (snapshot-scoped when given)."""
    hidden = set(excluded_participants(session, corpus_id))
    hidden.update(
        session.scalars(
            select(PersonProfileSettings.participant_id).where(
                PersonProfileSettings.corpus_id == corpus_id,
                PersonProfileSettings.profile_off.is_(True),
            )
        )
    )
    reserved_query = select(PortraitTrial.participant_id).where(
        PortraitTrial.corpus_id == corpus_id,
        PortraitTrial.state == "reserved",
    )
    if snapshot_id is not None:
        reserved_query = reserved_query.where(PortraitTrial.snapshot_id == snapshot_id)
    hidden.update(session.scalars(reserved_query))
    return frozenset(hidden)


def _morph():
    return get_morph_analyzer()


def _lemmas(text: str) -> str:
    normalized = unicodedata.normalize("NFC", text or "")
    lemmas: list[str] = []
    analyzer = _morph()
    for match in _TOKEN.finditer(normalized):
        token = match.group(0)
        parsed = analyzer.parse(token)
        lemmas.append(parsed[0].normal_form if parsed else token)
    return " ".join(lemmas)


def _span_text(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    claim: ProfileSelfFactClaim | ProfilePeerFactClaim,
) -> str:
    revision = session.execute(
        select(MessageRevision)
        .join(Message, Message.id == MessageRevision.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(
            SnapshotMessageRevision,
            (SnapshotMessageRevision.revision_id == MessageRevision.id)
            & (SnapshotMessageRevision.message_id == Message.id),
        )
        .where(
            MessageRevision.id == claim.revision_id,
            Message.id == claim.message_id,
            Conversation.corpus_id == corpus_id,
            SnapshotMessageRevision.snapshot_id == snapshot_id,
        )
    ).scalar_one_or_none()
    if revision is None:
        return claim.thing_norm
    text = unicodedata.normalize("NFC", revision.text or "")
    start = max(0, claim.span_start)
    end = min(len(text), claim.span_end)
    if start >= end:
        return claim.thing_norm
    return text[start:end]


def _public_span_harmless(span: str, thing_norm: str) -> bool:
    blob = f"{span} {thing_norm}"
    if not is_harmless(span) or not is_harmless(thing_norm) or not is_harmless(blob):
        return False
    return is_harmless(_lemmas(span)) and is_harmless(_lemmas(thing_norm))


def domain_visible(policy: dict[str, Any], domain: str) -> bool:
    if policy.get("public_safe_view") and domain in PUBLIC_SAFE_HIDDEN:
        return False
    domains = policy.get("domains_visible") or DEFAULT_DOMAINS_VISIBLE
    return bool(domains.get(domain, True))


def filter_claims_for_read(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    participant_id: str,
    *,
    provenance: str,
    run_id: str | None = None,
    include_queued: bool = False,
) -> dict[str, Any]:
    if provenance not in {PROVENANCE_SELF, PROVENANCE_PEER}:
        raise VisibilityError("provenance_required")
    if _profile_off(session, corpus_id, participant_id):
        return {
            "participant_id": participant_id,
            "provenance": provenance,
            "profile_off": True,
            "reason": "profile_off",
            "items": [],
        }
    if participant_id in excluded_participants(session, corpus_id):
        return {
            "participant_id": participant_id,
            "provenance": provenance,
            "profile_off": False,
            "reason": "excluded",
            "items": [],
        }
    if _reserved(session, corpus_id, snapshot_id, participant_id):
        return {
            "participant_id": participant_id,
            "provenance": provenance,
            "profile_off": False,
            "reason": "reserved",
            "items": [],
        }
    policy = get_visibility_policy(session, corpus_id)
    reviews = latest_reviews(session, corpus_id, snapshot_id)
    if provenance == PROVENANCE_SELF:
        query = select(ProfileSelfFactClaim).where(
            ProfileSelfFactClaim.corpus_id == corpus_id,
            ProfileSelfFactClaim.snapshot_id == snapshot_id,
            ProfileSelfFactClaim.target_id == participant_id,
        )
        table = "self"
        model_rows = list(session.scalars(query))
    else:
        query = select(ProfilePeerFactClaim).where(
            ProfilePeerFactClaim.corpus_id == corpus_id,
            ProfilePeerFactClaim.snapshot_id == snapshot_id,
            ProfilePeerFactClaim.target_id == participant_id,
        )
        table = "peer"
        model_rows = list(session.scalars(query))
    if run_id is not None:
        model_rows = [row for row in model_rows if row.run_id == run_id]

    items: list[dict[str, Any]] = []
    for row in model_rows:
        if not domain_visible(policy, row.domain):
            continue
        payload = reviewed_claim_payload(
            row, provenance=provenance, review=reviews.get((table, row.id))
        )
        state = payload["state"]
        if state in {"rejected", "expired", "vetoed_play"}:
            continue
        if state not in DEFAULT_READ_STATES and not (include_queued and state == "queued"):
            continue
        if policy.get("public_safe_view"):
            span = _span_text(session, corpus_id, snapshot_id, row)
            if not _public_span_harmless(span, row.thing_norm):
                continue
        items.append(payload)
    items.sort(key=lambda item: (item["domain"], item["slot"], item["id"]))
    return {
        "participant_id": participant_id,
        "provenance": provenance,
        "profile_off": False,
        "reason": None,
        "public_safe_view": bool(policy.get("public_safe_view")),
        "hours_visible": bool(policy.get("hours_visible")),
        "items": items,
    }


__all__ = [
    "DEFAULT_DOMAINS_VISIBLE",
    "PUBLIC_SAFE_HIDDEN",
    "VisibilityError",
    "domain_visible",
    "filter_claims_for_read",
    "get_visibility_policy",
    "hidden_person_ids",
    "update_visibility_policy",
]
