"""Optional loopback-only schema fact extraction (PLAN §3.8).

Default off. Runs only when the corpus visibility policy opts in and a literal
loopback ``model_gateway`` adapter is configured. Every candidate must slice
snapshot-pinned own-text. Candidates persist as ``queued`` and never auto-show.
"""

from __future__ import annotations

import json
import os
from typing import Any
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..excluded_people import excluded_participants
from ..models import (
    Conversation,
    Message,
    MessageRevision,
    Participant,
    PersonProfileSettings,
    PortraitTrial,
    ProfileFactRun,
    ProfilePeerFactClaim,
    ProfileSelfFactClaim,
    SnapshotMessageRevision,
    new_id,
)
from ..shared_rules.own_words import own_text
from ..text import text_hash
from .fact_extract import DOMAINS, RULES_VERSION, nfc
from .scan import scan_snapshot
from .visibility import domain_visible, get_visibility_policy

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1"})
QUEUED_DOMAINS = frozenset({"health", "substance", "relation", "faith", "politics"})
SCHEMA_RULE = "schema_extract"
DEFAULT_TIMEOUT = 8.0


class SchemaExtractError(ValueError):
    """Invalid schema-extract configuration or candidate."""


def assert_loopback_url(url: str) -> str:
    parsed = urlparse((url or "").strip())
    if parsed.scheme != "http" or parsed.hostname not in LOOPBACK_HOSTS:
        raise SchemaExtractError("non_loopback_model_url")
    if parsed.username or parsed.password:
        raise SchemaExtractError("credentials_forbidden")
    return url.strip()


def configured_loopback_endpoint() -> tuple[str, str] | None:
    raw = (
        os.environ.get("HETAIRA_LOCAL_MODEL_URL")
        or os.environ.get("HETAIRA_LOOPBACK_MODEL_URL")
        or ""
    ).strip()
    if not raw:
        return None
    assert_loopback_url(raw)
    model = (
        os.environ.get("HETAIRA_LOCAL_MODEL_NAME")
        or os.environ.get("HETAIRA_LOOPBACK_MODEL_NAME")
        or "local"
    ).strip() or "local"
    return raw, model


def loopback_adapter_from_config() -> Any | None:
    try:
        configured = configured_loopback_endpoint()
    except SchemaExtractError:
        return None
    if configured is None:
        return None
    base_url, model = configured
    from ..model_gateway import LocalOpenAICompatibleAdapter

    adapter = LocalOpenAICompatibleAdapter(base_url=base_url, model=model)
    return _SchemaLoopbackAdapter(adapter)


class _SchemaLoopbackAdapter:
    def __init__(self, inner: Any) -> None:
        self.base_url = getattr(inner, "base_url", "")
        self.model = getattr(inner, "model", "local")
        self.is_local = True
        self._inner = inner

    def propose_schema_facts(self, payload: dict[str, Any]) -> Any:
        propose = getattr(self._inner, "propose_schema_facts", None)
        if callable(propose):
            return propose(payload)
        return _loopback_json(
            self.base_url,
            self.model,
            {
                "task": "schema_extract",
                "instruction": (
                    "Return JSON {candidates:[{message_id,revision_id,span_start,"
                    "span_end,domain,slot,thing_norm,provenance,target_id?}]} "
                    "using only the supplied snapshot-pinned spans."
                ),
                "payload": payload,
            },
        )

    def generate_portrait(self, payload: dict[str, Any]) -> Any:
        generate = getattr(self._inner, "generate_portrait", None)
        if callable(generate):
            return generate(payload)
        return _loopback_json(
            self.base_url,
            self.model,
            {
                "task": "narrative_portrait",
                "instruction": (
                    "Return JSON sentences with finding_id, message_id, "
                    "revision_id, span_start, span_end, text."
                ),
                "payload": payload,
            },
        )


def portrait_loopback_adapter() -> Any | None:
    adapter = loopback_adapter_from_config()
    return adapter


def _loopback_json(base_url: str, model: str, body: dict[str, Any]) -> Any:
    endpoint = assert_loopback_url(base_url).rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        if endpoint.endswith("/v1"):
            endpoint = f"{endpoint}/chat/completions"
        else:
            endpoint = f"{endpoint}/v1/chat/completions"
    request = Request(
        endpoint,
        data=json.dumps(
            {
                "model": model,
                "temperature": 0,
                "messages": [
                    {
                        "role": "user",
                        "content": json.dumps(body, ensure_ascii=False),
                    }
                ],
            },
            ensure_ascii=False,
        ).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=DEFAULT_TIMEOUT) as response:  # noqa: S310
            raw = json.loads(response.read().decode("utf-8"))
    except (URLError, TimeoutError, json.JSONDecodeError, OSError) as error:
        raise SchemaExtractError("loopback_unavailable") from error
    choices = raw.get("choices") if isinstance(raw, dict) else None
    if not isinstance(choices, list) or not choices:
        raise SchemaExtractError("loopback_unavailable")
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, dict):
        return content
    if not isinstance(content, str) or not content.strip():
        raise SchemaExtractError("loopback_unavailable")
    try:
        return json.loads(content)
    except json.JSONDecodeError as error:
        raise SchemaExtractError("loopback_unavailable") from error


def _profile_off_ids(session: Session, corpus_id: str) -> set[str]:
    rows = session.execute(
        select(PersonProfileSettings.participant_id).where(
            PersonProfileSettings.corpus_id == corpus_id,
            PersonProfileSettings.profile_off.is_(True),
        )
    ).all()
    return {row[0] for row in rows}


def _reserved_ids(session: Session, corpus_id: str, snapshot_id: str) -> set[str]:
    rows = session.execute(
        select(PortraitTrial.participant_id).where(
            PortraitTrial.corpus_id == corpus_id,
            PortraitTrial.snapshot_id == snapshot_id,
            PortraitTrial.state == "reserved",
        )
    ).all()
    return {row[0] for row in rows}


def _pinned_revision(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    message_id: str,
    revision_id: str,
) -> tuple[Message, MessageRevision] | None:
    row = session.execute(
        select(Message, MessageRevision)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(
            SnapshotMessageRevision,
            (SnapshotMessageRevision.message_id == Message.id)
            & (SnapshotMessageRevision.snapshot_id == snapshot_id),
        )
        .join(
            MessageRevision,
            (MessageRevision.id == SnapshotMessageRevision.revision_id)
            & (MessageRevision.message_id == Message.id),
        )
        .where(
            Message.id == message_id,
            MessageRevision.id == revision_id,
            Conversation.corpus_id == corpus_id,
            SnapshotMessageRevision.snapshot_id == snapshot_id,
        )
    ).first()
    if row is None:
        return None
    return row[0], row[1]


def verify_candidate_span(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    message_id: str,
    revision_id: str,
    span_start: int,
    span_end: int,
    own: str,
) -> str | None:
    pinned = _pinned_revision(session, corpus_id, snapshot_id, message_id, revision_id)
    if pinned is None:
        return None
    _message, revision = pinned
    text = nfc(revision.text or "")
    if span_start < 0 or span_end > len(text) or span_start >= span_end:
        return None
    snippet = text[span_start:span_end]
    if not snippet.strip():
        return None
    grounded = nfc(own or "")
    if snippet not in grounded and nfc(snippet) not in grounded:
        return None
    return snippet


def _parse_candidates(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return []
    if isinstance(raw, dict):
        raw = raw.get("candidates") or raw.get("items") or []
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def _latest_fact_run(session: Session, corpus_id: str, snapshot_id: str) -> ProfileFactRun | None:
    return session.scalar(
        select(ProfileFactRun)
        .where(
            ProfileFactRun.corpus_id == corpus_id,
            ProfileFactRun.snapshot_id == snapshot_id,
        )
        .order_by(ProfileFactRun.created_at.desc(), ProfileFactRun.id.desc())
    )


def run_schema_extract(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    adapter: Any | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    policy = get_visibility_policy(session, corpus_id)
    if not bool(policy.get("local_schema_extract")):
        return {
            "ran": False,
            "reason": "default_off",
            "queued": 0,
            "rejected": 0,
        }
    if adapter is None:
        try:
            configured_loopback_endpoint()
        except SchemaExtractError:
            return {
                "ran": False,
                "reason": "non_loopback_rejected",
                "queued": 0,
                "rejected": 0,
            }
    resolved = adapter if adapter is not None else loopback_adapter_from_config()
    if resolved is None:
        return {
            "ran": False,
            "reason": "loopback_unconfigured",
            "queued": 0,
            "rejected": 0,
        }
    base_url = getattr(resolved, "base_url", None) or getattr(resolved, "url", None)
    try:
        if isinstance(base_url, str):
            assert_loopback_url(base_url)
        else:
            raise SchemaExtractError("non_loopback_model_url")
    except SchemaExtractError:
        return {
            "ran": False,
            "reason": "non_loopback_rejected",
            "queued": 0,
            "rejected": 0,
        }

    scan = scan_snapshot(session, corpus_id, snapshot_id)
    hidden = set(excluded_participants(session, corpus_id))
    hidden.update(_profile_off_ids(session, corpus_id))
    hidden.update(_reserved_ids(session, corpus_id, snapshot_id))
    own_by_message: dict[str, str] = {}
    sender_by_message: dict[str, str] = {}
    prompt_rows: list[dict[str, Any]] = []
    for row in scan.rows:
        if row.sender_id is None or row.sender_id in hidden:
            continue
        spans = row.spans if row.spans_of == text_hash(row.text or "") else ()
        own = nfc(
            own_text(
                row.text or "",
                forwarded=row.is_forwarded,
                spans=spans if isinstance(spans, list) else (),
            )
        )
        if not own:
            continue
        own_by_message[row.message_id] = own
        sender_by_message[row.message_id] = row.sender_id
        prompt_rows.append(
            {
                "message_id": row.message_id,
                "revision_id": row.revision_id,
                "speaker_id": row.sender_id,
                "own_text": own,
            }
        )

    try:
        propose = getattr(resolved, "propose_schema_facts", None)
        raw = propose({"messages": prompt_rows}) if callable(propose) else None
    except Exception:
        return {
            "ran": False,
            "reason": "loopback_unavailable",
            "queued": 0,
            "rejected": 0,
        }

    fact_run = None
    if run_id:
        fact_run = session.get(ProfileFactRun, run_id)
        if (
            fact_run is None
            or fact_run.corpus_id != corpus_id
            or fact_run.snapshot_id != snapshot_id
        ):
            raise SchemaExtractError("fact_run_not_found")
    else:
        fact_run = _latest_fact_run(session, corpus_id, snapshot_id)
    if fact_run is None:
        return {
            "ran": False,
            "reason": "fact_run_missing",
            "queued": 0,
            "rejected": 0,
        }

    queued = 0
    rejected = 0
    for item in _parse_candidates(raw):
        try:
            message_id = str(item.get("message_id") or "")
            revision_id = str(item.get("revision_id") or "")
            span_start = int(item.get("span_start"))
            span_end = int(item.get("span_end"))
            domain = str(item.get("domain") or "")
            slot = str(item.get("slot") or "schema")[:40]
            thing_norm = nfc(str(item.get("thing_norm") or slot)).casefold()[:240]
            provenance = str(item.get("provenance") or "self_disclosed")
        except (TypeError, ValueError):
            rejected += 1
            continue
        if domain not in DOMAINS or not domain_visible(policy, domain):
            rejected += 1
            continue
        speaker_id = sender_by_message.get(message_id)
        if speaker_id is None or speaker_id in hidden:
            rejected += 1
            continue
        snippet = verify_candidate_span(
            session,
            corpus_id,
            snapshot_id,
            message_id=message_id,
            revision_id=revision_id,
            span_start=span_start,
            span_end=span_end,
            own=own_by_message.get(message_id, ""),
        )
        if snippet is None:
            rejected += 1
            continue
        target_id = str(item.get("target_id") or speaker_id)
        target = session.get(Participant, target_id)
        if target is None or target.corpus_id != corpus_id or target_id in hidden:
            rejected += 1
            continue
        if provenance == "peer_attributed":
            if target_id == speaker_id:
                rejected += 1
                continue
            session.add(
                ProfilePeerFactClaim(
                    id=new_id(),
                    corpus_id=corpus_id,
                    run_id=fact_run.id,
                    snapshot_id=snapshot_id,
                    speaker_id=speaker_id,
                    target_id=target_id,
                    message_id=message_id,
                    revision_id=revision_id,
                    span_start=span_start,
                    span_end=span_end,
                    resolution_method=SCHEMA_RULE[:24],
                    resolution_confidence=0.0,
                    audience="about_absent",
                    domain=domain,
                    slot=slot,
                    thing_norm=thing_norm or snippet.casefold()[:240],
                    modality="literal_assertion",
                    polarity="asserted",
                    speech_act="assertion",
                    observed_at=fact_run.created_at,
                    state="queued",
                    rule=SCHEMA_RULE,
                    rules_version=RULES_VERSION,
                )
            )
        else:
            session.add(
                ProfileSelfFactClaim(
                    id=new_id(),
                    corpus_id=corpus_id,
                    run_id=fact_run.id,
                    snapshot_id=snapshot_id,
                    speaker_id=speaker_id,
                    target_id=speaker_id,
                    message_id=message_id,
                    revision_id=revision_id,
                    span_start=span_start,
                    span_end=span_end,
                    domain=domain,
                    slot=slot,
                    thing_norm=thing_norm or snippet.casefold()[:240],
                    modality="literal_assertion",
                    polarity="asserted",
                    speech_act="assertion",
                    observed_at=fact_run.created_at,
                    state="queued",
                    rule=SCHEMA_RULE,
                    rules_version=RULES_VERSION,
                )
            )
        queued += 1
    session.flush()
    return {
        "ran": True,
        "reason": None,
        "queued": queued,
        "rejected": rejected,
        "queued_sensitive_domains": sorted(QUEUED_DOMAINS),
    }


__all__ = [
    "SchemaExtractError",
    "assert_loopback_url",
    "configured_loopback_endpoint",
    "loopback_adapter_from_config",
    "portrait_loopback_adapter",
    "run_schema_extract",
    "verify_candidate_span",
]
