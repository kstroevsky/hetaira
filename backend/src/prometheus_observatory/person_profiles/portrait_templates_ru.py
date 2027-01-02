"""F-6 grounded Russian narrative portraits.

Default path fills the frozen 40 templates. Every emitted sentence carries
immutable MessageRevision span citations. Optional local-LLM mode runs only
when ``local_portrait_llm`` is true and a loopback model answers; a
sentence-level verifier drops any uncited sentence and falls back to templates.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..epistemic.barnum import (
    BARNUM_SPECIFICITY_THRESHOLD,
    barnum_specificity,
)
from ..excluded_people import excluded_participants
from ..models import (
    Conversation,
    CorpusSnapshot,
    Message,
    MessageRevision,
    Participant,
    PersonFinding,
    PersonProfileSettings,
    PortraitTrial,
    ProfileCommunityAttribute,
    PsychDensityParam,
    SnapshotMessageRevision,
)
from .scan import ArchiveScan
from .stories import F5SnapshotScan, StoriesScopeError, compute_f5_profile
from .visibility import filter_claims_for_read, get_visibility_policy

TEMPLATES: dict[str, str] = {
    "T-01": "В этом чате человек бывает активен примерно {days} дней в месяц.",
    "T-02": "Разговоры чаще начинаются с короткого вопроса.",
    "T-03": "На вопросы других людей ответы появляются регулярно.",
    "T-04": "Новичкам иногда отвечают в первые часы после их прихода.",
    "T-05": "После помощи часто звучит благодарность.",
    "T-06": "Объяснения бывают длиннее обычной реплики.",
    "T-07": "Вопросы задаются заметно чаще, чем у похожих участников.",
    "T-08": "Свои слова отличаются устойчивым набором выражений.",
    "T-09": "Шутки описываются только через знаки чата, без доли юмора.",
    "T-10": "Возражения пока не показываются: правило ещё выключено.",
    "T-11": "Темы, которые держатся дольше двух разговоров: {topics}.",
    "T-12": "В ситуации «{situation}» действие встречается чаще обычного.",
    "T-13": "С этим собеседником переписка идёт иначе, чем обычно.",
    "T-14": "Об этом человеке спрашивают несколько разных участников.",
    "T-15": "Некоторые ответы встречаются только здесь и позже повторяются другими.",
    "T-16": "Путь в чате сравнивается с людьми того же полугодия прихода.",
    "T-17": "В архиве есть собственные рассказы с датами и ссылками.",
    "T-18": "Сказано о себе: {claim}.",
    "T-19": "Сказано другими: {speaker_claim}.",
    "T-20": "Сверка: стороны расходятся, обе ссылки открываются.",
    "T-21": "В этом чате человек связывает разные группы ответами.",
    "T-22": "Связи бывают разной силы; рейтинга партнёров нет.",
    "T-23": "Положение в сети показано как путь по кварталам, не как роль.",
    "T-24": "Тема впервые появилась здесь и затем подхвачена другими.",
    "T-25": "Пересылки собраны отдельно и не считаются своими словами.",
    "T-26": "В переписке встречаются отсылки к более ранним сообщениям.",
    "T-27": "Иногда звучат напоминания о правилах чата.",
    "T-28": "Поддержка бывает информационной или эмоциональной, без общего балла.",
    "T-29": "После спора встречаются попытки починить разговор.",
    "T-30": "Часы сообщений показывают время архива, не сон.",
    "T-31": "Типичная доля действия за день: {mu}. Разброс: {sigma}.",
    "T-32": "Если–тогда: в ситуации {situation} действие встречается чаще.",
    "T-33": "В паре видны слова, не скрытые отрицательные эффекты.",
    "T-34": "Ценности считаются как упоминания, не как балл опросника.",
    "T-35": "Стиль объяснений описан по своим словам длинных реплик.",
    "T-36": "Совпадение служебных слов пары: {lsm}.",
    "T-37": "Числа пары описывают переписку, не тип привязанности.",
    "T-38": "Опросник заполнен самим человеком; показан диапазон, не тип.",
    "T-39": "Данных мало: линия не показывается.",
    "T-40": "Это наблюдение по этому архиву, не оценка человека.",
}

FORBIDDEN_PORTRAIT_WORDS = (
    "брокер",
    "broker",
    "экстраверт",
    "интроверт",
    "нейротизм",
    "токсичн",
    "experimental_lab",
    "лаборатор",
    "csd_",
    "bradley",
    "iq ",
)
PROF05_MARKERS = (
    "доля тона",
    "tone_share",
    "person_share",
    "названн",
    "heated",
    "owner reading",
)
SECTION_ORDER = (
    "place",
    "manner",
    "if_then",
    "knowledge",
    "path",
    "facts",
    "limit",
)
KIND_SECTION = {
    "habit": "place",
    "hours": "place",
    "p1_month_days": "place",
    "f3_t2_hours": "place",
    "activity": "place",
    "topic": "manner",
    "situation": "if_then",
    "if_then": "if_then",
    "pair": "manner",
    "asked_about": "knowledge",
    "contribution": "knowledge",
    "path": "path",
    "story": "path",
    "fact_self": "facts",
    "fact_peer": "facts",
    "reconcile": "facts",
    "f3": "place",
    "psych_density": "manner",
    "limit": "limit",
}
KIND_TEMPLATE = {
    "habit": "T-01",
    "hours": "T-30",
    "p1_month_days": "T-01",
    "f3_t2_hours": "T-30",
    "activity": "T-01",
    "topic": "T-11",
    "situation": "T-12",
    "if_then": "T-32",
    "pair": "T-33",
    "asked_about": "T-14",
    "contribution": "T-15",
    "path": "T-16",
    "story": "T-17",
    "fact_self": "T-18",
    "fact_peer": "T-19",
    "reconcile": "T-20",
    "f3": "T-23",
    "psych_density": "T-31",
    "limit": "T-40",
}


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text or "")


def render_template(template_id: str, values: dict[str, Any] | None = None) -> str:
    if template_id not in TEMPLATES:
        raise KeyError(template_id)
    payload = {key: "" if value is None else value for key, value in (values or {}).items()}
    text = TEMPLATES[template_id]
    try:
        rendered = text.format(**payload)
    except KeyError:
        rendered = text
        for key, value in payload.items():
            rendered = rendered.replace("{" + key + "}", str(value))
    return _nfc(rendered)


def _settings_row(
    session: Session, corpus_id: str, participant_id: str
) -> PersonProfileSettings | None:
    return session.execute(
        select(PersonProfileSettings).where(
            PersonProfileSettings.corpus_id == corpus_id,
            PersonProfileSettings.participant_id == participant_id,
        )
    ).scalar_one_or_none()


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


def _require_person(
    session: Session, corpus_id: str, snapshot_id: str, participant_id: str
) -> None:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        raise StoriesScopeError("snapshot_not_found")
    participant = session.get(Participant, participant_id)
    if participant is None or participant.corpus_id != corpus_id:
        raise StoriesScopeError("participant_not_found")


_IN_CHUNK = 5000


@dataclass(slots=True)
class _PortraitLookup:
    corpus_id: str
    snapshot_id: str
    revisions: dict[tuple[str, str], MessageRevision] = field(default_factory=dict)
    peer_findings: list[tuple[str, dict[str, Any] | None, str, str]] | None = None


def _chunked(ids: list[str], size: int = _IN_CHUNK) -> list[list[str]]:
    return [ids[index : index + size] for index in range(0, len(ids), size)]


def _pinned_revision(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    message_id: str,
    revision_id: str,
    lookup: _PortraitLookup | None = None,
) -> MessageRevision | None:
    if lookup is not None:
        cached = lookup.revisions.get((message_id, revision_id))
        if cached is not None or (message_id, revision_id) in lookup.revisions:
            return cached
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
            MessageRevision.id == revision_id,
            Message.id == message_id,
            Conversation.corpus_id == corpus_id,
            SnapshotMessageRevision.snapshot_id == snapshot_id,
        )
    ).scalar_one_or_none()
    if lookup is not None:
        lookup.revisions[(message_id, revision_id)] = revision
    return revision


def _prefetch_revisions(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    pairs: list[tuple[str, str]],
    lookup: _PortraitLookup,
) -> None:
    missing = [
        (message_id, revision_id)
        for message_id, revision_id in pairs
        if (message_id, revision_id) not in lookup.revisions
    ]
    if not missing:
        return
    revision_ids = sorted({revision_id for _message_id, revision_id in missing})
    found: dict[tuple[str, str], MessageRevision] = {}
    for chunk in _chunked(revision_ids):
        rows = session.execute(
            select(MessageRevision)
            .join(Message, Message.id == MessageRevision.message_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(
                SnapshotMessageRevision,
                (SnapshotMessageRevision.revision_id == MessageRevision.id)
                & (SnapshotMessageRevision.message_id == Message.id),
            )
            .where(
                MessageRevision.id.in_(chunk),
                Conversation.corpus_id == corpus_id,
                SnapshotMessageRevision.snapshot_id == snapshot_id,
            )
        ).scalars()
        for revision in rows:
            found[(revision.message_id, revision.id)] = revision
    for message_id, revision_id in missing:
        lookup.revisions[(message_id, revision_id)] = found.get((message_id, revision_id))


def _load_peer_findings(
    session: Session, corpus_id: str, snapshot_id: str, lookup: _PortraitLookup
) -> list[tuple[str, dict[str, Any] | None, str, str]]:
    if lookup.peer_findings is None:
        rows = session.execute(
            select(
                PersonFinding.participant_id,
                PersonFinding.payload,
                PersonFinding.kind,
                PersonFinding.subject_key,
            ).where(
                PersonFinding.corpus_id == corpus_id,
                PersonFinding.snapshot_id == snapshot_id,
                PersonFinding.state == "shown",
            )
        ).all()
        lookup.peer_findings = [
            (
                str(pid),
                payload if isinstance(payload, dict) else None,
                str(kind),
                str(subject_key or ""),
            )
            for pid, payload, kind, subject_key in rows
        ]
    return lookup.peer_findings


def citation_valid(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    citation: dict[str, Any],
    lookup: _PortraitLookup | None = None,
) -> bool:
    message_id = citation.get("message_id")
    revision_id = citation.get("revision_id")
    start = citation.get("span_start")
    end = citation.get("span_end")
    if not isinstance(message_id, str) or not isinstance(revision_id, str):
        return False
    if not isinstance(start, int) or not isinstance(end, int):
        return False
    revision = _pinned_revision(
        session, corpus_id, snapshot_id, message_id, revision_id, lookup=lookup
    )
    if revision is None:
        return False
    text = _nfc(revision.text or "")
    return not (start < 0 or end > len(text) or start >= end)


def _clean_evidence(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    evidence: list[dict[str, Any]] | None,
    lookup: _PortraitLookup | None = None,
) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
    for item in evidence or []:
        citation = {
            "message_id": item.get("message_id"),
            "revision_id": item.get("revision_id"),
            "span_start": int(item.get("span_start") or 0),
            "span_end": int(item.get("span_end") or 0),
        }
        if citation["span_end"] <= citation["span_start"]:
            revision = None
            if isinstance(citation["message_id"], str) and isinstance(
                citation["revision_id"], str
            ):
                revision = _pinned_revision(
                    session,
                    corpus_id,
                    snapshot_id,
                    citation["message_id"],
                    citation["revision_id"],
                    lookup=lookup,
                )
            if revision is None:
                continue
            text = _nfc(revision.text or "")
            citation["span_start"] = 0
            citation["span_end"] = max(1, min(len(text), 1 if text else 0))
            if citation["span_end"] <= citation["span_start"] and text:
                citation["span_end"] = len(text)
        if citation_valid(session, corpus_id, snapshot_id, citation, lookup=lookup):
            cleaned.append(citation)
    return cleaned


def _forbidden_text(text: str) -> bool:
    blob = text.casefold()
    return any(word in blob for word in FORBIDDEN_PORTRAIT_WORDS) or any(
        marker in blob for marker in PROF05_MARKERS
    )


def _sentence(
    *,
    template_id: str,
    text: str,
    finding_id: str,
    evidence: list[dict[str, Any]],
    section: str,
) -> dict[str, Any] | None:
    if not evidence or _forbidden_text(text):
        return None
    return {
        "template_id": template_id,
        "text": text,
        "finding_id": finding_id,
        "evidence": evidence,
        "section": section,
    }


def _require_f5_scope(
    f5: dict[str, Any],
    corpus_id: str,
    snapshot_id: str,
    participant_id: str,
) -> None:
    if (
        f5.get("corpus_id") != corpus_id
        or f5.get("snapshot_id") != snapshot_id
        or f5.get("participant_id") != participant_id
    ):
        raise ValueError("f5_scope_mismatch")


def collect_findings(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    participant_id: str,
    *,
    f5: dict[str, Any] | None = None,
    scan: F5SnapshotScan | ArchiveScan | None = None,
    lookup: _PortraitLookup | None = None,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    if f5 is not None:
        _require_f5_scope(f5, corpus_id, snapshot_id, participant_id)
    try:
        payload = (
            f5
            if f5 is not None
            else compute_f5_profile(
                session, corpus_id, snapshot_id, participant_id, scan=scan
            )
        )
    except StoriesScopeError:
        payload = {"findings": [], "reason": "snapshot_not_found"}
    f5 = payload
    if f5.get("reason"):
        return []
    findings.extend(f5.get("findings") or [])

    policy = get_visibility_policy(session, corpus_id)
    self_claims = filter_claims_for_read(
        session,
        corpus_id,
        snapshot_id,
        participant_id,
        provenance="self_disclosed",
    )
    peer_claims = filter_claims_for_read(
        session,
        corpus_id,
        snapshot_id,
        participant_id,
        provenance="peer_attributed",
    )
    for item in self_claims.get("items") or []:
        findings.append(
            {
                "id": f"self:{item['id']}",
                "kind": "fact_self",
                "state": "shown",
                "payload": {
                    "claim": item.get("thing_norm") or item.get("slot"),
                    "domain": item.get("domain"),
                },
                "evidence": [
                    {
                        "message_id": item.get("message_id"),
                        "revision_id": item.get("revision_id"),
                        "span_start": item.get("span_start") or 0,
                        "span_end": item.get("span_end") or 0,
                    }
                ],
            }
        )
    for item in peer_claims.get("items") or []:
        findings.append(
            {
                "id": f"peer:{item['id']}",
                "kind": "fact_peer",
                "state": "shown",
                "payload": {
                    "speaker_claim": item.get("thing_norm") or item.get("slot"),
                    "domain": item.get("domain"),
                },
                "evidence": [
                    {
                        "message_id": item.get("message_id"),
                        "revision_id": item.get("revision_id"),
                        "span_start": item.get("span_start") or 0,
                        "span_end": item.get("span_end") or 0,
                    }
                ],
            }
        )

    attrs = list(
        session.execute(
            select(ProfileCommunityAttribute).where(
                ProfileCommunityAttribute.corpus_id == corpus_id,
                ProfileCommunityAttribute.snapshot_id == snapshot_id,
                ProfileCommunityAttribute.participant_id == participant_id,
                ProfileCommunityAttribute.state == "shown",
            )
        ).scalars()
    )
    densities = list(
        session.execute(
            select(PsychDensityParam).where(
                PsychDensityParam.corpus_id == corpus_id,
                PsychDensityParam.snapshot_id == snapshot_id,
                PsychDensityParam.participant_id == participant_id,
                PsychDensityParam.state == "shown",
            )
        ).scalars()
    )
    person_rows = list(
        session.execute(
            select(PersonFinding).where(
                PersonFinding.corpus_id == corpus_id,
                PersonFinding.snapshot_id == snapshot_id,
                PersonFinding.participant_id == participant_id,
                PersonFinding.state == "shown",
            )
        ).scalars()
    )
    if lookup is not None:
        pairs: list[tuple[str, str]] = []
        for blob in (
            [attr.evidence for attr in attrs]
            + [row.evidence for row in densities]
            + [row.evidence for row in person_rows]
            + [item.get("evidence") for item in findings]
        ):
            for item in blob or []:
                if not isinstance(item, dict):
                    continue
                message_id = item.get("message_id")
                revision_id = item.get("revision_id")
                if isinstance(message_id, str) and isinstance(revision_id, str):
                    pairs.append((message_id, revision_id))
        _prefetch_revisions(session, corpus_id, snapshot_id, pairs, lookup)
    for attr in attrs:
        evidence = attr.evidence if isinstance(attr.evidence, list) else []
        cleaned = _clean_evidence(session, corpus_id, snapshot_id, evidence, lookup=lookup)
        if not cleaned:
            continue
        findings.append(
            {
                "id": f"f3:{attr.id}",
                "kind": "f3",
                "state": "shown",
                "payload": {"measure": attr.measure, "value": attr.value},
                "evidence": cleaned,
            }
        )

    for row in densities:
        if row.mu_eb is None and row.mu_raw is None:
            continue
        evidence = row.evidence if isinstance(row.evidence, list) else []
        cleaned = _clean_evidence(session, corpus_id, snapshot_id, evidence, lookup=lookup)
        if not cleaned:
            continue
        findings.append(
            {
                "id": f"psych:{row.id}",
                "kind": "psych_density",
                "state": "shown",
                "payload": {
                    "mu": round(float(row.mu_eb if row.mu_eb is not None else row.mu_raw), 3),
                    "sigma": round(float(row.sigma or 0.0), 3),
                    "family_id": row.family_id,
                },
                "evidence": cleaned,
            }
        )

    for row in person_rows:
        evidence = row.evidence if isinstance(row.evidence, list) else []
        cleaned = _clean_evidence(session, corpus_id, snapshot_id, evidence, lookup=lookup)
        if not cleaned:
            continue
        payload = dict(row.payload) if isinstance(row.payload, dict) else {}
        payload.setdefault("subject_key", row.subject_key)
        findings.append(
            {
                "id": row.id,
                "kind": row.kind,
                "subject": row.subject_key,
                "state": "shown",
                "payload": payload,
                "evidence": cleaned,
            }
        )

    hours_visible = bool(policy.get("hours_visible", True))
    if not hours_visible:
        findings = [
            item
            for item in findings
            if item.get("kind") not in {"hours", "f3_t2_hours"}
        ]
    return findings


def _values_for(finding: dict[str, Any]) -> dict[str, Any]:
    payload = finding.get("payload") or {}
    return {
        "days": payload.get("days") or payload.get("own_days") or "несколько",
        "topics": payload.get("topics") or "темы архива",
        "situation": payload.get("situation") or "ответ на вопрос",
        "claim": payload.get("claim") or "",
        "speaker_claim": payload.get("speaker_claim") or "",
        "mu": payload.get("mu") if payload.get("mu") is not None else "н/д",
        "sigma": payload.get("sigma") if payload.get("sigma") is not None else "н/д",
        "lsm": payload.get("lsm") if payload.get("lsm") is not None else "н/д",
    }


def _finding_claim_value(finding: dict[str, Any]) -> float:
    payload = finding.get("payload") if isinstance(finding.get("payload"), dict) else {}
    for key in ("value", "mu", "days", "own_days", "reliability"):
        raw = payload.get(key) if payload else None
        if raw is None:
            continue
        try:
            return float(raw)
        except (TypeError, ValueError):
            continue
    return 1.0


def _peer_finding_values(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    finding: dict[str, Any],
    lookup: _PortraitLookup | None = None,
) -> list[float]:
    kind = str(finding.get("kind") or "")
    payload = finding.get("payload") if isinstance(finding.get("payload"), dict) else {}
    subject = str(
        finding.get("subject")
        or payload.get("subject_key")
        or payload.get("family_id")
        or payload.get("measure")
        or payload.get("claim")
        or finding.get("id")
        or kind
    )
    if lookup is not None:
        rows = [
            (pid, row_payload, row_kind, subject_key)
            for pid, row_payload, row_kind, subject_key in _load_peer_findings(
                session, corpus_id, snapshot_id, lookup
            )
            if row_kind == kind
        ]
    else:
        rows = session.execute(
            select(
                PersonFinding.participant_id,
                PersonFinding.payload,
                PersonFinding.kind,
                PersonFinding.subject_key,
            ).where(
                PersonFinding.corpus_id == corpus_id,
                PersonFinding.snapshot_id == snapshot_id,
                PersonFinding.kind == kind,
                PersonFinding.state == "shown",
            )
        ).all()
    values: list[float] = []
    for _pid, row_payload, _kind, subject_key in rows:
        blob = row_payload if isinstance(row_payload, dict) else {}
        marker = str(
            subject_key
            or blob.get("subject_key")
            or blob.get("family_id")
            or blob.get("measure")
            or blob.get("claim")
            or subject
        )
        if marker != subject and kind not in {"fact_self", "fact_peer", "f3"}:
            continue
        values.append(_finding_claim_value({"payload": blob, "kind": kind, "id": subject}))
    return values


def finding_barnum_score(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    finding: dict[str, Any],
    lookup: _PortraitLookup | None = None,
) -> dict[str, Any]:
    peers = _peer_finding_values(session, corpus_id, snapshot_id, finding, lookup=lookup)
    if len(peers) < 2:
        return {
            "score": None,
            "fallback": "insufficient_peers",
            "suppress": False,
            "threshold": BARNUM_SPECIFICITY_THRESHOLD,
        }
    payload = finding.get("payload") if isinstance(finding.get("payload"), dict) else {}
    reliability = payload.get("reliability") if payload else None
    try:
        reliability_value = float(reliability) if reliability is not None else 1.0
    except (TypeError, ValueError):
        reliability_value = 1.0
    scored = barnum_specificity(
        claim_value=_finding_claim_value(finding),
        community_values=peers,
        reliability=reliability_value,
        search_ran=True,
        fit_share=0.0,
    )
    score = float(scored["score"])
    return {
        "score": score,
        "fallback": None,
        "suppress": bool(score < BARNUM_SPECIFICITY_THRESHOLD),
        "threshold": BARNUM_SPECIFICITY_THRESHOLD,
        "detail": scored,
    }


def synthesize_template_portrait(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    participant_id: str,
    findings: list[dict[str, Any]],
    *,
    stats: dict[str, Any] | None = None,
    lookup: _PortraitLookup | None = None,
) -> list[dict[str, Any]]:
    sentences: list[dict[str, Any]] = []
    suppressed_barnum_count = 0
    ordered = sorted(
        [item for item in findings if item.get("state") == "shown"],
        key=lambda item: (
            SECTION_ORDER.index(KIND_SECTION.get(str(item.get("kind")), "manner"))
            if KIND_SECTION.get(str(item.get("kind")), "manner") in SECTION_ORDER
            else 9,
            str(item.get("id") or ""),
        ),
    )
    for finding in ordered:
        kind = str(finding.get("kind") or "")
        template_id = str(finding.get("template_id") or KIND_TEMPLATE.get(kind) or "")
        if template_id not in TEMPLATES:
            continue
        barnum = finding_barnum_score(
            session, corpus_id, snapshot_id, finding, lookup=lookup
        )
        if barnum.get("suppress"):
            suppressed_barnum_count += 1
            continue
        evidence = _clean_evidence(
            session, corpus_id, snapshot_id, finding.get("evidence") or [], lookup=lookup
        )
        if not evidence:
            continue
        text = render_template(template_id, _values_for(finding))
        sentence = _sentence(
            template_id=template_id,
            text=text,
            finding_id=str(finding.get("id") or template_id),
            evidence=evidence,
            section=KIND_SECTION.get(kind, "manner"),
        )
        if sentence is not None:
            sentences.append(sentence)
        if len(sentences) >= 11:
            break
    if stats is not None:
        stats["suppressed_barnum_count"] = suppressed_barnum_count
    if sentences:
        limit = _sentence(
            template_id="T-40",
            text=render_template("T-40"),
            finding_id=str(sentences[0]["finding_id"]),
            evidence=list(sentences[0]["evidence"]),
            section="limit",
        )
        if limit is not None:
            sentences.append(limit)
    return sentences[:12]


def loopback_adapter_allowed(adapter: Any) -> bool:
    if adapter is None:
        return False
    base_url = getattr(adapter, "base_url", None) or getattr(adapter, "url", None)
    if not isinstance(base_url, str) or not base_url.strip():
        return False
    parsed = urlparse(base_url.strip())
    host = parsed.hostname
    return parsed.scheme == "http" and host in {"127.0.0.1", "::1"}


def _citation_tuple(citation: dict[str, Any]) -> tuple[Any, Any, Any, Any]:
    return (
        citation.get("message_id"),
        citation.get("revision_id"),
        citation.get("span_start"),
        citation.get("span_end"),
    )


def _finding_span_set(finding: dict[str, Any]) -> set[tuple[Any, Any, Any, Any]]:
    allowed: set[tuple[Any, Any, Any, Any]] = set()
    for item in finding.get("evidence") or []:
        if isinstance(item, dict):
            allowed.add(_citation_tuple(item))
    return allowed


_TOKEN = re.compile(r"\w+", re.UNICODE)
_POLARITY_TOKENS = frozenset({"не", "ни", "нет", "без", "лишь", "всегда", "никогда"})


def _content_tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    for token in _TOKEN.findall(_nfc(text)):
        folded = token.casefold()
        if len(folded) > 2 or folded in _POLARITY_TOKENS:
            tokens.add(folded)
    return tokens


def _polarity_tokens(text: str) -> tuple[str, ...]:
    return tuple(
        token.casefold()
        for token in _TOKEN.findall(_nfc(text))
        if token.casefold() in _POLARITY_TOKENS
    )


def _allowed_template_text(finding: dict[str, Any]) -> str:
    kind = str(finding.get("kind") or "")
    template_id = str(finding.get("template_id") or KIND_TEMPLATE.get(kind) or "")
    if template_id not in TEMPLATES:
        return ""
    return render_template(template_id, _values_for(finding))


def _allowed_sentence_tokens(finding: dict[str, Any]) -> set[str]:
    kind = str(finding.get("kind") or "")
    template_id = str(finding.get("template_id") or KIND_TEMPLATE.get(kind) or "")
    allowed = _content_tokens(TEMPLATES.get(template_id, ""))
    allowed.update(_content_tokens(_allowed_template_text(finding)))
    payload = finding.get("payload") or {}
    if isinstance(payload, dict):
        for value in payload.values():
            if isinstance(value, (str, int, float)):
                allowed.update(_content_tokens(str(value)))
    return allowed


def _sentence_adds_unsupported_claims(text: str, finding: dict[str, Any]) -> bool:
    extra = _content_tokens(text) - _allowed_sentence_tokens(finding)
    if extra:
        return True
    return _polarity_tokens(text) != _polarity_tokens(_allowed_template_text(finding))


def verify_llm_sentences(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    findings: list[dict[str, Any]],
    sentences: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    shown = {str(item.get("id")): item for item in findings if item.get("state") == "shown"}
    kept: list[dict[str, Any]] = []
    self_seen = False
    peer_seen = False
    for raw in sentences:
        finding_id = str(raw.get("finding_id") or "")
        finding = shown.get(finding_id)
        if finding is None:
            continue
        finding = {
            **finding,
            "evidence": _clean_evidence(
                session, corpus_id, snapshot_id, finding.get("evidence") or []
            ),
        }
        citation = {
            "message_id": raw.get("message_id"),
            "revision_id": raw.get("revision_id"),
            "span_start": raw.get("span_start"),
            "span_end": raw.get("span_end"),
        }
        if not citation_valid(session, corpus_id, snapshot_id, citation):
            continue
        if _citation_tuple(citation) not in _finding_span_set(finding):
            continue
        text = _nfc(str(raw.get("text") or ""))
        if not text or _forbidden_text(text):
            continue
        if _sentence_adds_unsupported_claims(text, finding):
            continue
        kind = str(finding.get("kind") or "")
        if kind == "fact_self":
            self_seen = True
        if kind == "fact_peer":
            peer_seen = True
        folded = text.casefold()
        if self_seen and peer_seen and "о себе" in folded and "другими" in folded:
            # Fused truth sentence is rejected.
            continue
        kept.append(
            {
                "template_id": raw.get("template_id") or KIND_TEMPLATE.get(kind, "T-40"),
                "text": text,
                "finding_id": finding_id,
                "evidence": [citation],
                "section": KIND_SECTION.get(kind, "manner"),
            }
        )
    return kept


def _parse_llm_payload(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            return []
    if isinstance(payload, dict):
        payload = payload.get("sentences") or payload.get("items") or []
    if not isinstance(payload, list):
        return []
    return [item for item in payload if isinstance(item, dict)]


def synthesize_narrative_portrait(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    participant_id: str,
    *,
    findings: list[dict[str, Any]] | None = None,
    llm_adapter: Any = None,
    f5: dict[str, Any] | None = None,
    scan: F5SnapshotScan | ArchiveScan | None = None,
) -> dict[str, Any]:
    if f5 is not None:
        _require_f5_scope(f5, corpus_id, snapshot_id, participant_id)
    _require_person(session, corpus_id, snapshot_id, participant_id)
    settings = _settings_row(session, corpus_id, participant_id)
    profile_off = bool(settings is not None and settings.profile_off)
    local_llm = bool(settings is not None and settings.local_portrait_llm)
    if profile_off:
        return {
            "participant_id": participant_id,
            "mode": "suppressed",
            "reason": "profile_off",
            "local_portrait_llm": local_llm,
            "sentences": [],
            "suppressed_barnum_count": 0,
        }
    if participant_id in excluded_participants(session, corpus_id):
        return {
            "participant_id": participant_id,
            "mode": "suppressed",
            "reason": "excluded",
            "local_portrait_llm": local_llm,
            "sentences": [],
            "suppressed_barnum_count": 0,
        }
    if _reserved(session, corpus_id, snapshot_id, participant_id):
        return {
            "participant_id": participant_id,
            "mode": "suppressed",
            "reason": "reserved",
            "local_portrait_llm": local_llm,
            "sentences": [],
            "suppressed_barnum_count": 0,
        }

    lookup = _PortraitLookup(corpus_id=corpus_id, snapshot_id=snapshot_id)
    resolved_findings = findings if findings is not None else collect_findings(
        session,
        corpus_id,
        snapshot_id,
        participant_id,
        f5=f5,
        scan=scan,
        lookup=lookup,
    )
    citation_pairs: list[tuple[str, str]] = []
    for finding in resolved_findings:
        for item in finding.get("evidence") or []:
            if not isinstance(item, dict):
                continue
            message_id = item.get("message_id")
            revision_id = item.get("revision_id")
            if isinstance(message_id, str) and isinstance(revision_id, str):
                citation_pairs.append((message_id, revision_id))
    _prefetch_revisions(session, corpus_id, snapshot_id, citation_pairs, lookup)
    _load_peer_findings(session, corpus_id, snapshot_id, lookup)
    barnum_stats: dict[str, Any] = {"suppressed_barnum_count": 0}
    template_sentences = synthesize_template_portrait(
        session,
        corpus_id,
        snapshot_id,
        participant_id,
        resolved_findings,
        stats=barnum_stats,
        lookup=lookup,
    )
    mode = "templates"
    sentences = template_sentences

    if local_llm and loopback_adapter_allowed(llm_adapter):
        try:
            raw = llm_adapter.generate_portrait(
                {
                    "finding_ids": [item.get("id") for item in resolved_findings],
                    "templates": TEMPLATES,
                    "findings": [
                        {
                            "id": item.get("id"),
                            "kind": item.get("kind"),
                            "payload": item.get("payload"),
                            "evidence": item.get("evidence"),
                        }
                        for item in resolved_findings
                    ],
                }
            )
            verified = verify_llm_sentences(
                session,
                corpus_id,
                snapshot_id,
                resolved_findings,
                _parse_llm_payload(raw),
            )
            if len(verified) >= 3:
                limit_evidence = verified[0]["evidence"]
                if not any(item["template_id"] == "T-40" for item in verified):
                    verified.append(
                        {
                            "template_id": "T-40",
                            "text": render_template("T-40"),
                            "finding_id": verified[0]["finding_id"],
                            "evidence": limit_evidence,
                            "section": "limit",
                        }
                    )
                sentences = verified[:12]
                mode = "local_llm"
            else:
                mode = "templates"
                sentences = template_sentences
        except Exception:
            mode = "templates"
            sentences = template_sentences
    elif local_llm:
        mode = "templates"

    for sentence in sentences:
        if not sentence.get("evidence"):
            sentences = template_sentences
            mode = "templates"
            break
        for citation in sentence["evidence"]:
            if not citation_valid(session, corpus_id, snapshot_id, citation, lookup=lookup):
                sentences = template_sentences
                mode = "templates"
                break

    shown = 3 <= len(sentences) <= 12
    return {
        "participant_id": participant_id,
        "mode": mode,
        "reason": None if shown else "little_data",
        "state": "shown" if shown else "little_data",
        "local_portrait_llm": local_llm,
        "template_count": len(TEMPLATES),
        "sentences": sentences,
        "lab_in_narrative_portraits": False,
        "suppressed_barnum_count": int(barnum_stats.get("suppressed_barnum_count") or 0),
    }


__all__ = [
    "FORBIDDEN_PORTRAIT_WORDS",
    "TEMPLATES",
    "citation_valid",
    "collect_findings",
    "finding_barnum_score",
    "loopback_adapter_allowed",
    "render_template",
    "synthesize_narrative_portrait",
    "synthesize_template_portrait",
    "verify_llm_sentences",
]
