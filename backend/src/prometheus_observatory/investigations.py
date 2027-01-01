"""Shared EvidenceSet, ComparisonArtifact (Kitagawa & missingness bounds),
InterpretationRevision, atomic DependencyInvalidation, and SavedInvestigation service.
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from fractions import Fraction
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .excluded_people import excluded_participants
from .models import (
    ChatDictionaryEntry,
    ClaimChallengePacket,
    ComparisonArtifact,
    Conversation,
    Corpus,
    CorpusSnapshot,
    DependencyInvalidation,
    EvidenceSet,
    InterpretationChallenge,
    InterpretationPlacement,
    InterpretationRevision,
    Message,
    MessageRevision,
    Participant,
    PersonFinding,
    PersonProfileSettings,
    PortraitTrial,
    SavedInvestigation,
    SnapshotMessageRevision,
    SnapshotToneFact,
    new_id,
    now_utc,
)
from .read_cache import has_uncommitted_writes
from .workspace import sender_display_name

VALID_EVIDENCE_ROLES = frozenset({"support", "exception", "context", "absent_search"})
VALID_COMPARISON_KINDS = frozenset({"period_rates", "contextual_slices", "pair_baseline"})
VALID_LENSES = frozenset(
    {"intellectual", "social", "relational", "cultural", "personal", "historical"}
)
VALID_SUBJECT_TYPES = frozenset({"group", "participant", "pair", "idea"})
VALID_PRODUCER_KINDS = frozenset({"human", "deterministic"})
VALID_REVISION_STATUSES = frozenset(
    {"accepted", "pending_review", "narrowed", "superseded", "rejected", "insufficient_evidence"}
)
VALID_CHALLENGE_OUTCOMES = frozenset(
    {"support", "narrower_wording", "changed_interpretation", "insufficient_evidence"}
)
SPAN_HASH_ALGORITHM = "sha256-utf8-stored-revision-v1"


class InvestigationNotFoundError(LookupError):
    """Raised when a corpus, snapshot, message, participant, or investigation record is missing."""


class InvestigationValidationError(ValueError):
    """Raised on invalid domain parameters, ownership violations, or inconsistent counts."""


class InvestigationConflictError(RuntimeError):
    """Raised on concurrent supersession, idempotency payload mismatch, or revision conflict."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _canonical_hash(payload: Any) -> str:
    encoded = json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _utf16_offset(text: str, codepoint_index: int) -> int:
    return len(text[:codepoint_index].encode("utf-16-le")) // 2


def _fraction_str(value: Fraction) -> str:
    return f"{value.numerator}/{value.denominator}"


def _fraction_pp(value: Fraction) -> float:
    return round(float(value * 100), 4)


def _normalize_dependencies(
    raw_deps: list[dict[str, Any]] | None,
) -> list[dict[str, str]]:
    seen: dict[tuple[str, str, str], dict[str, str]] = {}
    for item in raw_deps or []:
        dep_type = str(item.get("dependency_type", "")).strip()
        dep_key = str(item.get("dependency_key", "")).strip()
        ver_hash = str(item.get("version_hash", "")).strip()
        if not dep_type or not dep_key or not ver_hash:
            raise InvestigationValidationError(
                "Each consumed dependency requires dependency_type, dependency_key, version_hash."
            )
        seen[(dep_type, dep_key, ver_hash)] = {
            "dependency_type": dep_type,
            "dependency_key": dep_key,
            "version_hash": ver_hash,
        }
    return [seen[key] for key in sorted(seen)]


def _merge_dependencies(*dep_lists: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    combined: list[dict[str, Any]] = []
    for dep_list in dep_lists:
        if dep_list:
            combined.extend(dep_list)
    return _normalize_dependencies(combined)


def _format_dt(value: datetime | None) -> str:
    if value is None:
        return ""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC).isoformat()
    return value.astimezone(UTC).isoformat()


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _carry_forward_dependencies(
    predecessor_deps: list[dict[str, Any]] | None,
    *,
    predecessor_snapshot_id: str,
    target_snapshot_id: str,
    explicit_deps: list[dict[str, Any]] | None,
    evidence_deps: list[dict[str, Any]] | None,
    comparison_deps: list[dict[str, Any]] | None,
    snapshot_dep: dict[str, str],
) -> list[dict[str, str]]:
    """Preserve unreplaced predecessor dependencies while letting new explicit/artifact
    dependencies replace matching (dependency_type, dependency_key) pairs.
    """
    overrides = _merge_dependencies(explicit_deps, evidence_deps, comparison_deps, [snapshot_dep])
    override_keys = {(d["dependency_type"], d["dependency_key"]) for d in overrides}
    carried: list[dict[str, str]] = []
    for raw in _normalize_dependencies(predecessor_deps):
        pair = (raw["dependency_type"], raw["dependency_key"])
        if (
            target_snapshot_id != predecessor_snapshot_id
            and raw["dependency_type"] == "corpus_snapshot"
            and raw["dependency_key"] == predecessor_snapshot_id
        ):
            continue
        if pair in override_keys:
            continue
        carried.append(raw)
    return _merge_dependencies(carried, overrides)


def _participant_identity_version_hash(
    corpus_id: str,
    participant_id: str,
    display_name: str,
    sequence: int = 0,
) -> str:
    return _canonical_hash(
        {
            "dependency_type": "participant_identity",
            "corpus_id": corpus_id,
            "participant_id": participant_id,
            "display_name": display_name,
            "sequence": sequence,
        }
    )


def _collect_referenced_participant_ids(
    subject_type: str | None,
    subject_id: str | None,
    placement_specs: list[tuple[str, str | None]],
    evidence_items: list[dict[str, Any]] | None,
) -> list[str]:
    found: set[str] = set()
    if subject_type == "participant" and subject_id:
        found.add(subject_id)
    elif subject_type == "pair" and subject_id:
        found.update(p for p in subject_id.split(":") if p)
    for vt, sid in placement_specs:
        if vt == "participant" and sid:
            found.add(sid)
        elif vt == "pair" and sid:
            found.update(p for p in sid.split(":") if p)
    for item in evidence_items or []:
        sid = item.get("sender_id")
        if isinstance(sid, str) and sid.strip():
            found.add(sid.strip())
    return sorted(found)


def _initials(name: str) -> str:
    parts = [part for part in name.split() if part]
    if not parts:
        return "?"
    return "".join(part[0].upper() for part in parts[:2])


@dataclass(frozen=True)
class StratumInput:
    stratum_key: str
    label: str
    eligible: int
    confirmed: int
    unresolved: int
    evidence_message_ids: tuple[str, ...] = ()


def compute_comparison_result(
    before_strata: list[StratumInput],
    after_strata: list[StratumInput],
) -> tuple[dict[str, Any], list[str]]:
    """Deterministically compute missingness bounds and Kitagawa common-support decomposition.

    Uses exact rational arithmetic (fractions.Fraction) and never renormalizes empty overlap.
    """
    if not before_strata or not after_strata:
        raise InvestigationValidationError(
            "Comparison requires at least one stratum in both 'before' and 'after' periods."
        )

    before_map: dict[str, StratumInput] = {}
    for s in before_strata:
        key = s.stratum_key.strip()
        if not key:
            raise InvestigationValidationError("stratum_key must not be empty.")
        if key in before_map:
            raise InvestigationValidationError(
                f"Duplicate stratum_key '{key}' in 'before' period."
            )
        if s.eligible < 0 or s.confirmed < 0 or s.unresolved < 0:
            raise InvestigationValidationError("Stratum counts must be non-negative.")
        if s.confirmed + s.unresolved > s.eligible:
            raise InvestigationValidationError(
                f"Inconsistent units in before stratum '{key}': "
                "confirmed + unresolved exceeds eligible."
            )
        before_map[key] = s

    after_map: dict[str, StratumInput] = {}
    for s in after_strata:
        key = s.stratum_key.strip()
        if not key:
            raise InvestigationValidationError("stratum_key must not be empty.")
        if key in after_map:
            raise InvestigationValidationError(f"Duplicate stratum_key '{key}' in 'after' period.")
        if s.eligible < 0 or s.confirmed < 0 or s.unresolved < 0:
            raise InvestigationValidationError("Stratum counts must be non-negative.")
        if s.confirmed + s.unresolved > s.eligible:
            raise InvestigationValidationError(
                f"Inconsistent units in after stratum '{key}': "
                "confirmed + unresolved exceeds eligible."
            )
        after_map[key] = s

    limitations: list[str] = []
    n_before = sum(s.eligible for s in before_strata)
    y_before = sum(s.confirmed for s in before_strata)
    u_before = sum(s.unresolved for s in before_strata)
    n_after = sum(s.eligible for s in after_strata)
    y_after = sum(s.confirmed for s in after_strata)
    u_after = sum(s.unresolved for s in after_strata)

    if n_before == 0 or n_after == 0:
        limitations.append(
            "Нулевой знаменатель (eligible = 0) в одном из периодов: "
            "общая доля и границы неопределённости недоступны."
        )
        return (
            {
                "status": "unavailable",
                "reason": "zero_eligible_denominator",
                "pooled_before": None,
                "pooled_after": None,
                "total_change": None,
                "missingness_bounds": None,
                "kitagawa_decomposition": {
                    "status": "unavailable",
                    "reason": "zero_eligible_denominator",
                    "common_strata": [],
                    "dropped_before_strata": sorted(before_map),
                    "dropped_after_strata": sorted(after_map),
                },
            },
            limitations,
        )

    pooled_before = Fraction(y_before, n_before)
    pooled_after = Fraction(y_after, n_after)
    total_change = pooled_after - pooled_before

    # Conservative missingness bounds matching docs/plans/portrait-recheck/comparison.py
    before_lower = Fraction(y_before, n_before)
    before_upper = Fraction(y_before + u_before, n_before)
    after_lower = Fraction(y_after, n_after)
    after_upper = Fraction(y_after + u_after, n_after)
    diff_lower = after_lower - before_upper
    diff_upper = after_upper - before_lower
    crosses_zero = diff_lower <= 0 <= diff_upper
    direction_ambiguous = diff_lower < 0 < diff_upper

    decisive_strata: list[dict[str, Any]] = []
    for period_name, strata_list, period_n in (
        ("before", before_strata, n_before),
        ("after", after_strata, n_after),
    ):
        for s in strata_list:
            if s.unresolved > 0:
                swing = Fraction(s.unresolved, period_n)
                decisive_strata.append(
                    {
                        "period": period_name,
                        "stratum_key": s.stratum_key,
                        "label": s.label,
                        "unresolved": s.unresolved,
                        "eligible": s.eligible,
                        "max_rate_swing_pp": _fraction_pp(swing),
                        "evidence_message_ids": list(s.evidence_message_ids),
                    }
                )
    decisive_strata.sort(
        key=lambda row: (-row["max_rate_swing_pp"], row["period"], row["stratum_key"])
    )

    if direction_ambiguous:
        limitations.append(
            f"Неразрешённые случаи ({u_before + u_after}) расширяют возможный сдвиг от "
            f"{_fraction_pp(diff_lower):+.1f} п.п. до {_fraction_pp(diff_upper):+.1f} п.п., "
            "поэтому направление изменения не подтверждено до разбора спорных примеров."
        )

    missingness_bounds = {
        "before_lower": _fraction_str(before_lower),
        "before_upper": _fraction_str(before_upper),
        "after_lower": _fraction_str(after_lower),
        "after_upper": _fraction_str(after_upper),
        "before_lower_pp": _fraction_pp(before_lower),
        "before_upper_pp": _fraction_pp(before_upper),
        "after_lower_pp": _fraction_pp(after_lower),
        "after_upper_pp": _fraction_pp(after_upper),
        "diff_lower": _fraction_str(diff_lower),
        "diff_upper": _fraction_str(diff_upper),
        "diff_lower_pp": _fraction_pp(diff_lower),
        "diff_upper_pp": _fraction_pp(diff_upper),
        "crosses_zero": crosses_zero,
        "direction_ambiguous": direction_ambiguous,
        "decisive_unresolved_count": u_before + u_after,
        "decisive_strata": decisive_strata,
    }

    # Kitagawa common-support decomposition: NEVER renormalize empty overlap.
    common_keys = sorted(
        key
        for key in before_map
        if key in after_map
        and before_map[key].eligible > 0
        and after_map[key].eligible > 0
    )
    dropped_before = sorted(key for key in before_map if key not in common_keys)
    dropped_after = sorted(key for key in after_map if key not in common_keys)

    if not common_keys:
        limitations.append(
            "Общая область сравнения (common support) пуста: разложение Китагавы "
            "недоступно и не перенормируется."
        )
        kitagawa: dict[str, Any] = {
            "status": "unavailable",
            "reason": "no_common_support",
            "common_strata": [],
            "dropped_before_strata": dropped_before,
            "dropped_after_strata": dropped_after,
            "common_support_share_before": "0/1",
            "common_support_share_after": "0/1",
            "common_support_share_before_pp": 0.0,
            "common_support_share_after_pp": 0.0,
            "pooled_before_common": None,
            "pooled_after_common": None,
            "within_context_change": None,
            "composition_change": None,
            "total_common_change": None,
            "within_context_change_pp": None,
            "composition_change_pp": None,
            "total_common_change_pp": None,
            "direction_reversal": False,
        }
    else:
        n_b_common = sum(before_map[k].eligible for k in common_keys)
        n_a_common = sum(after_map[k].eligible for k in common_keys)
        y_b_common = sum(before_map[k].confirmed for k in common_keys)
        y_a_common = sum(after_map[k].confirmed for k in common_keys)
        pooled_b_common = Fraction(y_b_common, n_b_common)
        pooled_a_common = Fraction(y_a_common, n_a_common)

        within = Fraction(0)
        composition = Fraction(0)
        stratum_details: list[dict[str, Any]] = []
        for key in common_keys:
            b = before_map[key]
            a = after_map[key]
            w_b = Fraction(b.eligible, n_b_common)
            w_a = Fraction(a.eligible, n_a_common)
            r_b = Fraction(b.confirmed, b.eligible)
            r_a = Fraction(a.confirmed, a.eligible)
            within_k = ((w_b + w_a) / 2) * (r_a - r_b)
            comp_k = ((r_b + r_a) / 2) * (w_a - w_b)
            within += within_k
            composition += comp_k
            stratum_details.append(
                {
                    "stratum_key": key,
                    "label": a.label or b.label,
                    "eligible_before": b.eligible,
                    "confirmed_before": b.confirmed,
                    "unresolved_before": b.unresolved,
                    "eligible_after": a.eligible,
                    "confirmed_after": a.confirmed,
                    "unresolved_after": a.unresolved,
                    "rate_before": _fraction_str(r_b),
                    "rate_after": _fraction_str(r_a),
                    "rate_before_pp": _fraction_pp(r_b),
                    "rate_after_pp": _fraction_pp(r_a),
                    "rate_diff_pp": _fraction_pp(r_a - r_b),
                    "weight_before_pp": _fraction_pp(w_b),
                    "weight_after_pp": _fraction_pp(w_a),
                    "within_contribution_pp": _fraction_pp(within_k),
                    "composition_contribution_pp": _fraction_pp(comp_k),
                }
            )

        total_common = pooled_a_common - pooled_b_common
        if within + composition != total_common:
            raise RuntimeError("Kitagawa exact rational identity failed.")

        direction_reversal = (total_common * within) < 0
        share_b = Fraction(n_b_common, n_before)
        share_a = Fraction(n_a_common, n_after)

        if dropped_before or dropped_after:
            limitations.append(
                "Часть страт отсутствует в одном из периодов и исключена из разложения "
                f"Китагавы (доля общей области: {_fraction_pp(share_b):.1f}% до, "
                f"{_fraction_pp(share_a):.1f}% после)."
            )
        if direction_reversal:
            limitations.append(
                "Обнаружен сдвиг состава (парадокс Симпсона): общий показатель изменился на "
                f"{_fraction_pp(total_common):+.1f} п.п., тогда как внутри сопоставимых "
                f"контекстов изменение составило {_fraction_pp(within):+.1f} п.п. "
                f"(вклад состава: {_fraction_pp(composition):+.1f} п.п.)."
            )

        kitagawa = {
            "status": "available",
            "reason": None,
            "common_strata": stratum_details,
            "dropped_before_strata": dropped_before,
            "dropped_after_strata": dropped_after,
            "common_support_share_before": _fraction_str(share_b),
            "common_support_share_after": _fraction_str(share_a),
            "common_support_share_before_pp": _fraction_pp(share_b),
            "common_support_share_after_pp": _fraction_pp(share_a),
            "pooled_before_common": _fraction_str(pooled_b_common),
            "pooled_after_common": _fraction_str(pooled_a_common),
            "pooled_before_common_pp": _fraction_pp(pooled_b_common),
            "pooled_after_common_pp": _fraction_pp(pooled_a_common),
            "within_context_change": _fraction_str(within),
            "composition_change": _fraction_str(composition),
            "total_common_change": _fraction_str(total_common),
            "within_context_change_pp": _fraction_pp(within),
            "composition_change_pp": _fraction_pp(composition),
            "total_common_change_pp": _fraction_pp(total_common),
            "direction_reversal": direction_reversal,
        }

    result = {
        "status": "available",
        "reason": None,
        "pooled_before": _fraction_str(pooled_before),
        "pooled_after": _fraction_str(pooled_after),
        "total_change": _fraction_str(total_change),
        "pooled_before_pp": _fraction_pp(pooled_before),
        "pooled_after_pp": _fraction_pp(pooled_after),
        "total_change_pp": _fraction_pp(total_change),
        "totals": {
            "before": {"eligible": n_before, "confirmed": y_before, "unresolved": u_before},
            "after": {"eligible": n_after, "confirmed": y_after, "unresolved": u_after},
        },
        "missingness_bounds": missingness_bounds,
        "kitagawa_decomposition": kitagawa,
    }
    return result, limitations


class InvestigationService:
    """Manages shared EvidenceSets, ComparisonArtifacts, InterpretationRevisions,
    live Group/People placements, atomic dependency invalidations, and SavedInvestigations.
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def _require_corpus(self, corpus_id: str) -> Corpus:
        corpus = self.session.get(Corpus, corpus_id)
        if corpus is None:
            raise InvestigationNotFoundError(f"Corpus '{corpus_id}' not found.")
        return corpus

    def _require_snapshot(self, corpus_id: str, snapshot_id: str) -> CorpusSnapshot:
        snapshot = self.session.scalar(
            select(CorpusSnapshot).where(
                CorpusSnapshot.id == snapshot_id,
                CorpusSnapshot.corpus_id == corpus_id,
            )
        )
        if snapshot is None:
            raise InvestigationNotFoundError(
                f"Snapshot '{snapshot_id}' not found in corpus '{corpus_id}'."
            )
        return snapshot

    def _latest_snapshot(self, corpus_id: str) -> CorpusSnapshot | None:
        return self.session.scalar(
            select(CorpusSnapshot)
            .where(CorpusSnapshot.corpus_id == corpus_id)
            .order_by(desc(CorpusSnapshot.created_at), desc(CorpusSnapshot.id))
            .limit(1)
        )

    def _require_participant(self, corpus_id: str, participant_id: str) -> Participant:
        participant = self.session.scalar(
            select(Participant).where(
                Participant.id == participant_id,
                Participant.corpus_id == corpus_id,
            )
        )
        if participant is None:
            raise InvestigationNotFoundError(
                f"Participant '{participant_id}' not found in corpus '{corpus_id}'."
            )
        return participant

    def _require_pair(self, corpus_id: str, pair_key: str) -> tuple[Participant, Participant]:
        raw = pair_key.strip()
        parts = raw.split(":")
        if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
            raise InvestigationValidationError(
                "pair subject_id must use canonical '<participant_a_id>:<participant_b_id>' format."
            )
        a_id, b_id = parts[0].strip(), parts[1].strip()
        if a_id == b_id:
            raise InvestigationValidationError(
                "pair subject_id must name two distinct participants."
            )
        if a_id > b_id:
            raise InvestigationValidationError(
                f"pair subject_id '{raw}' must be canonically ordered as '{b_id}:{a_id}'."
            )
        return (
            self._require_participant(corpus_id, a_id),
            self._require_participant(corpus_id, b_id),
        )

    def _load_scoped_message(
        self,
        corpus_id: str,
        snapshot_id: str,
        message_id: str,
        expected_revision_id: str | None = None,
    ) -> tuple[Message, MessageRevision, Participant | None]:
        row = self.session.execute(
            select(Message, MessageRevision, Participant)
            .join(
                SnapshotMessageRevision,
                SnapshotMessageRevision.message_id == Message.id,
            )
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(
                MessageRevision,
                (MessageRevision.id == SnapshotMessageRevision.revision_id)
                & (MessageRevision.message_id == Message.id),
            )
            .outerjoin(
                Participant,
                (Participant.id == Message.sender_id) & (Participant.corpus_id == corpus_id),
            )
            .where(
                SnapshotMessageRevision.snapshot_id == snapshot_id,
                Message.id == message_id,
                Conversation.corpus_id == corpus_id,
            )
        ).first()
        if row is None:
            raise InvestigationNotFoundError(
                f"Message '{message_id}' does not belong to snapshot '{snapshot_id}' "
                f"in corpus '{corpus_id}'."
            )
        message, revision, participant = row
        if expected_revision_id is not None and revision.id != expected_revision_id:
            raise InvestigationConflictError(
                "revision_snapshot_mismatch",
                f"Revision '{expected_revision_id}' is not the pinned revision for "
                f"message '{message_id}' in snapshot '{snapshot_id}'.",
            )
        return message, revision, participant

    def _latest_invalidations_by_key(
        self, corpus_id: str
    ) -> dict[tuple[str, str], DependencyInvalidation]:
        events = self.session.scalars(
            select(DependencyInvalidation)
            .where(DependencyInvalidation.corpus_id == corpus_id)
            .order_by(DependencyInvalidation.sequence.asc(), DependencyInvalidation.id.asc())
        ).all()
        latest: dict[tuple[str, str], DependencyInvalidation] = {}
        for ev in events:
            latest[(ev.dependency_type, ev.dependency_key)] = ev
        return latest

    def _evaluate_dependencies(
        self,
        corpus_id: str,
        consumed_dependencies: list[dict[str, Any]],
        latest_events: dict[tuple[str, str], DependencyInvalidation] | None = None,
    ) -> tuple[str, str | None, str | None]:
        status, reason, last_id, _pending_ids = self._evaluate_dependencies_detailed(
            corpus_id, consumed_dependencies, latest_events
        )
        return status, reason, last_id

    def _evaluate_dependencies_detailed(
        self,
        corpus_id: str,
        consumed_dependencies: list[dict[str, Any]],
        latest_events: dict[tuple[str, str], DependencyInvalidation] | None = None,
    ) -> tuple[str, str | None, str | None, list[str]]:
        events = (
            latest_events
            if latest_events is not None
            else self._latest_invalidations_by_key(corpus_id)
        )
        stale_reasons: list[str] = []
        pending_ids: list[str] = []
        last_event_id: str | None = None
        for dep in consumed_dependencies:
            key = (str(dep.get("dependency_type", "")), str(dep.get("dependency_key", "")))
            ev = events.get(key)
            if ev is not None and ev.new_version_hash != str(dep.get("version_hash", "")):
                stale_reasons.append(ev.reason)
                if ev.id not in pending_ids:
                    pending_ids.append(ev.id)
                last_event_id = ev.id
        if stale_reasons:
            return (
                "pending_review",
                "; ".join(dict.fromkeys(stale_reasons)),
                last_event_id,
                pending_ids,
            )
        return "current", None, None, []

    def _current_participant_identity_dep(
        self,
        corpus_id: str,
        participant: Participant,
    ) -> dict[str, str]:
        dep_key = f"participant:{participant.id}"
        latest = self.session.scalar(
            select(DependencyInvalidation)
            .where(
                DependencyInvalidation.corpus_id == corpus_id,
                DependencyInvalidation.dependency_type == "participant_identity",
                DependencyInvalidation.dependency_key == dep_key,
            )
            .order_by(desc(DependencyInvalidation.sequence), desc(DependencyInvalidation.id))
            .limit(1)
        )
        ver_hash = (
            latest.new_version_hash
            if latest is not None
            else _participant_identity_version_hash(
                corpus_id, participant.id, participant.display_name, 0
            )
        )
        return {
            "dependency_type": "participant_identity",
            "dependency_key": dep_key,
            "version_hash": ver_hash,
        }

    def _effective_dependencies_for_evaluation(
        self,
        *,
        consumed_dependencies: list[dict[str, Any]],
        subject_type: str,
        subject_id: str | None,
        placements: list[InterpretationPlacement],
        evidence_items: list[dict[str, Any]],
        latest_events: dict[tuple[str, str], DependencyInvalidation],
    ) -> list[dict[str, Any]]:
        """Augment explicit consumed_dependencies with implicit legacy participant_identity deps.

        Pre-Slice-13 revisions did not record `participant_identity` inside
        `consumed_dependencies`. When a referenced participant has an identity invalidation
        event in `latest_events`, synthesizing a deterministic sentinel keeps ALL unacknowledged
        participant invalidations visible (never shadowed by a single scalar column) while
        keeping persisted `consumed_dependencies` / `content_hash` invariant for idempotency.
        """
        effective: list[dict[str, Any]] = list(consumed_dependencies or [])
        present_pairs = {
            (str(d.get("dependency_type", "")), str(d.get("dependency_key", "")))
            for d in effective
        }
        implicit_pids = _collect_referenced_participant_ids(
            subject_type,
            subject_id,
            [(p.view_type, p.subject_id) for p in placements],
            evidence_items,
        )
        for pid in implicit_pids:
            pair = ("participant_identity", f"participant:{pid}")
            if pair not in present_pairs and pair in latest_events:
                effective.append(
                    {
                        "dependency_type": "participant_identity",
                        "dependency_key": f"participant:{pid}",
                        "version_hash": "__legacy_untracked__",
                    }
                )
        return effective

    def _apply_acknowledged_invalidations(
        self,
        corpus_id: str,
        deps: list[dict[str, str]],
        *,
        acknowledged_invalidation_ids: list[str] | None,
        explicit_override_keys: set[tuple[str, str]],
        implicit_participant_ids: list[str],
    ) -> list[dict[str, str]]:
        clean_ack_ids = sorted(
            {str(eid).strip() for eid in (acknowledged_invalidation_ids or []) if str(eid).strip()}
        )
        ack_by_pair: dict[tuple[str, str], DependencyInvalidation] = {}
        for eid in clean_ack_ids:
            ev = self.session.scalar(
                select(DependencyInvalidation).where(
                    DependencyInvalidation.id == eid,
                    DependencyInvalidation.corpus_id == corpus_id,
                )
            )
            if ev is None:
                raise InvestigationNotFoundError(
                    f"DependencyInvalidation '{eid}' not found in corpus '{corpus_id}'."
                )
            pair = (ev.dependency_type, ev.dependency_key)
            prev_ack = ack_by_pair.get(pair)
            if prev_ack is None or ev.sequence > prev_ack.sequence:
                ack_by_pair[pair] = ev

        # Advance ONLY explicitly acknowledged (type, key) pairs to the EXACT acknowledged event's
        # new_version_hash — never blindly fast-forwarding unseen concurrent or unrelated events,
        # and never reading mutable placement state so content_hash stays replay-invariant!
        updated: list[dict[str, str]] = []
        seen_pairs: set[tuple[str, str]] = set()
        for dep in deps:
            pair = (dep["dependency_type"], dep["dependency_key"])
            if pair not in explicit_override_keys and pair in ack_by_pair:
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                updated.append(
                    {
                        "dependency_type": pair[0],
                        "dependency_key": pair[1],
                        "version_hash": ack_by_pair[pair].new_version_hash,
                    }
                )
            else:
                updated.append(dep)
                seen_pairs.add(pair)

        # Backfill implicit participant_identity dependencies ONLY when explicitly acknowledged;
        # unacknowledged legacy participants stay omitted from persisted deps and are caught
        # deterministically by _effective_dependencies_for_evaluation.
        for pid in implicit_participant_ids:
            pair = ("participant_identity", f"participant:{pid}")
            if pair in seen_pairs or pair in explicit_override_keys:
                continue
            if pair in ack_by_pair:
                updated.append(
                    {
                        "dependency_type": pair[0],
                        "dependency_key": pair[1],
                        "version_hash": ack_by_pair[pair].new_version_hash,
                    }
                )
                seen_pairs.add(pair)

        return _normalize_dependencies(updated)

    # ------------------------------------------------------------------
    # EvidenceSet
    # ------------------------------------------------------------------

    def create_evidence_set(
        self,
        corpus_id: str,
        *,
        snapshot_id: str,
        title: str,
        items: list[dict[str, Any]],
        selection_provenance: dict[str, Any] | None = None,
        consumed_dependencies: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        self._require_corpus(corpus_id)
        snapshot = self._require_snapshot(corpus_id, snapshot_id)
        clean_title = title.strip()
        if not clean_title:
            raise InvestigationValidationError("EvidenceSet title must not be empty.")
        if not items:
            raise InvestigationValidationError("EvidenceSet must contain at least one item.")

        validated_items: list[dict[str, Any]] = []
        sender_participants: dict[str, Participant] = {}
        for idx, raw in enumerate(items):
            role = str(raw.get("role", "support")).strip()
            if role not in VALID_EVIDENCE_ROLES:
                raise InvestigationValidationError(
                    f"Invalid evidence item role '{role}' at index {idx}."
                )
            note = str(raw.get("note") or "").strip()
            if role == "absent_search":
                if not note:
                    raise InvestigationValidationError(
                        "absent_search evidence item requires a descriptive note."
                    )
                validated_items.append(
                    {
                        "role": role,
                        "message_id": None,
                        "revision_id": None,
                        "external_id": None,
                        "conversation_id": None,
                        "sender_id": None,
                        "sender_name": None,
                        "sent_at": None,
                        "start_codepoint": None,
                        "end_codepoint": None,
                        "start_utf16": None,
                        "end_utf16": None,
                        "exact_text": "",
                        "exact_text_hash": _text_hash(""),
                        "note": note,
                    }
                )
                continue

            message_id = raw.get("message_id")
            revision_id = raw.get("revision_id")
            if not message_id or not revision_id:
                raise InvestigationValidationError(
                    f"Evidence item at index {idx} requires message_id and revision_id."
                )
            message, revision, participant = self._load_scoped_message(
                corpus_id, snapshot.id, str(message_id), str(revision_id)
            )
            start_cp = raw.get("start_codepoint")
            end_cp = raw.get("end_codepoint")
            if (start_cp is None) != (end_cp is None):
                raise InvestigationValidationError(
                    "start_codepoint and end_codepoint must both be provided or both omitted."
                )
            text = revision.text
            if start_cp is not None and end_cp is not None:
                if (
                    isinstance(start_cp, bool)
                    or isinstance(end_cp, bool)
                    or not isinstance(start_cp, int)
                    or not isinstance(end_cp, int)
                    or start_cp < 0
                    or end_cp <= start_cp
                    or end_cp > len(text)
                ):
                    raise InvestigationValidationError(
                        f"Invalid span [{start_cp}, {end_cp}) for revision '{revision.id}'."
                    )
                excerpt = text[start_cp:end_cp]
                start_utf16 = _utf16_offset(text, start_cp)
                end_utf16 = _utf16_offset(text, end_cp)
            else:
                excerpt = text
                start_utf16 = None
                end_utf16 = None

            actual_hash = _text_hash(excerpt)
            supplied_hash = raw.get("exact_text_hash")
            if supplied_hash is not None and str(supplied_hash).strip().lower() != actual_hash:
                raise InvestigationConflictError(
                    "span_hash_mismatch",
                    f"exact_text_hash mismatch for message '{message.id}' "
                    f"revision '{revision.id}'.",
                )

            sender_name = sender_display_name(message, participant)
            if participant is not None:
                sender_participants[participant.id] = participant
            validated_items.append(
                {
                    "role": role,
                    "message_id": message.id,
                    "revision_id": revision.id,
                    "external_id": message.external_id,
                    "conversation_id": message.conversation_id,
                    "sender_id": participant.id if participant is not None else None,
                    "sender_name": sender_name,
                    "sent_at": _format_dt(message.sent_at),
                    "start_codepoint": start_cp,
                    "end_codepoint": end_cp,
                    "start_utf16": start_utf16,
                    "end_utf16": end_utf16,
                    "exact_text": excerpt,
                    "exact_text_hash": actual_hash,
                    "note": note,
                }
            )

        explicit_norm = _normalize_dependencies(consumed_dependencies)
        explicit_keys = {(d["dependency_type"], d["dependency_key"]) for d in explicit_norm}
        auto_identity_deps = [
            self._current_participant_identity_dep(corpus_id, p)
            for pid, p in sorted(sender_participants.items())
            if ("participant_identity", f"participant:{pid}") not in explicit_keys
        ]
        deps = _merge_dependencies(
            explicit_norm,
            auto_identity_deps,
            [
                {
                    "dependency_type": "corpus_snapshot",
                    "dependency_key": snapshot.id,
                    "version_hash": snapshot.manifest_hash,
                }
            ],
        )
        provenance = dict(selection_provenance or {})
        content_hash = _canonical_hash(
            {
                "corpus_id": corpus_id,
                "snapshot_id": snapshot.id,
                "snapshot_manifest_hash": snapshot.manifest_hash,
                "title": clean_title,
                "selection_provenance": provenance,
                "items": validated_items,
                "consumed_dependencies": deps,
            }
        )
        record = EvidenceSet(
            corpus_id=corpus_id,
            snapshot_id=snapshot.id,
            snapshot_manifest_hash=snapshot.manifest_hash,
            title=clean_title,
            selection_provenance=provenance,
            items=validated_items,
            consumed_dependencies=deps,
            content_hash=content_hash,
        )
        self.session.add(record)
        self.session.commit()
        self.session.refresh(record)
        return self._serialize_evidence_set(record)

    def list_evidence_sets(
        self, corpus_id: str, *, snapshot_id: str | None = None
    ) -> list[dict[str, Any]]:
        self._require_corpus(corpus_id)
        stmt = select(EvidenceSet).where(EvidenceSet.corpus_id == corpus_id)
        if snapshot_id is not None:
            stmt = stmt.where(EvidenceSet.snapshot_id == snapshot_id)
        rows = self.session.scalars(
            stmt.order_by(desc(EvidenceSet.created_at), desc(EvidenceSet.id))
        ).all()
        return [self._serialize_evidence_set(r) for r in rows]

    def _serialize_evidence_set(self, record: EvidenceSet) -> dict[str, Any]:
        return {
            "id": record.id,
            "corpus_id": record.corpus_id,
            "snapshot_id": record.snapshot_id,
            "snapshot_manifest_hash": record.snapshot_manifest_hash,
            "title": record.title,
            "selection_provenance": record.selection_provenance,
            "items": record.items,
            "consumed_dependencies": record.consumed_dependencies,
            "content_hash": record.content_hash,
            "created_at": _format_dt(record.created_at),
        }

    # ------------------------------------------------------------------
    # ComparisonArtifact
    # ------------------------------------------------------------------

    def create_comparison(
        self,
        corpus_id: str,
        *,
        snapshot_id: str,
        question: str,
        comparison_kind: str,
        unit: str,
        before_label: str,
        after_label: str,
        before_strata: list[dict[str, Any]],
        after_strata: list[dict[str, Any]],
        evidence_set_id: str | None = None,
        consumed_dependencies: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        self._require_corpus(corpus_id)
        snapshot = self._require_snapshot(corpus_id, snapshot_id)
        clean_question = question.strip()
        clean_unit = unit.strip()
        if not clean_question:
            raise InvestigationValidationError("Comparison question must not be empty.")
        if not clean_unit:
            raise InvestigationValidationError("Comparison unit must not be empty.")
        if comparison_kind not in VALID_COMPARISON_KINDS:
            raise InvestigationValidationError(f"Unsupported comparison_kind '{comparison_kind}'.")

        evidence_set: EvidenceSet | None = None
        if evidence_set_id is not None:
            evidence_set = self.session.scalar(
                select(EvidenceSet).where(
                    EvidenceSet.id == evidence_set_id,
                    EvidenceSet.corpus_id == corpus_id,
                )
            )
            if evidence_set is None:
                raise InvestigationNotFoundError(
                    f"EvidenceSet '{evidence_set_id}' not found in corpus '{corpus_id}'."
                )
            if evidence_set.snapshot_id != snapshot.id:
                raise InvestigationConflictError(
                    "snapshot_mismatch",
                    f"EvidenceSet '{evidence_set_id}' belongs to snapshot "
                    f"'{evidence_set.snapshot_id}', not '{snapshot.id}'.",
                )

        def _parse_strata(raw_list: list[dict[str, Any]]) -> list[StratumInput]:
            parsed: list[StratumInput] = []
            for item in raw_list:
                msg_ids = tuple(str(m) for m in (item.get("evidence_message_ids") or []))
                for msg_id in msg_ids:
                    self._load_scoped_message(corpus_id, snapshot.id, msg_id)
                parsed.append(
                    StratumInput(
                        stratum_key=str(item.get("stratum_key", "")).strip(),
                        label=str(item.get("label") or item.get("stratum_key", "")).strip(),
                        eligible=int(item.get("eligible", 0)),
                        confirmed=int(item.get("confirmed", 0)),
                        unresolved=int(item.get("unresolved", 0)),
                        evidence_message_ids=msg_ids,
                    )
                )
            return parsed

        parsed_before = _parse_strata(before_strata)
        parsed_after = _parse_strata(after_strata)
        computed_result, limitations = compute_comparison_result(parsed_before, parsed_after)

        slices_payload = {
            "before_label": before_label.strip() or "Ранний период",
            "after_label": after_label.strip() or "Поздний период",
            "before_strata": [
                {
                    "stratum_key": s.stratum_key,
                    "label": s.label,
                    "eligible": s.eligible,
                    "confirmed": s.confirmed,
                    "unresolved": s.unresolved,
                    "evidence_message_ids": list(s.evidence_message_ids),
                }
                for s in parsed_before
            ],
            "after_strata": [
                {
                    "stratum_key": s.stratum_key,
                    "label": s.label,
                    "eligible": s.eligible,
                    "confirmed": s.confirmed,
                    "unresolved": s.unresolved,
                    "evidence_message_ids": list(s.evidence_message_ids),
                }
                for s in parsed_after
            ],
        }
        deps = _merge_dependencies(
            consumed_dependencies,
            evidence_set.consumed_dependencies if evidence_set is not None else None,
            [
                {
                    "dependency_type": "corpus_snapshot",
                    "dependency_key": snapshot.id,
                    "version_hash": snapshot.manifest_hash,
                }
            ],
        )
        content_hash = _canonical_hash(
            {
                "corpus_id": corpus_id,
                "snapshot_id": snapshot.id,
                "evidence_set_id": evidence_set_id,
                "question": clean_question,
                "comparison_kind": comparison_kind,
                "unit": clean_unit,
                "slices": slices_payload,
                "computed_result": computed_result,
                "limitations": limitations,
                "consumed_dependencies": deps,
            }
        )
        artifact = ComparisonArtifact(
            corpus_id=corpus_id,
            snapshot_id=snapshot.id,
            evidence_set_id=evidence_set_id,
            question=clean_question,
            comparison_kind=comparison_kind,
            unit=clean_unit,
            slices=slices_payload,
            computed_result=computed_result,
            limitations=limitations,
            consumed_dependencies=deps,
            content_hash=content_hash,
        )
        self.session.add(artifact)
        self.session.commit()
        self.session.refresh(artifact)
        return self._serialize_comparison(artifact)

    def list_comparisons(
        self, corpus_id: str, *, snapshot_id: str | None = None
    ) -> list[dict[str, Any]]:
        self._require_corpus(corpus_id)
        stmt = select(ComparisonArtifact).where(ComparisonArtifact.corpus_id == corpus_id)
        if snapshot_id is not None:
            stmt = stmt.where(ComparisonArtifact.snapshot_id == snapshot_id)
        rows = self.session.scalars(
            stmt.order_by(desc(ComparisonArtifact.created_at), desc(ComparisonArtifact.id))
        ).all()
        return [self._serialize_comparison(r) for r in rows]

    def _serialize_comparison(self, record: ComparisonArtifact) -> dict[str, Any]:
        return {
            "id": record.id,
            "corpus_id": record.corpus_id,
            "snapshot_id": record.snapshot_id,
            "evidence_set_id": record.evidence_set_id,
            "question": record.question,
            "comparison_kind": record.comparison_kind,
            "unit": record.unit,
            "slices": record.slices,
            "computed_result": record.computed_result,
            "limitations": record.limitations,
            "consumed_dependencies": record.consumed_dependencies,
            "content_hash": record.content_hash,
            "created_at": _format_dt(record.created_at),
        }

    # ------------------------------------------------------------------
    # InterpretationRevision & Shared Live Placements
    # ------------------------------------------------------------------

    def _validate_interpretation_inputs(
        self,
        corpus_id: str,
        *,
        snapshot_id: str,
        evidence_set_id: str,
        comparison_id: str | None,
        lens: str,
        subject_type: str,
        subject_id: str | None,
        claim: str,
        scope_statement: str,
        status: str,
        producer_kind: str,
    ) -> tuple[CorpusSnapshot, EvidenceSet, ComparisonArtifact | None]:
        snapshot = self._require_snapshot(corpus_id, snapshot_id)
        if lens not in VALID_LENSES:
            raise InvestigationValidationError(f"Unsupported lens '{lens}'.")
        if subject_type not in VALID_SUBJECT_TYPES:
            raise InvestigationValidationError(f"Unsupported subject_type '{subject_type}'.")
        if status not in VALID_REVISION_STATUSES:
            raise InvestigationValidationError(f"Unsupported revision status '{status}'.")
        if producer_kind not in VALID_PRODUCER_KINDS:
            raise InvestigationValidationError(
                f"producer_kind '{producer_kind}' is not permitted; only 'human' and "
                "'deterministic' are allowed prior to P1.6 model-assisted approval."
            )
        if not claim.strip():
            raise InvestigationValidationError("claim must not be empty.")
        if not scope_statement.strip():
            raise InvestigationValidationError("scope_statement must not be empty.")

        clean_subject_id = subject_id.strip() if subject_id else None
        if subject_type == "group" and clean_subject_id:
            raise InvestigationValidationError("Group interpretations must not set subject_id.")
        if subject_type == "participant":
            if not clean_subject_id:
                raise InvestigationValidationError(
                    "Participant interpretations require subject_id."
                )
            self._require_participant(corpus_id, clean_subject_id)
        elif subject_type == "pair":
            if not clean_subject_id:
                raise InvestigationValidationError("Pair interpretations require subject_id.")
            self._require_pair(corpus_id, clean_subject_id)
        elif subject_type == "idea" and not clean_subject_id:
            raise InvestigationValidationError("Idea interpretations require subject_id.")

        evidence_set = self.session.scalar(
            select(EvidenceSet).where(
                EvidenceSet.id == evidence_set_id,
                EvidenceSet.corpus_id == corpus_id,
            )
        )
        if evidence_set is None:
            raise InvestigationNotFoundError(
                f"EvidenceSet '{evidence_set_id}' not found in corpus '{corpus_id}'."
            )
        if evidence_set.snapshot_id != snapshot.id:
            raise InvestigationConflictError(
                "snapshot_mismatch",
                f"EvidenceSet '{evidence_set_id}' belongs to snapshot "
                f"'{evidence_set.snapshot_id}', not '{snapshot.id}'.",
            )

        comparison: ComparisonArtifact | None = None
        if comparison_id is not None:
            comparison = self.session.scalar(
                select(ComparisonArtifact).where(
                    ComparisonArtifact.id == comparison_id,
                    ComparisonArtifact.corpus_id == corpus_id,
                )
            )
            if comparison is None:
                raise InvestigationNotFoundError(
                    f"ComparisonArtifact '{comparison_id}' not found in corpus '{corpus_id}'."
                )
            if comparison.snapshot_id != snapshot.id:
                raise InvestigationConflictError(
                    "snapshot_mismatch",
                    f"ComparisonArtifact '{comparison_id}' belongs to snapshot "
                    f"'{comparison.snapshot_id}', not '{snapshot.id}'.",
                )

        return snapshot, evidence_set, comparison

    def _validate_placements(
        self, corpus_id: str, placements: list[dict[str, Any]]
    ) -> list[tuple[str, str, str | None, str]]:
        if not placements:
            raise InvestigationValidationError(
                "At least one live placement (e.g. group or participant) is required."
            )
        validated: list[tuple[str, str, str | None, str]] = []
        seen: set[tuple[str, str, str]] = set()
        for item in placements:
            view_type = str(item.get("view_type", "")).strip()
            lens = str(item.get("lens", "")).strip()
            raw_subject = item.get("subject_id")
            subject_id = str(raw_subject).strip() if raw_subject else None
            if view_type not in VALID_SUBJECT_TYPES:
                raise InvestigationValidationError(
                    f"Unsupported placement view_type '{view_type}'."
                )
            if lens not in VALID_LENSES:
                raise InvestigationValidationError(f"Unsupported placement lens '{lens}'.")
            if view_type == "group":
                if subject_id is not None:
                    raise InvestigationValidationError(
                        "Group placement must not specify subject_id."
                    )
                subject_key = ""
            elif view_type == "participant":
                if not subject_id:
                    raise InvestigationValidationError(
                        "Participant placement requires subject_id."
                    )
                self._require_participant(corpus_id, subject_id)
                subject_key = subject_id
            elif view_type == "pair":
                if not subject_id:
                    raise InvestigationValidationError("Pair placement requires subject_id.")
                self._require_pair(corpus_id, subject_id)
                subject_key = subject_id
            else:
                if not subject_id:
                    raise InvestigationValidationError(
                        f"Placement view_type '{view_type}' requires subject_id."
                    )
                subject_key = subject_id
            slot = (view_type, subject_key, lens)
            if slot not in seen:
                seen.add(slot)
                validated.append((view_type, subject_key, subject_id, lens))
        return validated

    def create_interpretation(
        self,
        corpus_id: str,
        *,
        interpretation_key: str,
        snapshot_id: str,
        evidence_set_id: str,
        comparison_id: str | None = None,
        lens: str,
        subject_type: str,
        subject_id: str | None = None,
        claim: str,
        scope_statement: str,
        alternative_explanation: str = "",
        next_question: str = "",
        status: str = "accepted",
        producer_kind: str = "human",
        reviewer: str = "operator",
        placements: list[dict[str, Any]] | None = None,
        consumed_dependencies: list[dict[str, Any]] | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        self._require_corpus(corpus_id)
        clean_key = interpretation_key.strip()
        if not clean_key:
            raise InvestigationValidationError("interpretation_key must not be empty.")

        snapshot, evidence_set, comparison = self._validate_interpretation_inputs(
            corpus_id,
            snapshot_id=snapshot_id,
            evidence_set_id=evidence_set_id,
            comparison_id=comparison_id,
            lens=lens,
            subject_type=subject_type,
            subject_id=subject_id,
            claim=claim,
            scope_statement=scope_statement,
            status=status,
            producer_kind=producer_kind,
        )
        clean_subject_id = subject_id.strip() if subject_id else None
        default_placements = placements or [
            {"view_type": subject_type, "subject_id": clean_subject_id, "lens": lens}
        ]
        validated_placements = self._validate_placements(corpus_id, default_placements)

        explicit_norm = _normalize_dependencies(consumed_dependencies)
        explicit_keys = {(d["dependency_type"], d["dependency_key"]) for d in explicit_norm}
        inherited_raw = _merge_dependencies(
            evidence_set.consumed_dependencies,
            comparison.consumed_dependencies if comparison is not None else None,
            [
                {
                    "dependency_type": "corpus_snapshot",
                    "dependency_key": snapshot.id,
                    "version_hash": snapshot.manifest_hash,
                }
            ],
        )
        inherited_filtered = [
            d
            for d in inherited_raw
            if (d["dependency_type"], d["dependency_key"]) not in explicit_keys
        ]
        base_deps = _merge_dependencies(explicit_norm, inherited_filtered)
        existing_dep_keys = {(d["dependency_type"], d["dependency_key"]) for d in base_deps}
        referenced_participant_ids = _collect_referenced_participant_ids(
            subject_type,
            clean_subject_id,
            [(vt, sid) for vt, _sk, sid, _ln in validated_placements],
            evidence_set.items,
        )
        subject_identity_deps: list[dict[str, str]] = []
        for pid in referenced_participant_ids:
            if ("participant_identity", f"participant:{pid}") not in existing_dep_keys:
                participant = self._require_participant(corpus_id, pid)
                subject_identity_deps.append(
                    self._current_participant_identity_dep(corpus_id, participant)
                )
        deps = _merge_dependencies(base_deps, subject_identity_deps)
        content_hash = _canonical_hash(
            {
                "corpus_id": corpus_id,
                "snapshot_id": snapshot.id,
                "interpretation_key": clean_key,
                "version": 1,
                "predecessor_id": None,
                "evidence_set_id": evidence_set.id,
                "comparison_id": comparison.id if comparison else None,
                "lens": lens,
                "subject_type": subject_type,
                "subject_id": clean_subject_id,
                "claim": claim.strip(),
                "scope_statement": scope_statement.strip(),
                "alternative_explanation": alternative_explanation.strip(),
                "next_question": next_question.strip(),
                "status": status,
                "producer_kind": producer_kind,
                "reviewer": reviewer.strip() or "operator",
                "consumed_dependencies": deps,
                "placements": [
                    {"view_type": vt, "subject_key": sk, "lens": ln}
                    for vt, sk, _sid, ln in validated_placements
                ],
            }
        )

        clean_idem = idempotency_key.strip() if idempotency_key else None
        if clean_idem:
            existing = self.session.scalar(
                select(InterpretationRevision).where(
                    InterpretationRevision.corpus_id == corpus_id,
                    InterpretationRevision.idempotency_key == clean_idem,
                )
            )
            if existing is not None:
                if existing.content_hash != content_hash:
                    raise InvestigationConflictError(
                        "idempotency_key_conflict",
                        f"idempotency_key '{clean_idem}' was already used with different payload.",
                    )
                return self._serialize_revision_bundle(existing)

        already = self.session.scalar(
            select(InterpretationRevision.id).where(
                InterpretationRevision.corpus_id == corpus_id,
                InterpretationRevision.interpretation_key == clean_key,
            )
        )
        if already is not None:
            raise InvestigationConflictError(
                "interpretation_key_exists",
                f"Interpretation '{clean_key}' already exists; use supersede to revise it.",
            )

        revision = InterpretationRevision(
            corpus_id=corpus_id,
            snapshot_id=snapshot.id,
            interpretation_key=clean_key,
            version=1,
            predecessor_id=None,
            evidence_set_id=evidence_set.id,
            comparison_id=comparison.id if comparison else None,
            lens=lens,
            subject_type=subject_type,
            subject_id=clean_subject_id,
            claim=claim.strip(),
            scope_statement=scope_statement.strip(),
            alternative_explanation=alternative_explanation.strip(),
            next_question=next_question.strip(),
            status=status,
            producer_kind=producer_kind,
            reviewer=reviewer.strip() or "operator",
            idempotency_key=clean_idem,
            consumed_dependencies=deps,
            content_hash=content_hash,
        )
        self.session.add(revision)
        try:
            self.session.flush()
            live_status, inv_reason, inv_event_id = self._evaluate_dependencies(corpus_id, deps)
            for view_type, subject_key, p_subject_id, p_lens in validated_placements:
                self.session.add(
                    InterpretationPlacement(
                        corpus_id=corpus_id,
                        interpretation_key=clean_key,
                        view_type=view_type,
                        subject_key=subject_key,
                        subject_id=p_subject_id,
                        lens=p_lens,
                        active_revision_id=revision.id,
                        live_status=live_status,
                        invalidation_reason=inv_reason,
                        invalidated_by_event_id=inv_event_id,
                        updated_at=now_utc(),
                    )
                )
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise InvestigationConflictError(
                "concurrent_write_conflict",
                "Concurrent interpretation creation or duplicate key conflict detected.",
            ) from exc
        self.session.refresh(revision)
        return self._serialize_revision_bundle(revision)

    def _create_superseding_revision_in_tx(
        self,
        corpus_id: str,
        *,
        interpretation_key: str,
        predecessor_revision_id: str,
        snapshot_id: str | None = None,
        evidence_set_id: str | None = None,
        comparison_id: str | None = None,
        keep_comparison: bool = True,
        lens: str | None = None,
        claim: str,
        scope_statement: str,
        alternative_explanation: str = "",
        next_question: str = "",
        status: str = "accepted",
        producer_kind: str = "human",
        reviewer: str = "operator",
        consumed_dependencies: list[dict[str, Any]] | None = None,
        acknowledged_invalidation_ids: list[str] | None = None,
        idempotency_key: str | None = None,
    ) -> InterpretationRevision:
        clean_key = interpretation_key.strip()
        predecessor = self.session.scalar(
            select(InterpretationRevision).where(
                InterpretationRevision.id == predecessor_revision_id,
                InterpretationRevision.corpus_id == corpus_id,
                InterpretationRevision.interpretation_key == clean_key,
            )
        )
        if predecessor is None:
            raise InvestigationNotFoundError(
                f"Predecessor revision '{predecessor_revision_id}' not found for "
                f"interpretation '{clean_key}' in corpus '{corpus_id}'."
            )

        target_snapshot_id = snapshot_id or predecessor.snapshot_id
        target_evidence_set_id = evidence_set_id or predecessor.evidence_set_id
        target_comparison_id = (
            comparison_id
            if comparison_id is not None
            else (predecessor.comparison_id if keep_comparison else None)
        )
        target_lens = lens or predecessor.lens

        snapshot, evidence_set, comparison = self._validate_interpretation_inputs(
            corpus_id,
            snapshot_id=target_snapshot_id,
            evidence_set_id=target_evidence_set_id,
            comparison_id=target_comparison_id,
            lens=target_lens,
            subject_type=predecessor.subject_type,
            subject_id=predecessor.subject_id,
            claim=claim,
            scope_statement=scope_statement,
            status=status,
            producer_kind=producer_kind,
        )
        placements = self.session.scalars(
            select(InterpretationPlacement).where(
                InterpretationPlacement.corpus_id == corpus_id,
                InterpretationPlacement.interpretation_key == clean_key,
            )
        ).all()

        deps = _carry_forward_dependencies(
            predecessor.consumed_dependencies,
            predecessor_snapshot_id=predecessor.snapshot_id,
            target_snapshot_id=snapshot.id,
            explicit_deps=consumed_dependencies,
            evidence_deps=(
                evidence_set.consumed_dependencies
                if evidence_set.id != predecessor.evidence_set_id
                else None
            ),
            comparison_deps=(
                comparison.consumed_dependencies
                if comparison is not None and comparison.id != predecessor.comparison_id
                else None
            ),
            snapshot_dep={
                "dependency_type": "corpus_snapshot",
                "dependency_key": snapshot.id,
                "version_hash": snapshot.manifest_hash,
            },
        )
        explicit_keys = {
            (d["dependency_type"], d["dependency_key"])
            for d in _normalize_dependencies(consumed_dependencies)
        }
        implicit_pids = _collect_referenced_participant_ids(
            predecessor.subject_type,
            predecessor.subject_id,
            [(p.view_type, p.subject_id) for p in placements],
            evidence_set.items,
        )
        deps = self._apply_acknowledged_invalidations(
            corpus_id,
            deps,
            acknowledged_invalidation_ids=acknowledged_invalidation_ids,
            explicit_override_keys=explicit_keys,
            implicit_participant_ids=implicit_pids,
        )
        new_version = predecessor.version + 1
        content_hash = _canonical_hash(
            {
                "corpus_id": corpus_id,
                "snapshot_id": snapshot.id,
                "interpretation_key": clean_key,
                "version": new_version,
                "predecessor_id": predecessor.id,
                "evidence_set_id": evidence_set.id,
                "comparison_id": comparison.id if comparison else None,
                "lens": target_lens,
                "subject_type": predecessor.subject_type,
                "subject_id": predecessor.subject_id,
                "claim": claim.strip(),
                "scope_statement": scope_statement.strip(),
                "alternative_explanation": alternative_explanation.strip(),
                "next_question": next_question.strip(),
                "status": status,
                "producer_kind": producer_kind,
                "reviewer": reviewer.strip() or "operator",
                "consumed_dependencies": deps,
            }
        )

        clean_idem = idempotency_key.strip() if idempotency_key else None
        if clean_idem:
            existing = self.session.scalar(
                select(InterpretationRevision).where(
                    InterpretationRevision.corpus_id == corpus_id,
                    InterpretationRevision.idempotency_key == clean_idem,
                )
            )
            if existing is not None:
                if existing.content_hash != content_hash:
                    raise InvestigationConflictError(
                        "idempotency_key_conflict",
                        f"idempotency_key '{clean_idem}' was already used with different payload.",
                    )
                return existing

        existing_successor = self.session.scalar(
            select(InterpretationRevision.id).where(
                InterpretationRevision.corpus_id == corpus_id,
                InterpretationRevision.predecessor_id == predecessor.id,
            )
        )
        if existing_successor is not None:
            raise InvestigationConflictError(
                "concurrent_supersession_conflict",
                f"Revision '{predecessor.id}' has already been superseded by "
                f"'{existing_successor}'. Reload the latest revision before revising.",
            )

        # Check placement lens collisions BEFORE adding/flushing revision to keep sessions clean.
        if target_lens != predecessor.lens:
            existing_slots = {(p.view_type, p.subject_key, p.lens) for p in placements}
            for placement in placements:
                if placement.lens == predecessor.lens:
                    new_slot = (placement.view_type, placement.subject_key, target_lens)
                    if new_slot in existing_slots:
                        raise InvestigationConflictError(
                            "placement_lens_conflict",
                            f"Placement slot {new_slot} already exists for '{clean_key}'.",
                        )

        revision = InterpretationRevision(
            corpus_id=corpus_id,
            snapshot_id=snapshot.id,
            interpretation_key=clean_key,
            version=new_version,
            predecessor_id=predecessor.id,
            evidence_set_id=evidence_set.id,
            comparison_id=comparison.id if comparison else None,
            lens=target_lens,
            subject_type=predecessor.subject_type,
            subject_id=predecessor.subject_id,
            claim=claim.strip(),
            scope_statement=scope_statement.strip(),
            alternative_explanation=alternative_explanation.strip(),
            next_question=next_question.strip(),
            status=status,
            producer_kind=producer_kind,
            reviewer=reviewer.strip() or "operator",
            idempotency_key=clean_idem,
            consumed_dependencies=deps,
            content_hash=content_hash,
        )
        self.session.add(revision)
        try:
            self.session.flush()
        except IntegrityError as exc:
            self.session.rollback()
            raise InvestigationConflictError(
                "concurrent_supersession_conflict",
                "Concurrent revision conflict detected; reload the latest revision and retry.",
            ) from exc

        # Atomically update EVERY live placement pointing to this interpretation_key using
        # effective dependencies (explicit consumed_dependencies + implicit legacy participants).
        # Dropped dependencies (e.g., migrating from an invalidated S1 onto a fresh S2) are no
        # longer carried forward and cleanly resolve to 'current' when all new deps are valid.
        latest_events = self._latest_invalidations_by_key(corpus_id)
        effective_deps = self._effective_dependencies_for_evaluation(
            consumed_dependencies=deps,
            subject_type=predecessor.subject_type,
            subject_id=predecessor.subject_id,
            placements=list(placements),
            evidence_items=evidence_set.items or [],
            latest_events=latest_events,
        )
        live_status, inv_reason, inv_event_id = self._evaluate_dependencies(
            corpus_id, effective_deps, latest_events
        )
        now = now_utc()
        for placement in placements:
            placement.active_revision_id = revision.id
            if target_lens != predecessor.lens and placement.lens == predecessor.lens:
                placement.lens = target_lens
            placement.live_status = live_status
            placement.invalidation_reason = inv_reason
            placement.invalidated_by_event_id = inv_event_id
            placement.updated_at = now
        return revision

    def supersede_interpretation(
        self,
        corpus_id: str,
        interpretation_key: str,
        *,
        predecessor_revision_id: str,
        snapshot_id: str | None = None,
        evidence_set_id: str | None = None,
        comparison_id: str | None = None,
        keep_comparison: bool = True,
        lens: str | None = None,
        claim: str,
        scope_statement: str,
        alternative_explanation: str = "",
        next_question: str = "",
        status: str = "accepted",
        producer_kind: str = "human",
        reviewer: str = "operator",
        consumed_dependencies: list[dict[str, Any]] | None = None,
        acknowledged_invalidation_ids: list[str] | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        self._require_corpus(corpus_id)
        revision = self._create_superseding_revision_in_tx(
            corpus_id,
            interpretation_key=interpretation_key,
            predecessor_revision_id=predecessor_revision_id,
            snapshot_id=snapshot_id,
            evidence_set_id=evidence_set_id,
            comparison_id=comparison_id,
            keep_comparison=keep_comparison,
            lens=lens,
            claim=claim,
            scope_statement=scope_statement,
            alternative_explanation=alternative_explanation,
            next_question=next_question,
            status=status,
            producer_kind=producer_kind,
            reviewer=reviewer,
            consumed_dependencies=consumed_dependencies,
            acknowledged_invalidation_ids=acknowledged_invalidation_ids,
            idempotency_key=idempotency_key,
        )
        try:
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise InvestigationConflictError(
                "concurrent_supersession_conflict",
                "Concurrent revision or placement conflict detected; reload and retry.",
            ) from exc
        self.session.refresh(revision)
        return self._serialize_revision_bundle(revision)

    def create_challenge(
        self,
        corpus_id: str,
        revision_id: str,
        *,
        outcome: str,
        rationale: str,
        next_question: str = "",
        contrary_evidence_set_id: str | None = None,
        reviewer: str = "operator",
        create_superseding_revision: bool = False,
        updated_claim: str | None = None,
        updated_scope_statement: str | None = None,
        updated_alternative_explanation: str | None = None,
        updated_status: str | None = None,
        updated_evidence_set_id: str | None = None,
        updated_consumed_dependencies: list[dict[str, Any]] | None = None,
        acknowledged_invalidation_ids: list[str] | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        self._require_corpus(corpus_id)
        if outcome not in VALID_CHALLENGE_OUTCOMES:
            raise InvestigationValidationError(f"Unsupported challenge outcome '{outcome}'.")
        clean_rationale = rationale.strip()
        if not clean_rationale:
            raise InvestigationValidationError("Challenge rationale must not be empty.")

        target = self.session.scalar(
            select(InterpretationRevision).where(
                InterpretationRevision.id == revision_id,
                InterpretationRevision.corpus_id == corpus_id,
            )
        )
        if target is None:
            raise InvestigationNotFoundError(
                f"InterpretationRevision '{revision_id}' not found in corpus '{corpus_id}'."
            )

        if contrary_evidence_set_id is not None:
            contrary_ev = self.session.scalar(
                select(EvidenceSet).where(
                    EvidenceSet.id == contrary_evidence_set_id,
                    EvidenceSet.corpus_id == corpus_id,
                )
            )
            if contrary_ev is None:
                raise InvestigationNotFoundError(
                    f"Contrary EvidenceSet '{contrary_evidence_set_id}' not found in "
                    f"corpus '{corpus_id}'."
                )

        if create_superseding_revision and not (updated_claim and updated_claim.strip()):
            raise InvestigationValidationError(
                "create_superseding_revision requires a non-empty updated_claim."
            )

        clean_ack_ids = sorted(
            {str(eid).strip() for eid in (acknowledged_invalidation_ids or []) if str(eid).strip()}
        )
        if clean_ack_ids and not create_superseding_revision:
            raise InvestigationValidationError(
                "acknowledged_invalidation_ids requires create_superseding_revision=True."
            )

        normalized_updated_deps = _normalize_dependencies(updated_consumed_dependencies)
        content_hash = _canonical_hash(
            {
                "corpus_id": corpus_id,
                "interpretation_revision_id": target.id,
                "outcome": outcome,
                "contrary_evidence_set_id": contrary_evidence_set_id,
                "rationale": clean_rationale,
                "next_question": next_question.strip(),
                "reviewer": reviewer.strip() or "operator",
                "create_superseding_revision": create_superseding_revision,
                "updated_claim": (updated_claim or "").strip(),
                "updated_scope_statement": (updated_scope_statement or "").strip(),
                "updated_alternative_explanation": (
                    None
                    if updated_alternative_explanation is None
                    else updated_alternative_explanation.strip()
                ),
                "updated_status": updated_status or "",
                "updated_evidence_set_id": updated_evidence_set_id,
                "updated_consumed_dependencies": normalized_updated_deps,
                "acknowledged_invalidation_ids": clean_ack_ids,
            }
        )

        clean_idem = idempotency_key.strip() if idempotency_key else None
        if clean_idem:
            existing = self.session.scalar(
                select(InterpretationChallenge).where(
                    InterpretationChallenge.corpus_id == corpus_id,
                    InterpretationChallenge.idempotency_key == clean_idem,
                )
            )
            if existing is not None:
                if existing.content_hash != content_hash:
                    raise InvestigationConflictError(
                        "idempotency_key_conflict",
                        f"idempotency_key '{clean_idem}' was already used with different payload.",
                    )
                return self._serialize_challenge(existing)

        resulting_rev: InterpretationRevision | None = None
        if create_superseding_revision:
            default_status_map = {
                "support": "accepted",
                "narrower_wording": "narrowed",
                "changed_interpretation": "accepted",
                "insufficient_evidence": "insufficient_evidence",
            }
            resulting_rev = self._create_superseding_revision_in_tx(
                corpus_id,
                interpretation_key=target.interpretation_key,
                predecessor_revision_id=target.id,
                evidence_set_id=updated_evidence_set_id or target.evidence_set_id,
                claim=updated_claim or target.claim,
                scope_statement=(
                    updated_scope_statement.strip()
                    if updated_scope_statement and updated_scope_statement.strip()
                    else target.scope_statement
                ),
                alternative_explanation=(
                    updated_alternative_explanation
                    if updated_alternative_explanation is not None
                    else target.alternative_explanation
                ),
                next_question=next_question.strip() or target.next_question,
                status=updated_status or default_status_map[outcome],
                producer_kind="human",
                reviewer=reviewer,
                consumed_dependencies=normalized_updated_deps,
                acknowledged_invalidation_ids=clean_ack_ids,
                idempotency_key=None,
            )

        challenge = InterpretationChallenge(
            corpus_id=corpus_id,
            interpretation_revision_id=target.id,
            outcome=outcome,
            contrary_evidence_set_id=contrary_evidence_set_id,
            rationale=clean_rationale,
            next_question=next_question.strip(),
            reviewer=reviewer.strip() or "operator",
            resulting_revision_id=resulting_rev.id if resulting_rev is not None else None,
            idempotency_key=clean_idem,
            content_hash=content_hash,
        )
        self.session.add(challenge)
        try:
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise InvestigationConflictError(
                "concurrent_write_conflict",
                "Concurrent challenge write or idempotency key conflict detected.",
            ) from exc
        self.session.refresh(challenge)
        return self._serialize_challenge(challenge)

    def _serialize_challenge(self, record: InterpretationChallenge) -> dict[str, Any]:
        return {
            "id": record.id,
            "corpus_id": record.corpus_id,
            "interpretation_revision_id": record.interpretation_revision_id,
            "outcome": record.outcome,
            "contrary_evidence_set_id": record.contrary_evidence_set_id,
            "rationale": record.rationale,
            "next_question": record.next_question,
            "reviewer": record.reviewer,
            "resulting_revision_id": record.resulting_revision_id,
            "content_hash": record.content_hash,
            "created_at": _format_dt(record.created_at),
        }

    # ------------------------------------------------------------------
    # Atomic DependencyInvalidation
    # ------------------------------------------------------------------

    def invalidate_dependency(
        self,
        corpus_id: str,
        *,
        dependency_type: str,
        dependency_key: str,
        previous_version_hash: str,
        new_version_hash: str,
        reason: str,
        actor: str = "operator",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        self._require_corpus(corpus_id)
        dep_type = dependency_type.strip()
        dep_key = dependency_key.strip()
        prev_hash = previous_version_hash.strip()
        new_hash = new_version_hash.strip()
        clean_reason = reason.strip()
        if not dep_type or not dep_key or not prev_hash or not new_hash:
            raise InvestigationValidationError(
                "dependency_type, dependency_key, previous_version_hash, and "
                "new_version_hash are required."
            )
        if prev_hash == new_hash:
            raise InvestigationValidationError(
                "new_version_hash must differ from previous_version_hash."
            )
        if not clean_reason:
            raise InvestigationValidationError("Invalidation reason must not be empty.")

        content_hash = _canonical_hash(
            {
                "corpus_id": corpus_id,
                "dependency_type": dep_type,
                "dependency_key": dep_key,
                "previous_version_hash": prev_hash,
                "new_version_hash": new_hash,
                "reason": clean_reason,
                "actor": actor.strip() or "operator",
            }
        )
        clean_idem = idempotency_key.strip() if idempotency_key else None
        if clean_idem:
            existing = self.session.scalar(
                select(DependencyInvalidation).where(
                    DependencyInvalidation.corpus_id == corpus_id,
                    DependencyInvalidation.idempotency_key == clean_idem,
                )
            )
            if existing is not None:
                if existing.content_hash != content_hash:
                    raise InvestigationConflictError(
                        "idempotency_key_conflict",
                        f"idempotency_key '{clean_idem}' was already used with different payload.",
                    )
                return self._serialize_invalidation(existing)

        # Identify affected live placements BEFORE inserting immutable DependencyInvalidation.
        rows = self.session.execute(
            select(InterpretationPlacement, InterpretationRevision)
            .join(
                InterpretationRevision,
                InterpretationRevision.id == InterpretationPlacement.active_revision_id,
            )
            .where(InterpretationPlacement.corpus_id == corpus_id)
        ).all()
        stale_placements: list[InterpretationPlacement] = []
        for placement, revision in rows:
            consumes_stale = any(
                dep.get("dependency_type") == dep_type
                and dep.get("dependency_key") == dep_key
                and dep.get("version_hash") != new_hash
                for dep in (revision.consumed_dependencies or [])
            )
            if consumes_stale:
                stale_placements.append(placement)

        prev_seq = self.session.scalar(
            select(DependencyInvalidation.sequence)
            .where(
                DependencyInvalidation.corpus_id == corpus_id,
                DependencyInvalidation.dependency_type == dep_type,
                DependencyInvalidation.dependency_key == dep_key,
            )
            .order_by(desc(DependencyInvalidation.sequence))
            .limit(1)
        )
        next_seq = (prev_seq or 0) + 1
        event_id = new_id()
        event = DependencyInvalidation(
            id=event_id,
            corpus_id=corpus_id,
            dependency_type=dep_type,
            dependency_key=dep_key,
            sequence=next_seq,
            previous_version_hash=prev_hash,
            new_version_hash=new_hash,
            reason=clean_reason,
            affected_placement_count=len(stale_placements),
            actor=actor.strip() or "operator",
            idempotency_key=clean_idem,
            content_hash=content_hash,
        )
        self.session.add(event)
        now = now_utc()
        for placement in stale_placements:
            placement.live_status = "pending_review"
            placement.invalidation_reason = clean_reason
            placement.invalidated_by_event_id = event_id
            placement.updated_at = now

        try:
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise InvestigationConflictError(
                "concurrent_write_conflict",
                "Concurrent invalidation sequence or idempotency conflict detected.",
            ) from exc
        self.session.refresh(event)
        return self._serialize_invalidation(event)

    def correct_participant_identity(
        self,
        corpus_id: str,
        participant_id: str,
        *,
        display_name: str,
        reason: str,
        actor: str = "operator",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """P0.2/P1.5 identity correction with atomic cross-view placement invalidation.

        Updates Participant.display_name, appends an immutable DependencyInvalidation
        for ('participant_identity', f'participant:{participant_id}'), and marks every
        dependent live placement (Group, People, Pair, Idea) pending_review while
        preserving historical EvidenceSet items and SavedInvestigation snapshots.
        """
        self._require_corpus(corpus_id)
        participant = self._require_participant(corpus_id, participant_id)
        clean_name = unicodedata.normalize("NFC", display_name).strip()
        clean_reason = unicodedata.normalize("NFC", reason).strip()
        clean_actor = unicodedata.normalize("NFC", actor).strip() or "operator"
        if not clean_name or len(clean_name) > 240:
            raise InvestigationValidationError(
                "display_name must be between 1 and 240 non-whitespace characters."
            )
        if not clean_reason:
            raise InvestigationValidationError("Correction reason must not be empty.")

        dep_type = "participant_identity"
        dep_key = f"participant:{participant.id}"
        content_hash = _canonical_hash(
            {
                "kind": "participant_identity_correction",
                "corpus_id": corpus_id,
                "participant_id": participant.id,
                "display_name": clean_name,
                "reason": clean_reason,
                "actor": clean_actor,
            }
        )
        clean_idem = idempotency_key.strip() if idempotency_key else None
        if clean_idem:
            existing = self.session.scalar(
                select(DependencyInvalidation).where(
                    DependencyInvalidation.corpus_id == corpus_id,
                    DependencyInvalidation.idempotency_key == clean_idem,
                )
            )
            if existing is not None:
                if existing.content_hash != content_hash:
                    raise InvestigationConflictError(
                        "idempotency_key_conflict",
                        f"idempotency_key '{clean_idem}' was already used with different payload.",
                    )
                return {
                    "participant": {
                        "id": participant.id,
                        "corpus_id": participant.corpus_id,
                        "display_name": clean_name,
                        "initials": _initials(clean_name),
                    },
                    "invalidation": self._serialize_invalidation(existing),
                    "affected_placement_count": existing.affected_placement_count,
                }

        if clean_name == unicodedata.normalize("NFC", participant.display_name).strip():
            raise InvestigationValidationError(
                "New display_name must differ from the current display_name."
            )

        prev_ev = self.session.scalar(
            select(DependencyInvalidation)
            .where(
                DependencyInvalidation.corpus_id == corpus_id,
                DependencyInvalidation.dependency_type == dep_type,
                DependencyInvalidation.dependency_key == dep_key,
            )
            .order_by(desc(DependencyInvalidation.sequence), desc(DependencyInvalidation.id))
            .limit(1)
        )
        next_seq = (prev_ev.sequence if prev_ev is not None else 0) + 1
        prev_hash = (
            prev_ev.new_version_hash
            if prev_ev is not None
            else _participant_identity_version_hash(
                corpus_id, participant.id, participant.display_name, 0
            )
        )
        new_hash = _participant_identity_version_hash(
            corpus_id, participant.id, clean_name, next_seq
        )

        # Group all live placements by interpretation_key so ANY claim referencing this
        # participant (via consumed_dependencies, subject_id, any placement, or EvidenceSet)
        # invalidates ALL shared placements of that interpretation atomically (no split-brain!).
        rows = self.session.execute(
            select(InterpretationPlacement, InterpretationRevision, EvidenceSet)
            .join(
                InterpretationRevision,
                InterpretationRevision.id == InterpretationPlacement.active_revision_id,
            )
            .outerjoin(EvidenceSet, EvidenceSet.id == InterpretationRevision.evidence_set_id)
            .where(InterpretationPlacement.corpus_id == corpus_id)
        ).all()

        placements_by_key: dict[str, list[InterpretationPlacement]] = {}
        affected_keys: set[str] = set()
        for placement, revision, ev_set in rows:
            placements_by_key.setdefault(placement.interpretation_key, []).append(placement)
            consumes_dep = any(
                dep.get("dependency_type") == dep_type
                and dep.get("dependency_key") == dep_key
                and dep.get("version_hash") != new_hash
                for dep in (revision.consumed_dependencies or [])
            )
            matches_placement_subject = (
                placement.view_type == "participant" and placement.subject_id == participant.id
            ) or (
                placement.view_type == "pair"
                and participant.id in (placement.subject_id or "").split(":")
            )
            matches_revision_subject = (
                revision.subject_type == "participant" and revision.subject_id == participant.id
            ) or (
                revision.subject_type == "pair"
                and participant.id in (revision.subject_id or "").split(":")
            )
            matches_evidence_sender = bool(
                ev_set is not None
                and any(item.get("sender_id") == participant.id for item in (ev_set.items or []))
            )
            if (
                consumes_dep
                or matches_placement_subject
                or matches_revision_subject
                or matches_evidence_sender
            ):
                affected_keys.add(placement.interpretation_key)

        stale_placements: list[InterpretationPlacement] = [
            pl for key in sorted(affected_keys) for pl in placements_by_key.get(key, [])
        ]

        event_id = new_id()
        event = DependencyInvalidation(
            id=event_id,
            corpus_id=corpus_id,
            dependency_type=dep_type,
            dependency_key=dep_key,
            sequence=next_seq,
            previous_version_hash=prev_hash,
            new_version_hash=new_hash,
            reason=clean_reason,
            affected_placement_count=len(stale_placements),
            actor=clean_actor,
            idempotency_key=clean_idem,
            content_hash=content_hash,
        )
        self.session.add(event)
        participant.display_name = clean_name
        now = now_utc()
        for placement in stale_placements:
            placement.live_status = "pending_review"
            placement.invalidation_reason = clean_reason
            placement.invalidated_by_event_id = event_id
            placement.updated_at = now

        try:
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise InvestigationConflictError(
                "concurrent_write_conflict",
                "Concurrent identity correction sequence or idempotency conflict detected.",
            ) from exc
        self.session.refresh(participant)
        self.session.refresh(event)
        return {
            "participant": {
                "id": participant.id,
                "corpus_id": participant.corpus_id,
                "display_name": participant.display_name,
                "initials": _initials(participant.display_name),
            },
            "invalidation": self._serialize_invalidation(event),
            "affected_placement_count": len(stale_placements),
        }

    def _serialize_invalidation(self, record: DependencyInvalidation) -> dict[str, Any]:
        return {
            "id": record.id,
            "corpus_id": record.corpus_id,
            "dependency_type": record.dependency_type,
            "dependency_key": record.dependency_key,
            "previous_version_hash": record.previous_version_hash,
            "new_version_hash": record.new_version_hash,
            "reason": record.reason,
            "affected_placement_count": record.affected_placement_count,
            "actor": record.actor,
            "content_hash": record.content_hash,
            "created_at": _format_dt(record.created_at),
        }

    # ------------------------------------------------------------------
    # Live Claims Read (Group & People views with read-time revalidation)
    # ------------------------------------------------------------------

    def _preload_serialization_context(
        self,
        corpus_id: str,
        *,
        revision_ids: list[str],
        interpretation_keys: list[str],
        extra_evidence_set_ids: list[str] | None = None,
        extra_comparison_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Batch-load entities for serializing live claims & saved investigations in O(1) SQL."""
        revisions_by_id: dict[str, InterpretationRevision] = {}
        uniq_rev_ids = list(dict.fromkeys(r for r in revision_ids if r))
        for idx in range(0, len(uniq_rev_ids), 500):
            chunk = uniq_rev_ids[idx : idx + 500]
            for rev in self.session.scalars(
                select(InterpretationRevision).where(InterpretationRevision.id.in_(chunk))
            ).all():
                revisions_by_id[rev.id] = rev

        all_keys = list(
            dict.fromkeys(
                [k for k in interpretation_keys if k]
                + [r.interpretation_key for r in revisions_by_id.values()]
            )
        )

        placements_by_key: dict[str, list[InterpretationPlacement]] = {}
        history_by_key: dict[str, list[InterpretationRevision]] = {}
        refresh_opts = {} if has_uncommitted_writes(self.session) else {"populate_existing": True}
        for idx in range(0, len(all_keys), 500):
            chunk = all_keys[idx : idx + 500]
            for pl in self.session.scalars(
                select(InterpretationPlacement)
                .where(
                    InterpretationPlacement.corpus_id == corpus_id,
                    InterpretationPlacement.interpretation_key.in_(chunk),
                )
                .order_by(
                    InterpretationPlacement.view_type.asc(),
                    InterpretationPlacement.subject_key.asc(),
                    InterpretationPlacement.lens.asc(),
                )
                .execution_options(**refresh_opts)
            ).all():
                placements_by_key.setdefault(pl.interpretation_key, []).append(pl)
            for rev in self.session.scalars(
                select(InterpretationRevision)
                .where(
                    InterpretationRevision.corpus_id == corpus_id,
                    InterpretationRevision.interpretation_key.in_(chunk),
                )
                .order_by(InterpretationRevision.version.asc())
            ).all():
                history_by_key.setdefault(rev.interpretation_key, []).append(rev)
                revisions_by_id.setdefault(rev.id, rev)

        # Ensure active revisions referenced by sibling placements are also loaded
        missing_active_rev_ids = list(
            dict.fromkeys(
                pl.active_revision_id
                for pls in placements_by_key.values()
                for pl in pls
                if pl.active_revision_id and pl.active_revision_id not in revisions_by_id
            )
        )
        for idx in range(0, len(missing_active_rev_ids), 500):
            chunk = missing_active_rev_ids[idx : idx + 500]
            for rev in self.session.scalars(
                select(InterpretationRevision).where(InterpretationRevision.id.in_(chunk))
            ).all():
                revisions_by_id[rev.id] = rev

        ev_ids = list(
            dict.fromkeys(
                [r.evidence_set_id for r in revisions_by_id.values() if r.evidence_set_id]
                + [eid for eid in (extra_evidence_set_ids or []) if eid]
            )
        )
        evidence_sets_by_id: dict[str, EvidenceSet] = {}
        for idx in range(0, len(ev_ids), 500):
            chunk = ev_ids[idx : idx + 500]
            for ev in self.session.scalars(
                select(EvidenceSet).where(EvidenceSet.id.in_(chunk))
            ).all():
                evidence_sets_by_id[ev.id] = ev

        cmp_ids = list(
            dict.fromkeys(
                [r.comparison_id for r in revisions_by_id.values() if r.comparison_id]
                + [cid for cid in (extra_comparison_ids or []) if cid]
            )
        )
        comparisons_by_id: dict[str, ComparisonArtifact] = {}
        for idx in range(0, len(cmp_ids), 500):
            chunk = cmp_ids[idx : idx + 500]
            for cmp_row in self.session.scalars(
                select(ComparisonArtifact).where(ComparisonArtifact.id.in_(chunk))
            ).all():
                comparisons_by_id[cmp_row.id] = cmp_row

        challenges_by_rev_id: dict[str, list[InterpretationChallenge]] = {}
        all_target_rev_ids = list(dict.fromkeys(uniq_rev_ids))
        for idx in range(0, len(all_target_rev_ids), 500):
            chunk = all_target_rev_ids[idx : idx + 500]
            for ch in self.session.scalars(
                select(InterpretationChallenge)
                .where(InterpretationChallenge.interpretation_revision_id.in_(chunk))
                .order_by(
                    InterpretationChallenge.created_at.asc(),
                    InterpretationChallenge.id.asc(),
                )
            ).all():
                challenges_by_rev_id.setdefault(ch.interpretation_revision_id, []).append(ch)

        return {
            "revisions_by_id": revisions_by_id,
            "placements_by_key": placements_by_key,
            "history_by_key": history_by_key,
            "evidence_sets_by_id": evidence_sets_by_id,
            "comparisons_by_id": comparisons_by_id,
            "challenges_by_rev_id": challenges_by_rev_id,
        }

    def list_live_claims(
        self,
        corpus_id: str,
        *,
        view_type: str | None = None,
        subject_id: str | None = None,
        lens: str | None = None,
        preloaded_participants: list[Any] | None = None,
    ) -> dict[str, Any]:
        self._require_corpus(corpus_id)
        if view_type is not None and view_type not in VALID_SUBJECT_TYPES:
            raise InvestigationValidationError(f"Unsupported view_type '{view_type}'.")
        if lens is not None and lens not in VALID_LENSES:
            raise InvestigationValidationError(f"Unsupported lens '{lens}'.")
        if view_type == "group" and subject_id is not None:
            raise InvestigationValidationError("Group live claims must not specify subject_id.")
        if view_type == "participant" and subject_id is not None:
            self._require_participant(corpus_id, subject_id)
        if view_type == "pair" and subject_id is not None:
            self._require_pair(corpus_id, subject_id)

        # Gather all placements in corpus (for available_lenses and subjects metadata)
        base_stmt = select(InterpretationPlacement).where(
            InterpretationPlacement.corpus_id == corpus_id
        )
        if view_type is not None:
            base_stmt = base_stmt.where(InterpretationPlacement.view_type == view_type)
        if subject_id is not None:
            base_stmt = base_stmt.where(InterpretationPlacement.subject_key == subject_id)

        # Refresh clean InterpretationPlacement rows when the session has no uncommitted
        # writes so a stale identity-map entry can never publish superseded versions.
        if not has_uncommitted_writes(self.session):
            base_stmt = base_stmt.execution_options(populate_existing=True)
        all_subject_placements = self.session.scalars(base_stmt).all()
        lens_counts: dict[str, int] = {}
        for placement in all_subject_placements:
            if placement.lens:
                lens_counts[placement.lens] = lens_counts.get(placement.lens, 0) + 1
        available_lenses = sorted(lens_counts.keys())

        filtered_placements = [
            p for p in all_subject_placements if lens is None or p.lens == lens
        ]
        filtered_placements.sort(key=lambda p: (p.updated_at, p.id), reverse=True)

        if filtered_placements:
            latest_events = self._latest_invalidations_by_key(corpus_id)
            preload = self._preload_serialization_context(
                corpus_id,
                revision_ids=[p.active_revision_id for p in filtered_placements],
                interpretation_keys=[p.interpretation_key for p in filtered_placements],
            )
            items = [
                self._serialize_live_placement(placement, latest_events, preload=preload)
                for placement in filtered_placements
            ]
        else:
            items = []

        if preloaded_participants is not None:
            participant_items = [
                {
                    "id": p.id,
                    "display_name": p.display_name,
                    "initials": _initials(p.display_name),
                }
                for p in preloaded_participants
            ]
        else:
            part_rows = self.session.execute(
                select(Participant.id, Participant.display_name)
                .where(Participant.corpus_id == corpus_id)
                .order_by(Participant.display_name.asc(), Participant.id.asc())
            ).all()
            participant_items = [
                {
                    "id": pid,
                    "display_name": display_name,
                    "initials": _initials(display_name),
                }
                for pid, display_name in part_rows
            ]

        return {
            "corpus_id": corpus_id,
            "view_type": view_type,
            "subject_id": subject_id,
            "lens": lens,
            "available_lenses": available_lenses,
            "lens_counts": lens_counts,
            "all_lenses": [
                "intellectual",
                "social",
                "relational",
                "cultural",
                "personal",
                "historical",
            ],
            "participants": participant_items,
            "items": items,
        }

    def _serialize_live_placement(
        self,
        placement: InterpretationPlacement,
        latest_events: dict[tuple[str, str], DependencyInvalidation],
        *,
        preload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if preload is not None:
            revision = preload["revisions_by_id"].get(placement.active_revision_id)
        else:
            revision = self.session.get(InterpretationRevision, placement.active_revision_id)
        if revision is None:
            raise InvestigationNotFoundError(
                f"Active revision '{placement.active_revision_id}' missing."
            )
        if preload is not None:
            all_placements = preload["placements_by_key"].get(placement.interpretation_key, [])
            ev_set = preload["evidence_sets_by_id"].get(revision.evidence_set_id)
        else:
            all_placements = self.session.scalars(
                select(InterpretationPlacement)
                .where(
                    InterpretationPlacement.corpus_id == placement.corpus_id,
                    InterpretationPlacement.interpretation_key == placement.interpretation_key,
                )
                .order_by(
                    InterpretationPlacement.view_type.asc(),
                    InterpretationPlacement.subject_key.asc(),
                    InterpretationPlacement.lens.asc(),
                )
            ).all()
            ev_set = self.session.get(EvidenceSet, revision.evidence_set_id)
        effective_deps = self._effective_dependencies_for_evaluation(
            consumed_dependencies=revision.consumed_dependencies or [],
            subject_type=revision.subject_type,
            subject_id=revision.subject_id,
            placements=list(all_placements),
            evidence_items=ev_set.items if ev_set is not None else [],
            latest_events=latest_events,
        )
        # Revalidate on read so stale claims can NEVER be served as current!
        live_status, eval_reason, eval_event_id, pending_event_ids = (
            self._evaluate_dependencies_detailed(
                placement.corpus_id,
                effective_deps,
                latest_events,
            )
        )
        effective_status = (
            "pending_review"
            if live_status == "pending_review" or placement.live_status == "pending_review"
            else "current"
        )
        effective_reason = eval_reason or placement.invalidation_reason
        if (
            placement.live_status == "pending_review"
            and placement.invalidated_by_event_id
            and placement.invalidated_by_event_id not in pending_event_ids
        ):
            pending_event_ids.append(placement.invalidated_by_event_id)

        bundle = self._serialize_revision_bundle(revision, preload=preload)
        return {
            "placement_id": placement.id,
            "interpretation_key": placement.interpretation_key,
            "view_type": placement.view_type,
            "subject_id": placement.subject_id,
            "lens": placement.lens,
            "live_status": effective_status,
            "invalidation_reason": effective_reason,
            "invalidated_by_event_id": eval_event_id or placement.invalidated_by_event_id,
            "pending_invalidation_event_ids": pending_event_ids,
            "updated_at": _format_dt(placement.updated_at),
            "shared_placements": [
                {
                    "placement_id": sp.id,
                    "view_type": sp.view_type,
                    "subject_id": sp.subject_id,
                    "lens": sp.lens,
                    "live_status": (
                        "pending_review"
                        if live_status == "pending_review" or sp.live_status == "pending_review"
                        else "current"
                    ),
                }
                for sp in all_placements
            ],
            **bundle,
        }

    def _serialize_revision_bundle(
        self,
        revision: InterpretationRevision,
        *,
        max_version: int | None = None,
        as_of_created_at: datetime | None = None,
        preload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if preload is not None:
            evidence_set = preload["evidence_sets_by_id"].get(revision.evidence_set_id)
            comparison = (
                preload["comparisons_by_id"].get(revision.comparison_id)
                if revision.comparison_id
                else None
            )
            challenges = list(preload["challenges_by_rev_id"].get(revision.id, []))
            history_all = preload["history_by_key"].get(revision.interpretation_key, [])
            history = (
                [h for h in history_all if h.version <= max_version]
                if max_version is not None
                else history_all
            )
        else:
            evidence_set = self.session.get(EvidenceSet, revision.evidence_set_id)
            comparison = (
                self.session.get(ComparisonArtifact, revision.comparison_id)
                if revision.comparison_id
                else None
            )
            challenges = list(
                self.session.scalars(
                    select(InterpretationChallenge)
                    .where(InterpretationChallenge.interpretation_revision_id == revision.id)
                    .order_by(
                        InterpretationChallenge.created_at.asc(),
                        InterpretationChallenge.id.asc(),
                    )
                ).all()
            )
            history_stmt = select(InterpretationRevision).where(
                InterpretationRevision.corpus_id == revision.corpus_id,
                InterpretationRevision.interpretation_key == revision.interpretation_key,
            )
            if max_version is not None:
                history_stmt = history_stmt.where(InterpretationRevision.version <= max_version)
            history = self.session.scalars(
                history_stmt.order_by(InterpretationRevision.version.asc())
            ).all()
        if as_of_created_at is not None:
            cutoff = _as_utc(as_of_created_at)
            challenges = [c for c in challenges if _as_utc(c.created_at) <= cutoff]
        return {
            "revision": {
                "id": revision.id,
                "corpus_id": revision.corpus_id,
                "snapshot_id": revision.snapshot_id,
                "interpretation_key": revision.interpretation_key,
                "version": revision.version,
                "predecessor_id": revision.predecessor_id,
                "evidence_set_id": revision.evidence_set_id,
                "comparison_id": revision.comparison_id,
                "lens": revision.lens,
                "subject_type": revision.subject_type,
                "subject_id": revision.subject_id,
                "claim": revision.claim,
                "scope_statement": revision.scope_statement,
                "alternative_explanation": revision.alternative_explanation,
                "next_question": revision.next_question,
                "status": revision.status,
                "producer_kind": revision.producer_kind,
                "reviewer": revision.reviewer,
                "consumed_dependencies": revision.consumed_dependencies,
                "content_hash": revision.content_hash,
                "created_at": _format_dt(revision.created_at),
            },
            "evidence_set": (
                self._serialize_evidence_set(evidence_set) if evidence_set is not None else None
            ),
            "comparison": (
                self._serialize_comparison(comparison) if comparison is not None else None
            ),
            "challenges": [self._serialize_challenge(c) for c in challenges],
            "revision_history": [
                {
                    "id": h.id,
                    "version": h.version,
                    "status": h.status,
                    "claim": h.claim,
                    "reviewer": h.reviewer,
                    "created_at": _format_dt(h.created_at),
                }
                for h in history
            ],
        }

    # ------------------------------------------------------------------
    # SavedInvestigation (Immutable historical snapshot & revision replay)
    # ------------------------------------------------------------------

    def create_saved_investigation(
        self,
        corpus_id: str,
        *,
        title: str,
        question: str,
        pinned_snapshot_id: str,
        pinned_interpretation_revision_ids: list[str],
        pinned_evidence_set_ids: list[str] | None = None,
        pinned_comparison_ids: list[str] | None = None,
        scope: dict[str, Any] | None = None,
        notes: str = "",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        self._require_corpus(corpus_id)
        snapshot = self._require_snapshot(corpus_id, pinned_snapshot_id)
        clean_title = title.strip()
        clean_question = question.strip()
        if not clean_title:
            raise InvestigationValidationError("SavedInvestigation title must not be empty.")
        if not clean_question:
            raise InvestigationValidationError("SavedInvestigation question must not be empty.")
        if not pinned_interpretation_revision_ids:
            raise InvestigationValidationError(
                "SavedInvestigation requires at least one pinned interpretation revision."
            )

        rev_ids: list[str] = []
        ev_ids: list[str] = []
        cmp_ids: list[str] = []

        for rid in dict.fromkeys(pinned_interpretation_revision_ids):
            rev = self.session.scalar(
                select(InterpretationRevision).where(
                    InterpretationRevision.id == rid,
                    InterpretationRevision.corpus_id == corpus_id,
                )
            )
            if rev is None:
                raise InvestigationNotFoundError(
                    f"InterpretationRevision '{rid}' not found in corpus '{corpus_id}'."
                )
            if rev.snapshot_id != snapshot.id:
                raise InvestigationConflictError(
                    "snapshot_mismatch",
                    f"InterpretationRevision '{rid}' belongs to snapshot "
                    f"'{rev.snapshot_id}', not pinned snapshot '{snapshot.id}'.",
                )
            rev_ids.append(rev.id)
            if rev.evidence_set_id not in ev_ids:
                ev_ids.append(rev.evidence_set_id)
            if rev.comparison_id and rev.comparison_id not in cmp_ids:
                cmp_ids.append(rev.comparison_id)

        for eid in dict.fromkeys(pinned_evidence_set_ids or []):
            ev = self.session.scalar(
                select(EvidenceSet).where(
                    EvidenceSet.id == eid,
                    EvidenceSet.corpus_id == corpus_id,
                )
            )
            if ev is None:
                raise InvestigationNotFoundError(
                    f"EvidenceSet '{eid}' not found in corpus '{corpus_id}'."
                )
            if ev.snapshot_id != snapshot.id:
                raise InvestigationConflictError(
                    "snapshot_mismatch",
                    f"EvidenceSet '{eid}' belongs to snapshot '{ev.snapshot_id}', "
                    f"not pinned snapshot '{snapshot.id}'.",
                )
            if ev.id not in ev_ids:
                ev_ids.append(ev.id)

        for cid in dict.fromkeys(pinned_comparison_ids or []):
            cmp_row = self.session.scalar(
                select(ComparisonArtifact).where(
                    ComparisonArtifact.id == cid,
                    ComparisonArtifact.corpus_id == corpus_id,
                )
            )
            if cmp_row is None:
                raise InvestigationNotFoundError(
                    f"ComparisonArtifact '{cid}' not found in corpus '{corpus_id}'."
                )
            if cmp_row.snapshot_id != snapshot.id:
                raise InvestigationConflictError(
                    "snapshot_mismatch",
                    f"ComparisonArtifact '{cid}' belongs to snapshot "
                    f"'{cmp_row.snapshot_id}', not pinned snapshot '{snapshot.id}'.",
                )
            if cmp_row.id not in cmp_ids:
                cmp_ids.append(cmp_row.id)

        scope_payload = dict(scope or {})
        content_hash = _canonical_hash(
            {
                "corpus_id": corpus_id,
                "title": clean_title,
                "question": clean_question,
                "scope": scope_payload,
                "pinned_snapshot_id": snapshot.id,
                "pinned_interpretation_revision_ids": rev_ids,
                "pinned_evidence_set_ids": ev_ids,
                "pinned_comparison_ids": cmp_ids,
                "notes": notes.strip(),
            }
        )
        clean_idem = idempotency_key.strip() if idempotency_key else None
        if clean_idem:
            existing = self.session.scalar(
                select(SavedInvestigation).where(
                    SavedInvestigation.corpus_id == corpus_id,
                    SavedInvestigation.idempotency_key == clean_idem,
                )
            )
            if existing is not None:
                if existing.content_hash != content_hash:
                    raise InvestigationConflictError(
                        "idempotency_key_conflict",
                        f"idempotency_key '{clean_idem}' was already used with different payload.",
                    )
                return self._serialize_saved_investigation(existing)

        saved = SavedInvestigation(
            corpus_id=corpus_id,
            title=clean_title,
            question=clean_question,
            scope=scope_payload,
            pinned_snapshot_id=snapshot.id,
            pinned_interpretation_revision_ids=rev_ids,
            pinned_evidence_set_ids=ev_ids,
            pinned_comparison_ids=cmp_ids,
            notes=notes.strip(),
            idempotency_key=clean_idem,
            content_hash=content_hash,
        )
        self.session.add(saved)
        try:
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise InvestigationConflictError(
                "concurrent_write_conflict",
                "Concurrent SavedInvestigation write or idempotency key conflict detected.",
            ) from exc
        self.session.refresh(saved)
        return self._serialize_saved_investigation(saved)

    def list_saved_investigations(
        self,
        corpus_id: str,
        *,
        summary: bool = False,
    ) -> list[dict[str, Any]]:
        self._require_corpus(corpus_id)
        rows = self.session.scalars(
            select(SavedInvestigation)
            .where(SavedInvestigation.corpus_id == corpus_id)
            .order_by(desc(SavedInvestigation.created_at), desc(SavedInvestigation.id))
        ).all()
        if not rows:
            return []
        snap_ids = list(dict.fromkeys(r.pinned_snapshot_id for r in rows if r.pinned_snapshot_id))
        snaps_by_id: dict[str, CorpusSnapshot] = {}
        for start in range(0, len(snap_ids), 400):
            chunk = snap_ids[start : start + 400]
            for s in self.session.scalars(
                select(CorpusSnapshot).where(CorpusSnapshot.id.in_(chunk))
            ).all():
                snaps_by_id[s.id] = s
        latest_snap = self._latest_snapshot(corpus_id)
        if summary:
            return self._serialize_saved_investigation_summaries(
                corpus_id,
                rows,
                snaps_by_id=snaps_by_id,
                latest_snap=latest_snap,
            )
        latest_events = self._latest_invalidations_by_key(corpus_id)
        preload = self._preload_serialization_context(
            corpus_id,
            revision_ids=[
                rid for r in rows for rid in (r.pinned_interpretation_revision_ids or [])
            ],
            interpretation_keys=[],
            extra_evidence_set_ids=[
                eid for r in rows for eid in (r.pinned_evidence_set_ids or [])
            ],
            extra_comparison_ids=[
                cid for r in rows for cid in (r.pinned_comparison_ids or [])
            ],
        )
        return [
            self._serialize_saved_investigation(
                r,
                snaps_by_id=snaps_by_id,
                latest_snap=latest_snap,
                latest_events=latest_events,
                preload=preload,
            )
            for r in rows
        ]

    def _serialize_saved_investigation_summaries(
        self,
        corpus_id: str,
        rows: list[SavedInvestigation],
        *,
        snaps_by_id: dict[str, CorpusSnapshot],
        latest_snap: CorpusSnapshot | None,
    ) -> list[dict[str, Any]]:
        """Lightweight sidebar summary list without hydrating evidence sets or full revisions."""
        all_rev_ids = list(
            dict.fromkeys(
                rid for r in rows for rid in (r.pinned_interpretation_revision_ids or [])
            )
        )
        rev_key_and_ver: dict[str, tuple[str, int]] = {}
        for start in range(0, len(all_rev_ids), 400):
            chunk = all_rev_ids[start : start + 400]
            for rid, ikey, ver in self.session.execute(
                select(
                    InterpretationRevision.id,
                    InterpretationRevision.interpretation_key,
                    InterpretationRevision.version,
                ).where(
                    InterpretationRevision.corpus_id == corpus_id,
                    InterpretationRevision.id.in_(chunk),
                )
            ).all():
                rev_key_and_ver[rid] = (ikey, int(ver))

        keys = list(dict.fromkeys(ikey for ikey, _ in rev_key_and_ver.values()))
        max_ver_by_key: dict[str, int] = {}
        pending_keys: set[str] = set()
        for start in range(0, len(keys), 400):
            chunk = keys[start : start + 400]
            for ikey, max_ver in self.session.execute(
                select(
                    InterpretationRevision.interpretation_key,
                    func.max(InterpretationRevision.version),
                )
                .where(
                    InterpretationRevision.corpus_id == corpus_id,
                    InterpretationRevision.interpretation_key.in_(chunk),
                )
                .group_by(InterpretationRevision.interpretation_key)
            ).all():
                max_ver_by_key[ikey] = int(max_ver or 0)
            for ikey in self.session.scalars(
                select(InterpretationPlacement.interpretation_key)
                .where(
                    InterpretationPlacement.corpus_id == corpus_id,
                    InterpretationPlacement.interpretation_key.in_(chunk),
                    InterpretationPlacement.live_status == "pending_review",
                )
                .distinct()
            ).all():
                pending_keys.add(ikey)

        summaries: list[dict[str, Any]] = []
        for saved in rows:
            pinned_snap = snaps_by_id.get(saved.pinned_snapshot_id)
            newer_snapshot_available = bool(
                latest_snap is not None and latest_snap.id != saved.pinned_snapshot_id
            )
            pinned_rids = [
                rid
                for rid in (saved.pinned_interpretation_revision_ids or [])
                if rid in rev_key_and_ver
            ]
            any_live_changed = False
            for rid in pinned_rids:
                ikey, ver = rev_key_and_ver[rid]
                if max_ver_by_key.get(ikey, ver) > ver or ikey in pending_keys:
                    any_live_changed = True
                    break
            summaries.append(
                {
                    "id": saved.id,
                    "corpus_id": saved.corpus_id,
                    "title": saved.title,
                    "question": saved.question,
                    "scope": saved.scope or {},
                    "notes": saved.notes,
                    "pinned_snapshot_id": saved.pinned_snapshot_id,
                    "pinned_snapshot_manifest_hash": (
                        pinned_snap.manifest_hash if pinned_snap else None
                    ),
                    "latest_snapshot_id": latest_snap.id if latest_snap else None,
                    "newer_snapshot_available": newer_snapshot_available,
                    "pinned_revisions_count": len(pinned_rids),
                    "pinned_evidence_sets_count": len(saved.pinned_evidence_set_ids or []),
                    "pinned_comparisons_count": len(saved.pinned_comparison_ids or []),
                    "live_claim_status_changed": any_live_changed,
                    "created_at": _format_dt(saved.created_at),
                }
            )
        return summaries

    def get_saved_investigation(self, corpus_id: str, investigation_id: str) -> dict[str, Any]:
        self._require_corpus(corpus_id)
        saved = self.session.scalar(
            select(SavedInvestigation).where(
                SavedInvestigation.id == investigation_id,
                SavedInvestigation.corpus_id == corpus_id,
            )
        )
        if saved is None:
            raise InvestigationNotFoundError(
                f"SavedInvestigation '{investigation_id}' not found in corpus '{corpus_id}'."
            )
        preload = self._preload_serialization_context(
            corpus_id,
            revision_ids=list(saved.pinned_interpretation_revision_ids or []),
            interpretation_keys=[],
            extra_evidence_set_ids=list(saved.pinned_evidence_set_ids or []),
            extra_comparison_ids=list(saved.pinned_comparison_ids or []),
        )
        return self._serialize_saved_investigation(saved, preload=preload)

    def _serialize_saved_investigation(
        self,
        saved: SavedInvestigation,
        *,
        snaps_by_id: dict[str, CorpusSnapshot] | None = None,
        latest_snap: CorpusSnapshot | None = None,
        latest_events: dict[tuple[str, str], DependencyInvalidation] | None = None,
        preload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        pinned_snap = (
            snaps_by_id.get(saved.pinned_snapshot_id)
            if snaps_by_id is not None
            else self.session.get(CorpusSnapshot, saved.pinned_snapshot_id)
        )
        resolved_latest_snap = (
            latest_snap if snaps_by_id is not None else self._latest_snapshot(saved.corpus_id)
        )
        newer_snapshot_available = bool(
            resolved_latest_snap is not None
            and resolved_latest_snap.id != saved.pinned_snapshot_id
        )
        resolved_events = (
            latest_events
            if latest_events is not None
            else self._latest_invalidations_by_key(saved.corpus_id)
        )

        pinned_revisions: list[dict[str, Any]] = []
        any_live_changed = False
        for rid in saved.pinned_interpretation_revision_ids:
            rev = (
                preload["revisions_by_id"].get(rid)
                if preload is not None
                else self.session.get(InterpretationRevision, rid)
            )
            if rev is None:
                continue
            bundle = self._serialize_revision_bundle(
                rev,
                max_version=rev.version,
                as_of_created_at=saved.created_at,
                preload=preload,
            )
            if preload is not None:
                key_history = preload["history_by_key"].get(rev.interpretation_key, [])
                latest_rev = key_history[-1] if key_history else rev
                placements = preload["placements_by_key"].get(rev.interpretation_key, [])
            else:
                latest_rev = self.session.scalar(
                    select(InterpretationRevision)
                    .where(
                        InterpretationRevision.corpus_id == saved.corpus_id,
                        InterpretationRevision.interpretation_key == rev.interpretation_key,
                    )
                    .order_by(desc(InterpretationRevision.version))
                    .limit(1)
                )
                placements = self.session.scalars(
                    select(InterpretationPlacement).where(
                        InterpretationPlacement.corpus_id == saved.corpus_id,
                        InterpretationPlacement.interpretation_key == rev.interpretation_key,
                    )
                ).all()
            live_statuses: list[str] = []
            live_reasons: list[str] = []
            for pl in placements:
                active_rev = (
                    preload["revisions_by_id"].get(pl.active_revision_id)
                    if preload is not None
                    else self.session.get(InterpretationRevision, pl.active_revision_id)
                )
                active_ev = (
                    (
                        preload["evidence_sets_by_id"].get(active_rev.evidence_set_id)
                        if preload is not None
                        else self.session.get(EvidenceSet, active_rev.evidence_set_id)
                    )
                    if active_rev is not None
                    else None
                )
                eff_deps = (
                    self._effective_dependencies_for_evaluation(
                        consumed_dependencies=active_rev.consumed_dependencies or [],
                        subject_type=active_rev.subject_type,
                        subject_id=active_rev.subject_id,
                        placements=list(placements),
                        evidence_items=active_ev.items if active_ev is not None else [],
                        latest_events=resolved_events,
                    )
                    if active_rev is not None
                    else []
                )
                eval_status, eval_reason, _ = self._evaluate_dependencies(
                    saved.corpus_id,
                    eff_deps,
                    resolved_events,
                )
                eff = (
                    "pending_review"
                    if eval_status == "pending_review" or pl.live_status == "pending_review"
                    else "current"
                )
                live_statuses.append(eff)
                if eval_reason or pl.invalidation_reason:
                    live_reasons.append(eval_reason or pl.invalidation_reason or "")
            superseded_in_live = bool(latest_rev is not None and latest_rev.id != rev.id)
            pending_in_live = "pending_review" in live_statuses
            if superseded_in_live or pending_in_live:
                any_live_changed = True
            pinned_revisions.append(
                {
                    **bundle,
                    "live_state": {
                        "latest_revision_id": latest_rev.id if latest_rev else rev.id,
                        "latest_version": latest_rev.version if latest_rev else rev.version,
                        "superseded_in_live": superseded_in_live,
                        "pending_review_in_live": pending_in_live,
                        "live_statuses": sorted(set(live_statuses)),
                        "live_invalidation_reasons": list(dict.fromkeys(live_reasons)),
                    },
                }
            )

        pinned_evidence_sets = [
            self._serialize_evidence_set(ev)
            for eid in saved.pinned_evidence_set_ids
            if (
                ev := (
                    preload["evidence_sets_by_id"].get(eid)
                    if preload is not None
                    else self.session.get(EvidenceSet, eid)
                )
            )
            is not None
        ]
        pinned_comparisons = [
            self._serialize_comparison(cmp_row)
            for cid in saved.pinned_comparison_ids
            if (
                cmp_row := (
                    preload["comparisons_by_id"].get(cid)
                    if preload is not None
                    else self.session.get(ComparisonArtifact, cid)
                )
            )
            is not None
        ]

        return {
            "id": saved.id,
            "corpus_id": saved.corpus_id,
            "title": saved.title,
            "question": saved.question,
            "scope": saved.scope,
            "notes": saved.notes,
            "pinned_snapshot_id": saved.pinned_snapshot_id,
            "pinned_snapshot_manifest_hash": (
                pinned_snap.manifest_hash if pinned_snap is not None else ""
            ),
            "latest_snapshot_id": (
                resolved_latest_snap.id if resolved_latest_snap is not None else None
            ),
            "newer_snapshot_available": newer_snapshot_available,
            "live_claim_status_changed": any_live_changed,
            "pinned_revisions": pinned_revisions,
            "pinned_evidence_sets": pinned_evidence_sets,
            "pinned_comparisons": pinned_comparisons,
            "content_hash": saved.content_hash,
            "created_at": _format_dt(saved.created_at),
        }

    # ------------------------------------------------------------------
    # P2.1 Saved Investigation Diff & Refresh ("Explain what changed")
    # ------------------------------------------------------------------

    def diff_saved_investigation(
        self,
        corpus_id: str,
        investigation_id: str,
        *,
        target_snapshot_id: str | None = None,
    ) -> dict[str, Any]:
        """Compute structured P2.1 diff for a SavedInvestigation vs target snapshot & reviews."""
        self._require_corpus(corpus_id)
        saved = self.session.scalar(
            select(SavedInvestigation).where(
                SavedInvestigation.id == investigation_id,
                SavedInvestigation.corpus_id == corpus_id,
            )
        )
        if saved is None:
            raise InvestigationNotFoundError(
                f"SavedInvestigation '{investigation_id}' not found in corpus '{corpus_id}'."
            )
        pinned_snap = self._require_snapshot(corpus_id, saved.pinned_snapshot_id)
        target_snap = (
            self._require_snapshot(corpus_id, target_snapshot_id)
            if target_snapshot_id
            else (self._latest_snapshot(corpus_id) or pinned_snap)
        )
        snapshot_changed = target_snap.id != pinned_snap.id
        message_count_delta = target_snap.message_count - pinned_snap.message_count
        new_message_delta = max(0, message_count_delta)

        # Batch-load pinned revisions & evidence sets first so we only look up
        # SnapshotMessageRevision rows for the concrete anchor message_ids (not all 100k+ rows!).
        pinned_rev_ids = list(dict.fromkeys(saved.pinned_interpretation_revision_ids or []))
        pinned_revs_by_id: dict[str, InterpretationRevision] = {}
        for idx in range(0, len(pinned_rev_ids), 500):
            chunk = pinned_rev_ids[idx : idx + 500]
            for rev in self.session.scalars(
                select(InterpretationRevision).where(InterpretationRevision.id.in_(chunk))
            ).all():
                pinned_revs_by_id[rev.id] = rev

        pinned_ev_ids = list(
            dict.fromkeys(
                rev.evidence_set_id
                for rev in pinned_revs_by_id.values()
                if rev.evidence_set_id
            )
        )
        pinned_evs_by_id: dict[str, EvidenceSet] = {}
        for idx in range(0, len(pinned_ev_ids), 500):
            chunk = pinned_ev_ids[idx : idx + 500]
            for ev in self.session.scalars(
                select(EvidenceSet).where(EvidenceSet.id.in_(chunk))
            ).all():
                pinned_evs_by_id[ev.id] = ev

        # Build targeted lookup of target snapshot message -> revision for anchor messages only
        target_rev_by_msg: dict[str, str] = {}
        if snapshot_changed:
            anchor_msg_ids: list[str] = []
            for ev in pinned_evs_by_id.values():
                for item in ev.items or []:
                    raw_mid = item.get("message_id")
                    if isinstance(raw_mid, str) and raw_mid.strip():
                        anchor_msg_ids.append(raw_mid.strip())
            uniq_anchors = list(dict.fromkeys(anchor_msg_ids))
            for idx in range(0, len(uniq_anchors), 500):
                chunk = uniq_anchors[idx : idx + 500]
                rows = self.session.execute(
                    select(
                        SnapshotMessageRevision.message_id,
                        SnapshotMessageRevision.revision_id,
                    ).where(
                        SnapshotMessageRevision.snapshot_id == target_snap.id,
                        SnapshotMessageRevision.message_id.in_(chunk),
                    )
                ).all()
                for mid, rid in rows:
                    target_rev_by_msg[mid] = rid

        latest_events = self._latest_invalidations_by_key(corpus_id)
        saved_cutoff = _as_utc(saved.created_at)

        claim_diffs: list[dict[str, Any]] = []
        counts_by_change: dict[str, int] = {
            "unchanged": 0,
            "strengthened": 0,
            "weakened": 0,
            "superseded": 0,
            "invalidated_pending_review": 0,
            "snapshot_expanded": 0,
        }

        for rid in saved.pinned_interpretation_revision_ids:
            pinned_rev = pinned_revs_by_id.get(rid)
            if pinned_rev is None:
                continue
            # Resolve latest revision SCOPED to target_snap first (so refreshing onto S1 or an
            # intermediate S2 works cleanly even after a newer snapshot S3 has revisions!).
            latest_on_target = self.session.scalar(
                select(InterpretationRevision)
                .where(
                    InterpretationRevision.corpus_id == corpus_id,
                    InterpretationRevision.interpretation_key == pinned_rev.interpretation_key,
                    InterpretationRevision.snapshot_id == target_snap.id,
                )
                .order_by(desc(InterpretationRevision.version))
                .limit(1)
            )
            latest_global = self.session.scalar(
                select(InterpretationRevision)
                .where(
                    InterpretationRevision.corpus_id == corpus_id,
                    InterpretationRevision.interpretation_key == pinned_rev.interpretation_key,
                )
                .order_by(desc(InterpretationRevision.version))
                .limit(1)
            )
            latest_rev = latest_on_target or latest_global
            assert latest_rev is not None
            ready_for_target = latest_on_target is not None

            # Scope challenges to revisions on pinned_rev/target_snap (and <= latest_rev.version)
            eligible_rev_ids_stmt = select(InterpretationRevision.id).where(
                InterpretationRevision.corpus_id == corpus_id,
                InterpretationRevision.interpretation_key == pinned_rev.interpretation_key,
                InterpretationRevision.version <= latest_rev.version,
                InterpretationRevision.snapshot_id.in_({pinned_rev.snapshot_id, target_snap.id}),
            )
            later_challenges = [
                c
                for c in self.session.scalars(
                    select(InterpretationChallenge)
                    .where(
                        InterpretationChallenge.corpus_id == corpus_id,
                        InterpretationChallenge.interpretation_revision_id.in_(
                            eligible_rev_ids_stmt
                        ),
                    )
                    .order_by(
                        InterpretationChallenge.created_at.asc(),
                        InterpretationChallenge.id.asc(),
                    )
                ).all()
                if _as_utc(c.created_at) > saved_cutoff
            ]

            placements = self.session.scalars(
                select(InterpretationPlacement).where(
                    InterpretationPlacement.corpus_id == corpus_id,
                    InterpretationPlacement.interpretation_key == pinned_rev.interpretation_key,
                )
            ).all()
            latest_ev_set = self.session.get(EvidenceSet, latest_rev.evidence_set_id)
            latest_eff_deps = self._effective_dependencies_for_evaluation(
                consumed_dependencies=latest_rev.consumed_dependencies or [],
                subject_type=latest_rev.subject_type,
                subject_id=latest_rev.subject_id,
                placements=list(placements),
                evidence_items=latest_ev_set.items if latest_ev_set is not None else [],
                latest_events=latest_events,
            )
            eval_status, eval_reason, eval_event_id = self._evaluate_dependencies(
                corpus_id,
                latest_eff_deps,
                latest_events,
            )
            pending_review = eval_status == "pending_review" or any(
                p.live_status == "pending_review" for p in placements
            )

            # Check whether concrete message anchors changed or disappeared in target_snap
            # (skip absent_search items where message_id is None!).
            ev_set = pinned_evs_by_id.get(pinned_rev.evidence_set_id)
            edited_anchor_ids: list[str] = []
            missing_anchor_ids: list[str] = []
            if snapshot_changed and ev_set is not None:
                for item in ev_set.items or []:
                    raw_mid = item.get("message_id")
                    if not raw_mid or not isinstance(raw_mid, str):
                        continue
                    mid = raw_mid.strip()
                    if not mid:
                        continue
                    raw_old_rid = item.get("revision_id")
                    old_rid = raw_old_rid.strip() if isinstance(raw_old_rid, str) else ""
                    new_rid = target_rev_by_msg.get(mid)
                    if new_rid is None:
                        missing_anchor_ids.append(mid)
                    elif old_rid and new_rid != old_rid:
                        edited_anchor_ids.append(mid)

            superseded = latest_rev.id != pinned_rev.id and (
                latest_on_target is not None or not snapshot_changed
            )
            has_human_review_activity = bool(later_challenges) or (
                superseded and latest_rev.snapshot_id == pinned_rev.snapshot_id
            )
            has_new_snapshot_revision = (
                superseded and latest_rev.snapshot_id != pinned_rev.snapshot_id
            )
            has_snapshot_evidence_shift = bool(
                snapshot_changed
                and (
                    not ready_for_target
                    or message_count_delta != 0
                    or edited_anchor_ids
                    or missing_anchor_ids
                )
            )

            # Determine change category & transparent cause attribution
            causes: list[str] = []
            if has_human_review_activity or pending_review:
                causes.append("human_review")
            if has_new_snapshot_revision or has_snapshot_evidence_shift:
                causes.append("new_snapshot")
            cause_category = (
                "both"
                if len(causes) == 2
                else (causes[0] if len(causes) == 1 else "none")
            )

            if pending_review:
                change_status = "invalidated_pending_review"
                explanation = (
                    eval_reason
                    or "Связанная зависимость обновилась; живой вывод ожидает повторной проверки."
                )
            elif superseded:
                if latest_rev.status in {"narrowed", "rejected", "insufficient_evidence"} or any(
                    c.outcome in {"narrower_wording", "insufficient_evidence"}
                    for c in later_challenges
                ):
                    change_status = "weakened"
                    explanation = (
                        f"Вывод сужен или ослаблен в ревизии v{latest_rev.version} "
                        f"(статус: {latest_rev.status})."
                    )
                elif any(c.outcome == "support" for c in later_challenges) and not any(
                    c.outcome == "changed_interpretation" for c in later_challenges
                ):
                    change_status = "strengthened"
                    explanation = (
                        f"Вывод усилен и обновлён в ревизии v{latest_rev.version} "
                        f"после подтверждающей проверки."
                    )
                else:
                    change_status = "superseded"
                    explanation = (
                        f"Вывод заменён новой ревизией v{latest_rev.version} "
                        f"(снимок {latest_rev.snapshot_id[:8]})."
                    )
            elif later_challenges:
                outcomes = [c.outcome for c in later_challenges]
                if any(o in {"narrower_wording", "insufficient_evidence"} for o in outcomes):
                    change_status = "weakened"
                    explanation = (
                        "После сохранения добавлена проверка/возражение, требующее сужения "
                        "или пересмотра вывода."
                    )
                elif any(o == "changed_interpretation" for o in outcomes):
                    change_status = "invalidated_pending_review"
                    explanation = (
                        "После сохранения предложено изменение трактовки, но новая ревизия "
                        "вывода ещё не создана."
                    )
                elif any(o == "support" for o in outcomes):
                    change_status = "strengthened"
                    explanation = (
                        f"После сохранения добавлено подтверждение проверки "
                        f"({len(later_challenges)})."
                    )
                else:
                    change_status = "unchanged"
                    explanation = "Опорные данные, зависимости и ревизия вывода не изменились."
            elif has_snapshot_evidence_shift:
                change_status = "snapshot_expanded"
                explanation = (
                    f"Выбран другой снимок (дельта сообщений: {message_count_delta:+d}, "
                    f"изменённых опор: {len(edited_anchor_ids)}, "
                    f"отсутствующих опор: {len(missing_anchor_ids)})."
                )
            else:
                change_status = "unchanged"
                explanation = "Опорные данные, зависимости и ревизия вывода не изменились."

            counts_by_change[change_status] += 1
            claim_diffs.append(
                {
                    "interpretation_key": pinned_rev.interpretation_key,
                    "pinned_revision_id": pinned_rev.id,
                    "pinned_version": pinned_rev.version,
                    "pinned_snapshot_id": pinned_rev.snapshot_id,
                    "pinned_claim": pinned_rev.claim,
                    "latest_revision_id": latest_rev.id,
                    "latest_version": latest_rev.version,
                    "latest_snapshot_id": latest_rev.snapshot_id,
                    "latest_claim": latest_rev.claim,
                    "latest_status": latest_rev.status,
                    "change_status": change_status,
                    "cause_category": cause_category,
                    "explanation": explanation,
                    "invalidation_event_id": eval_event_id,
                    "later_challenge_count": len(later_challenges),
                    "later_challenge_outcomes": [c.outcome for c in later_challenges],
                    "edited_anchor_message_ids": edited_anchor_ids,
                    "missing_anchor_message_ids": missing_anchor_ids,
                    "ready_for_target_snapshot": ready_for_target,
                }
            )

        has_changes = any(
            d["change_status"] != "unchanged" for d in claim_diffs
        ) or snapshot_changed
        return {
            "investigation_id": saved.id,
            "corpus_id": corpus_id,
            "title": saved.title,
            "pinned_snapshot_id": pinned_snap.id,
            "pinned_snapshot_message_count": pinned_snap.message_count,
            "target_snapshot_id": target_snap.id,
            "target_snapshot_message_count": target_snap.message_count,
            "snapshot_changed": snapshot_changed,
            "message_count_delta": message_count_delta,
            "new_message_delta": new_message_delta,
            "has_changes": has_changes,
            "counts_by_change": counts_by_change,
            "claims": claim_diffs,
        }

    def refresh_saved_investigation(
        self,
        corpus_id: str,
        investigation_id: str,
        *,
        target_snapshot_id: str | None = None,
        replacement_revision_ids: list[str] | None = None,
        title: str | None = None,
        notes: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Create a new refreshed SavedInvestigation while preserving the original pinned record."""
        saved = self.session.scalar(
            select(SavedInvestigation).where(
                SavedInvestigation.id == investigation_id,
                SavedInvestigation.corpus_id == corpus_id,
            )
        )
        if saved is None:
            raise InvestigationNotFoundError(
                f"SavedInvestigation '{investigation_id}' not found in corpus '{corpus_id}'."
            )

        diff = self.diff_saved_investigation(
            corpus_id,
            investigation_id,
            target_snapshot_id=target_snapshot_id,
        )
        resolved_target_snap = diff["target_snapshot_id"]

        if replacement_revision_ids:
            next_rev_ids = list(dict.fromkeys(replacement_revision_ids))
        else:
            next_rev_ids = []
            not_ready_keys: list[str] = []
            for claim in diff["claims"]:
                if claim["ready_for_target_snapshot"]:
                    next_rev_ids.append(claim["latest_revision_id"])
                else:
                    not_ready_keys.append(claim["interpretation_key"])
            if not_ready_keys:
                raise InvestigationConflictError(
                    "refresh_requires_target_snapshot_revisions",
                    f"Target snapshot '{resolved_target_snap}' does not yet have revised "
                    f"interpretations for keys: {', '.join(not_ready_keys)}. Review and "
                    "supersede those interpretations on the target snapshot or pass "
                    "replacement_revision_ids, or pass target_snapshot_id equal to the "
                    "pinned snapshot to refresh human-review updates.",
                )

        # Build actual pinned replacement mapping by interpretation_key for honest scope audit
        replacement_by_key: dict[str, str] = {}
        for r_id in next_rev_ids:
            rev_obj = self.session.get(InterpretationRevision, r_id)
            if rev_obj is not None and rev_obj.corpus_id == corpus_id:
                replacement_by_key[rev_obj.interpretation_key] = rev_obj.id

        # Keep title <= VARCHAR(240) without compounding repeated "(обновление)" suffixes
        suffix = " (обновление)"
        if title:
            new_title = title.strip()[:240]
        else:
            base_title = saved.title.strip()
            if base_title.endswith(suffix):
                base_title = base_title[: -len(suffix)].rstrip()
            new_title = f"{base_title[: 240 - len(suffix)]}{suffix}"

        new_notes = (notes if notes is not None else saved.notes).strip()
        new_scope = {
            **dict(saved.scope or {}),
            "refreshed_from_investigation_id": saved.id,
            "refreshed_from_snapshot_id": saved.pinned_snapshot_id,
            "refresh_counts_by_change": diff["counts_by_change"],
            "refresh_claim_statuses": [
                {
                    "interpretation_key": c["interpretation_key"],
                    "from_revision_id": c["pinned_revision_id"],
                    "to_revision_id": replacement_by_key.get(
                        c["interpretation_key"], c["latest_revision_id"]
                    ),
                    "change_status": c["change_status"],
                    "cause_category": c["cause_category"],
                }
                for c in diff["claims"]
            ],
        }
        same_snapshot = resolved_target_snap == saved.pinned_snapshot_id
        refreshed = self.create_saved_investigation(
            corpus_id,
            title=new_title,
            question=saved.question,
            pinned_snapshot_id=resolved_target_snap,
            pinned_interpretation_revision_ids=next_rev_ids,
            pinned_evidence_set_ids=(
                list(saved.pinned_evidence_set_ids) if same_snapshot else None
            ),
            pinned_comparison_ids=(
                list(saved.pinned_comparison_ids) if same_snapshot else None
            ),
            scope=new_scope,
            notes=new_notes,
            idempotency_key=idempotency_key,
        )
        return {
            "refreshed_investigation": refreshed,
            "original_investigation_id": saved.id,
            "diff": diff,
        }

    def pin_finding(
        self,
        corpus_id: str,
        *,
        snapshot_id: str,
        source_kind: str,
        source_id: str,
        title: str,
        summary: str | None = None,
        existing_investigation_id: str | None = None,
    ) -> dict[str, Any]:
        """Append-only promotion of a tone/profile/challenge finding into L0→L3."""
        self._require_corpus(corpus_id)
        snapshot = self._require_snapshot(corpus_id, snapshot_id)
        clean_title = title.strip()
        if not clean_title:
            raise InvestigationValidationError("Finding title must not be empty.")
        if source_kind not in {"tone_claim", "profile_finding", "challenge_packet"}:
            raise InvestigationValidationError("Unsupported source_kind.")

        participant_id, spans, claim_text = self._load_pin_source(
            corpus_id, snapshot.id, source_kind, source_id
        )
        if participant_id and self._person_suppressed_for_pin(
            corpus_id, snapshot.id, participant_id
        ):
            raise InvestigationNotFoundError(
                f"Finding '{source_id}' is suppressed in corpus '{corpus_id}'."
            )
        items = self._pin_evidence_items(corpus_id, snapshot.id, spans)
        if not items:
            raise InvestigationValidationError(
                "Finding has no snapshot-pinned evidence spans."
            )

        evidence = self.create_evidence_set(
            corpus_id,
            snapshot_id=snapshot.id,
            title=clean_title,
            items=items,
            selection_provenance={
                "source_kind": source_kind,
                "source_id": source_id,
                "pin": True,
            },
        )
        subject_type = "participant" if participant_id else "group"
        interpretation_key = f"pin:{source_kind}:{source_id}:{new_id()[:8]}"[:80]
        interpretation = self.create_interpretation(
            corpus_id,
            interpretation_key=interpretation_key,
            snapshot_id=snapshot.id,
            evidence_set_id=str(evidence["id"]),
            lens="personal",
            subject_type=subject_type,
            subject_id=participant_id,
            claim=(summary or claim_text or clean_title).strip() or clean_title,
            scope_statement=(
                f"Закреплённый вывод {source_kind} из снимка {snapshot.id}."
            ),
            alternative_explanation=(
                "Другие объяснения остаются открытыми; закрепление не закрывает спор."
            ),
            status="accepted",
            producer_kind="human",
            reviewer="operator",
        )
        revision_id = str(interpretation["revision"]["id"])
        evidence_set_id = str(evidence["id"])

        if existing_investigation_id:
            saved = self.session.scalar(
                select(SavedInvestigation).where(
                    SavedInvestigation.id == existing_investigation_id,
                    SavedInvestigation.corpus_id == corpus_id,
                )
            )
            if saved is None:
                raise InvestigationNotFoundError(
                    f"SavedInvestigation '{existing_investigation_id}' not found "
                    f"in corpus '{corpus_id}'."
                )
            if saved.pinned_snapshot_id != snapshot.id:
                raise InvestigationConflictError(
                    "snapshot_mismatch",
                    "Existing investigation is pinned to a different snapshot.",
                )
            successor = self.create_saved_investigation(
                corpus_id,
                title=clean_title,
                question=saved.question,
                pinned_snapshot_id=snapshot.id,
                pinned_interpretation_revision_ids=[
                    *list(saved.pinned_interpretation_revision_ids or []),
                    revision_id,
                ],
                pinned_evidence_set_ids=[
                    *list(saved.pinned_evidence_set_ids or []),
                    evidence_set_id,
                ],
                pinned_comparison_ids=list(saved.pinned_comparison_ids or []),
                scope={
                    **dict(saved.scope or {}),
                    "pinned_from_investigation_id": saved.id,
                    "source_kind": source_kind,
                    "source_id": source_id,
                },
                notes=saved.notes,
            )
            return {
                "investigation": successor,
                "original_investigation_id": saved.id,
                "interpretation": interpretation,
                "evidence_set": evidence,
                "source_kind": source_kind,
                "source_id": source_id,
            }

        created = self.create_saved_investigation(
            corpus_id,
            title=clean_title,
            question=(summary or clean_title).strip() or clean_title,
            pinned_snapshot_id=snapshot.id,
            pinned_interpretation_revision_ids=[revision_id],
            pinned_evidence_set_ids=[evidence_set_id],
            scope={
                "source_kind": source_kind,
                "source_id": source_id,
            },
            notes="",
        )
        return {
            "investigation": created,
            "interpretation": interpretation,
            "evidence_set": evidence,
            "source_kind": source_kind,
            "source_id": source_id,
        }

    def _person_suppressed_for_pin(
        self, corpus_id: str, snapshot_id: str, participant_id: str
    ) -> bool:
        if participant_id in excluded_participants(self.session, corpus_id):
            return True
        settings = self.session.scalar(
            select(PersonProfileSettings).where(
                PersonProfileSettings.corpus_id == corpus_id,
                PersonProfileSettings.participant_id == participant_id,
            )
        )
        if settings is not None and settings.profile_off:
            return True
        reserved = self.session.scalar(
            select(PortraitTrial.id).where(
                PortraitTrial.corpus_id == corpus_id,
                PortraitTrial.snapshot_id == snapshot_id,
                PortraitTrial.participant_id == participant_id,
                PortraitTrial.state == "reserved",
            )
        )
        return reserved is not None

    def _walk_pin_spans(self, raw: Any) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        if isinstance(raw, dict):
            if raw.get("message_id") and raw.get("revision_id"):
                found.append(raw)
            for value in raw.values():
                found.extend(self._walk_pin_spans(value))
        elif isinstance(raw, list):
            for item in raw:
                found.extend(self._walk_pin_spans(item))
        return found

    def _load_pin_source(
        self,
        corpus_id: str,
        snapshot_id: str,
        source_kind: str,
        source_id: str,
    ) -> tuple[str | None, list[dict[str, Any]], str]:
        if source_kind == "profile_finding":
            row = self.session.scalar(
                select(PersonFinding).where(
                    PersonFinding.id == source_id,
                    PersonFinding.corpus_id == corpus_id,
                    PersonFinding.snapshot_id == snapshot_id,
                )
            )
            if row is None:
                raise InvestigationNotFoundError(
                    f"PersonFinding '{source_id}' not found in corpus '{corpus_id}'."
                )
            spans = self._walk_pin_spans(row.evidence) + self._walk_pin_spans(row.counter)
            payload = row.payload if isinstance(row.payload, dict) else {}
            claim = str(payload.get("claim") or payload.get("measure") or row.subject_key)
            return row.participant_id, spans, claim

        if source_kind == "challenge_packet":
            row = self.session.scalar(
                select(ClaimChallengePacket).where(
                    ClaimChallengePacket.id == source_id,
                    ClaimChallengePacket.corpus_id == corpus_id,
                    ClaimChallengePacket.snapshot_id == snapshot_id,
                )
            )
            if row is None:
                raise InvestigationNotFoundError(
                    f"ChallengePacket '{source_id}' not found in corpus '{corpus_id}'."
                )
            if row.state == "suppressed":
                raise InvestigationNotFoundError(
                    f"ChallengePacket '{source_id}' is suppressed."
                )
            spans = self._walk_pin_spans(row.support) + self._walk_pin_spans(row.contradict)
            return row.participant_id, spans, f"challenge:{row.claim_table}:{row.claim_id}"

        dictionary = self.session.scalar(
            select(ChatDictionaryEntry).where(
                ChatDictionaryEntry.id == source_id,
                ChatDictionaryEntry.corpus_id == corpus_id,
            )
        )
        if dictionary is not None:
            if dictionary.participant_id and self._person_suppressed_for_pin(
                corpus_id, snapshot_id, dictionary.participant_id
            ):
                raise InvestigationNotFoundError(
                    f"Tone claim '{source_id}' is suppressed in corpus '{corpus_id}'."
                )
            spans = self._walk_pin_spans(dictionary.evidence)
            pinned = self._pin_evidence_items(corpus_id, snapshot_id, spans)
            if not pinned:
                raise InvestigationNotFoundError(
                    f"Tone claim '{source_id}' has no snapshot-pinned evidence."
                )
            return (
                dictionary.participant_id,
                spans,
                f"tone:{dictionary.sign_key}",
            )

        tone = self.session.scalar(
            select(SnapshotToneFact).where(
                SnapshotToneFact.corpus_id == corpus_id,
                SnapshotToneFact.snapshot_id == snapshot_id,
                SnapshotToneFact.message_id == source_id,
            )
        )
        if tone is None:
            tone = self.session.scalar(
                select(SnapshotToneFact).where(
                    SnapshotToneFact.corpus_id == corpus_id,
                    SnapshotToneFact.snapshot_id == snapshot_id,
                    SnapshotToneFact.revision_id == source_id,
                )
            )
        if tone is None:
            raise InvestigationNotFoundError(
                f"Tone claim '{source_id}' not found in corpus '{corpus_id}'."
            )
        message = self.session.scalar(
            select(Message)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                Message.id == tone.message_id,
                Conversation.corpus_id == corpus_id,
            )
        )
        if message is None:
            raise InvestigationNotFoundError(
                f"Tone claim '{source_id}' is outside corpus '{corpus_id}'."
            )
        spans = [
            {
                "message_id": tone.message_id,
                "revision_id": tone.revision_id,
            }
        ]
        return message.sender_id, spans, f"tone:{tone.cue_class}"

    def _pin_evidence_items(
        self,
        corpus_id: str,
        snapshot_id: str,
        spans: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[tuple[str, str, int | None, int | None]] = set()
        for raw in spans:
            message_id = str(raw.get("message_id") or "")
            revision_id = str(raw.get("revision_id") or "")
            if not message_id or not revision_id:
                continue
            try:
                self._load_scoped_message(corpus_id, snapshot_id, message_id, revision_id)
            except InvestigationNotFoundError:
                continue
            start = raw.get("span_start", raw.get("start_codepoint"))
            end = raw.get("span_end", raw.get("end_codepoint"))
            start_cp = (
                int(start)
                if isinstance(start, int) and not isinstance(start, bool)
                else None
            )
            end_cp = (
                int(end) if isinstance(end, int) and not isinstance(end, bool) else None
            )
            if (start_cp is None) != (end_cp is None):
                start_cp = None
                end_cp = None
            key = (message_id, revision_id, start_cp, end_cp)
            if key in seen:
                continue
            seen.add(key)
            item: dict[str, Any] = {
                "role": "support",
                "message_id": message_id,
                "revision_id": revision_id,
            }
            if start_cp is not None and end_cp is not None:
                item["start_codepoint"] = start_cp
                item["end_codepoint"] = end_cp
            items.append(item)
        return items
