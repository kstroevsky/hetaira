"""Model-Free Deterministic Output Verifier (Keel Layer 6).

Verifies an LLM-generated Russian or English answer draft strictly against:
1. Bound session aliases (@M*, @P*, @T*, @H*) and immutable snapshot MessageRevision SHA-256 hashes.
2. Producer-side verbatim Fact Skeleton numbers, percentages, and dates (catching confabulation).
3. Speaker-to-alias attribution consistency (catching speaker swaps).
4. Hetaira epistemic boundaries (L4 causal overclaims, banned composite rankings, ignored
   Manski direction_ambiguous warnings).

If verification fails, builds a safe deterministic fallback Fact Card + verbatim excerpts
so tiny models (1B-4B) can never corrupt factual or statistical integrity.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from ..models import Conversation, Message, MessageRevision, SnapshotMessageRevision
from .packer import FactSkeleton, pack_dossier
from .session_state import ObservatorySessionState

_ALIAS_RE = re.compile(r"@([MPTH]\d+)\b")
_NUMBER_RE = re.compile(
    r"(?<![@A-Za-zА-Яа-яЁё_])([+-]?\d(?:[\d \u00a0,]*\d)?(?:[.,]\d+)?)\s*(%|п\.п\.|pp)?",
    re.U,
)
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?\n])\s+")

_FORBIDDEN_OVERCLAIM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "gated_composite_overclaim",
        re.compile(
            r"\b(самый\s+влиятельный|наиболее\s+влиятельный|самый\s+токсичный|"
            r"наиболее\s+токсичный|рейтинг\s+влияния|индекс\s+токсичности|"
            r"most\s+influential|most\s+toxic|influence\s+score|toxicity\s+score)\b",
            re.I | re.U,
        ),
    ),
    (
        "causal_overclaim",
        re.compile(
            r"\b(это\s+доказывает,?\s+что\s+причина|причинно\s+вызвало|"
            r"однозначно\s+стало\s+причиной|proves\s+that\s+.+?\s+caused|causal\s+proof)\b",
            re.I | re.U,
        ),
    ),
)

_DEFINITIVE_TREND_RE = re.compile(
    r"\b(однозначно\s+(вырос\w*|снизил\w*|упал\w*|ухудшил\w*|улучшил\w*)|"
    r"точно\s+(вырос\w*|снизил\w*|упал\w*)|"
    r"definitely\s+(increased|decreased|dropped|rose))\b",
    re.I | re.U,
)
_AMBIGUITY_ACK_RE = re.compile(
    r"\b(неоднознач|пересекает\s+0|пересекает\s+ноль|открыт|границ[аы]?\s+мански|"
    r"ambiguous|crosses\s+zero|bounds|интервал)\b",
    re.I | re.U,
)


@dataclass(frozen=True, slots=True)
class VerificationIssue:
    code: str
    severity: Literal["error", "warning"]
    detail: str
    witness: str


@dataclass(frozen=True, slots=True)
class VerificationReport:
    passed: bool
    issues: tuple[VerificationIssue, ...]
    verified_aliases: tuple[str, ...]
    unverified_aliases: tuple[str, ...]
    fabricated_numbers: tuple[str, ...]
    speaker_mismatches: tuple[str, ...]
    policy_violations: tuple[str, ...]
    appended_caveats: tuple[str, ...]
    safe_output: str
    used_fallback: bool


def _normalize_number_token(raw_num: str) -> str | None:
    cleaned = raw_num.strip().replace("\u00a0", "").replace(" ", "")
    if not cleaned:
        return None
    # Distinguish thousand-comma (1,240) from decimal-comma (48,3)
    if "," in cleaned and "." not in cleaned:
        parts = cleaned.split(",")
        if (
            len(parts) == 2
            and len(parts[1]) == 3
            and parts[1].isdigit()
            and len(parts[0].lstrip("+-")) <= 3
        ):
            cleaned = parts[0] + parts[1]
        elif len(parts) == 2:
            cleaned = f"{parts[0]}.{parts[1]}"
        else:
            cleaned = "".join(parts)
    elif "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(",", "")
    try:
        val = float(cleaned)
    except ValueError:
        return None
    if val.is_integer():
        return str(int(val))
    # Normalize trailing zeros: 48.30 -> 48.3
    return f"{val:.4f}".rstrip("0").rstrip(".")


def _extract_numbers_from_text(
    text: str, *, ignore_list_markers: bool = False
) -> list[tuple[str, str]]:
    """Extract (normalized_number, raw_witness) pairs, skipping ISO dates and aliases."""
    # Mask out ISO dates first (checked separately) and @M1/@P1 aliases
    masked = _ISO_DATE_RE.sub(" ", text)
    masked = _ALIAS_RE.sub(" ", masked)
    results: list[tuple[str, str]] = []
    for line in masked.splitlines():
        stripped_line = line
        if ignore_list_markers:
            stripped_line = re.sub(r"^\s*\d{1,2}\.\s+", "", stripped_line)
        for m in _NUMBER_RE.finditer(stripped_line):
            raw = m.group(1)
            norm = _normalize_number_token(raw)
            if norm is None:
                continue
            results.append((norm, m.group(0).strip()))
    return results


def _collect_allowed_numbers(skeleton: FactSkeleton) -> set[str]:
    allowed: set[str] = set()
    corpus_texts = [
        skeleton.title,
        skeleton.scope_note,
        skeleton.verified_summary_rail,
        *skeleton.facts,
        *skeleton.limitations,
    ]
    for card in skeleton.excerpts:
        corpus_texts.append(card.text)
        corpus_texts.append(card.sent_at_date)
    for txt in corpus_texts:
        for norm, _ in _extract_numbers_from_text(txt, ignore_list_markers=False):
            allowed.add(norm)
            # Also allow absolute value & 1-decimal rounding of exact values in facts
            try:
                fval = float(norm)
                allowed.add(f"{abs(fval):.4f}".rstrip("0").rstrip(".") or "0")
                allowed.add(f"{fval:.1f}".rstrip("0").rstrip(".") or "0")
                allowed.add(f"{abs(fval):.1f}".rstrip("0").rstrip(".") or "0")
                if fval.is_integer():
                    allowed.add(str(abs(int(fval))))
            except ValueError:
                pass
    for extra in skeleton.extra_allowed_numbers:
        norm = _normalize_number_token(extra)
        if norm is not None:
            allowed.add(norm)
    # 0 is structurally referenced in "пересекает 0" / empty-set statements
    allowed.add("0")
    return allowed


def _collect_allowed_dates(
    skeleton: FactSkeleton, session_state: ObservatorySessionState
) -> set[str]:
    dates: set[str] = set()
    for txt in [
        skeleton.title,
        skeleton.scope_note,
        skeleton.verified_summary_rail,
        *skeleton.facts,
        *skeleton.limitations,
    ]:
        dates.update(_ISO_DATE_RE.findall(txt))
    for card in skeleton.excerpts:
        dates.update(_ISO_DATE_RE.findall(card.sent_at_date))
        dates.update(_ISO_DATE_RE.findall(card.text))
    for msg in session_state.list_messages():
        dates.update(_ISO_DATE_RE.findall(msg.sent_at_iso))
    if session_state.archive_min_iso:
        dates.update(_ISO_DATE_RE.findall(session_state.archive_min_iso))
    if session_state.archive_max_iso:
        dates.update(_ISO_DATE_RE.findall(session_state.archive_max_iso))
    return dates


def verify_draft_against_skeleton(
    draft_text: str,
    skeleton: FactSkeleton,
    session_state: ObservatorySessionState,
    *,
    session: Session | None = None,
    fallback_budget_tokens: int = 750,
) -> VerificationReport:
    """Deterministically verify an LLM draft against the immutable FactSkeleton and snapshot."""
    clean_draft = unicodedata.normalize("NFC", draft_text or "").strip()
    issues: list[VerificationIssue] = []
    verified_aliases: list[str] = []
    unverified_aliases: list[str] = []
    fabricated_numbers: list[str] = []
    speaker_mismatches: list[str] = []
    policy_violations: list[str] = []

    if not clean_draft:
        issues.append(
            VerificationIssue(
                code="empty_draft",
                severity="error",
                detail="LLM draft is empty.",
                witness="",
            )
        )

    # 1. Verify every symbolic alias (@M*, @P*, @T*, @H*) and optional DB SHA-256 hash
    seen_aliases: set[str] = set()
    for m in _ALIAS_RE.finditer(clean_draft):
        alias = f"@{m.group(1)}"
        if alias in seen_aliases:
            continue
        seen_aliases.add(alias)
        prefix = alias[1]
        if prefix == "M":
            binding = session_state.get_message(alias)
            if binding is None:
                unverified_aliases.append(alias)
                issues.append(
                    VerificationIssue(
                        code="unknown_message_alias",
                        severity="error",
                        detail=f"Referenced message alias {alias} does not exist in session.",
                        witness=alias,
                    )
                )
            else:
                if session is not None:
                    db_hash = session.scalar(
                        select(MessageRevision.text_hash)
                        .select_from(SnapshotMessageRevision)
                        .join(Message, Message.id == SnapshotMessageRevision.message_id)
                        .join(Conversation, Conversation.id == Message.conversation_id)
                        .join(
                            MessageRevision,
                            and_(
                                MessageRevision.id == SnapshotMessageRevision.revision_id,
                                MessageRevision.message_id == Message.id,
                            ),
                        )
                        .where(
                            SnapshotMessageRevision.snapshot_id == session_state.snapshot_id,
                            Conversation.corpus_id == session_state.corpus_id,
                            Message.id == binding.message_id,
                            MessageRevision.id == binding.revision_id,
                        )
                    )
                    if db_hash != binding.text_hash:
                        unverified_aliases.append(alias)
                        issues.append(
                            VerificationIssue(
                                code="revision_hash_mismatch",
                                severity="error",
                                detail=(
                                    f"Alias {alias} does not match immutable snapshot "
                                    "revision hash."
                                ),
                                witness=alias,
                            )
                        )
                        continue
                verified_aliases.append(alias)
        elif prefix == "P":
            if session_state.get_participant(alias) is None:
                unverified_aliases.append(alias)
                issues.append(
                    VerificationIssue(
                        code="unknown_participant_alias",
                        severity="error",
                        detail=f"Referenced participant alias {alias} does not exist in session.",
                        witness=alias,
                    )
                )
            else:
                verified_aliases.append(alias)
        elif prefix == "T":
            if session_state.get_thread(alias) is None:
                unverified_aliases.append(alias)
                issues.append(
                    VerificationIssue(
                        code="unknown_thread_alias",
                        severity="error",
                        detail=f"Referenced thread alias {alias} does not exist in session.",
                        witness=alias,
                    )
                )
            else:
                verified_aliases.append(alias)
        elif prefix == "H":
            if session_state.get_handle(alias) is None:
                unverified_aliases.append(alias)
                issues.append(
                    VerificationIssue(
                        code="unknown_handle_alias",
                        severity="error",
                        detail=f"Referenced handle alias {alias} does not exist in session.",
                        witness=alias,
                    )
                )
            else:
                verified_aliases.append(alias)

    # 2. Verify ISO dates against skeleton & session messages
    allowed_dates = _collect_allowed_dates(skeleton, session_state)
    for date_str in _ISO_DATE_RE.findall(clean_draft):
        if date_str not in allowed_dates:
            fabricated_numbers.append(date_str)
            issues.append(
                VerificationIssue(
                    code="fabricated_date",
                    severity="error",
                    detail=f"Date '{date_str}' is absent from verified Fact Skeleton.",
                    witness=date_str,
                )
            )

    # 3. Verify all numbers/percentages against Fact Skeleton whitelist
    allowed_nums = _collect_allowed_numbers(skeleton)
    for norm, witness in _extract_numbers_from_text(clean_draft, ignore_list_markers=True):
        if norm not in allowed_nums:
            fabricated_numbers.append(witness)
            issues.append(
                VerificationIssue(
                    code="fabricated_number",
                    severity="error",
                    detail=f"Number '{witness}' (normalized={norm}) not found in verified facts.",
                    witness=witness,
                )
            )

    # 4. Speaker-swap attribution check per sentence
    all_participants = session_state.list_participants()
    for sentence in _SENTENCE_SPLIT_RE.split(clean_draft):
        m_aliases = [
            f"@{m.group(1)}"
            for m in _ALIAS_RE.finditer(sentence)
            if m.group(1).startswith("M")
        ]
        if len(m_aliases) != 1:
            continue
        mb = session_state.get_message(m_aliases[0])
        if mb is None:
            continue
        # Check explicit @P alias paired with @M in same sentence (only if 1 @P alias in sentence)
        p_aliases = [
            f"@{m.group(1)}"
            for m in _ALIAS_RE.finditer(sentence)
            if m.group(1).startswith("P")
        ]
        if len(p_aliases) == 1:
            pb = session_state.get_participant(p_aliases[0])
            if (
                pb is not None
                and mb.sender_id is not None
                and pb.participant_id != mb.sender_id
                and not re.search(
                    r"(->|→|ответил|отвечает|адресован|replied\s+to)", sentence, re.I
                )
            ):
                mismatch = (
                    f"{m_aliases[0]} attributed to {pb.alias} ({pb.display_name}), "
                    f"actual sender: {mb.sender_name}"
                )
                speaker_mismatches.append(mismatch)
                issues.append(
                    VerificationIssue(
                        code="speaker_attribution_mismatch",
                        severity="error",
                        detail=mismatch,
                        witness=sentence[:120],
                    )
                )
        # Check explicit display_name attribution ("Анна написала [@M2]" when @M2 is by Борис)
        elif not p_aliases and mb.sender_id is not None and len(all_participants) >= 2:
            s_low = sentence.casefold()
            if not re.search(r"(->|→|ответил|отвечает|адресован|replied\s+to)", sentence, re.I):
                mentioned = [
                    p
                    for p in all_participants
                    if len(p.display_name.strip()) >= 3 and p.display_name.casefold() in s_low
                ]
                if len(mentioned) == 1 and mentioned[0].participant_id != mb.sender_id:
                    mismatch = (
                        f"{m_aliases[0]} paired solely with '{mentioned[0].display_name}', "
                        f"actual sender: '{mb.sender_name}'"
                    )
                    speaker_mismatches.append(mismatch)
                    issues.append(
                        VerificationIssue(
                            code="speaker_attribution_mismatch",
                            severity="error",
                            detail=mismatch,
                            witness=sentence[:120],
                        )
                    )

    # 5. Epistemic overclaim and Manski ambiguity check
    for code, pattern in _FORBIDDEN_OVERCLAIM_PATTERNS:
        hit = pattern.search(clean_draft)
        if hit:
            policy_violations.append(code)
            issues.append(
                VerificationIssue(
                    code=code,
                    severity="error",
                    detail=f"Draft violates Hetaira epistemic policy ({code}).",
                    witness=hit.group(0),
                )
            )

    if (
        skeleton.direction_ambiguous
        and _DEFINITIVE_TREND_RE.search(clean_draft)
        and not _AMBIGUITY_ACK_RE.search(clean_draft)
    ):
            policy_violations.append("manski_ambiguity_dropped")
            issues.append(
                VerificationIssue(
                    code="manski_ambiguity_dropped",
                    severity="error",
                    detail=(
                        "Manski missingness bounds cross zero (direction_ambiguous=True), "
                        "but draft asserts a definitive directional shift without caveats."
                    ),
                    witness=clean_draft[:140],
                )
            )

    has_errors = any(issue.severity == "error" for issue in issues)
    appended_caveats: list[str] = []
    if not has_errors:
        # Append mandatory epistemic caveats deterministically OUTSIDE LLM prose if omitted
        draft_low = clean_draft.casefold()
        for lim in skeleton.limitations:
            key_probe = lim[:24].casefold()
            if key_probe and key_probe not in draft_low:
                appended_caveats.append(lim)
        if skeleton.direction_ambiguous and not _AMBIGUITY_ACK_RE.search(clean_draft):
            appended_caveats.append(
                "Ограничение Мански: с учётом неразрешённых/цензурированных наблюдений "
                "интервал сдвига пересекает 0 (направление остаётся неопределённым)."
            )
        safe_output = clean_draft
        if appended_caveats:
            caveat_block = "\n".join(f"- {c}" for c in appended_caveats)
            safe_output = f"{clean_draft}\n\n[Обязательные оговорки снимка]\n{caveat_block}"
        used_fallback = False
    else:
        # Deterministic fallback to verified Fact Card so hallucinated text never reaches caller
        packed = pack_dossier(
            skeleton,
            budget_tokens=fallback_budget_tokens,
            max_excerpt_chars=180,
            include_hateoas=True,
        )
        safe_output = (
            "[FALLBACK: черновик модели не прошёл детерминированную проверку; "
            "возвращена проверенная карточка фактов снимка]\n\n"
            + packed.text
        )
        used_fallback = True

    return VerificationReport(
        passed=not has_errors,
        issues=tuple(issues),
        verified_aliases=tuple(verified_aliases),
        unverified_aliases=tuple(unverified_aliases),
        fabricated_numbers=tuple(dict.fromkeys(fabricated_numbers)),
        speaker_mismatches=tuple(speaker_mismatches),
        policy_violations=tuple(policy_violations),
        appended_caveats=tuple(appended_caveats),
        safe_output=safe_output,
        used_fallback=used_fallback,
    )
