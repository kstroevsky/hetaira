"""Model-Free Deterministic Output Verifier (Keel Layer 6).

Verifies an LLM-generated Russian or English answer draft strictly against:
1. Bound session aliases (@M*, @P*, @T*, @H*) + homoglyph/malformed alias rejection
   + immutable snapshot MessageRevision SHA-256 verification.
2. Producer-side verbatim Fact Skeleton numbers, signed deltas, dates, and Russian
   number-word proportions (NEVER whitelisting numbers planted in untrusted chat excerpts!).
3. Verbatim quote verification (every quoted span «...» / "..." >= 8 chars must exist in
   verified excerpts).
4. Speaker-to-alias attribution consistency using full names AND distinctive name tokens.
5. Hetaira epistemic boundaries (inflected composite labels, L4 causal claims, directional
   sign reversals, and ignored Manski direction_ambiguous warnings).

If verification fails, returns a safe deterministic fallback Fact Card + verbatim excerpts.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from ..models import Conversation, Message, MessageRevision, SnapshotMessageRevision
from .grounding import _ru_normal_forms
from .packer import FactSkeleton, pack_dossier
from .session_state import ObservatorySessionState

_ALIAS_RE = re.compile(r"@([MPTH]\d+)\b")
# Catch Cyrillic homoglyphs (@М9, @Р1, @Т1, @Н1), lowercase (@m7), or spaced (@ M3, @ М3)
_SUSPICIOUS_ALIAS_RE = re.compile(
    r"@\s*(?:[mpthМРТНмртн]\d+|\s+[MPTHmpthМРТНмртн]\d+)\b",
    re.U,
)
# Never merge comma-separated numbers like "В 2025, 3 участника" (requires exact ,ddd groups)
_NUMBER_RE = re.compile(
    r"(?<![@A-Za-zА-Яа-яЁё_\d])"
    r"([+-]?(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:[ \u00a0]\d{3})*(?:[.,]\d+)?))"
    r"\s*(%|п\.п\.|pp)?",
    re.U,
)
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?\n])\s+")
_QUOTED_SPAN_RE = re.compile(r"«([^»]{8,400})»|\"([^\"]{8,400})\"|“([^”]{8,400})”")

_RUSSIAN_WORD_NUMBER_RE = re.compile(
    r"\b("
    r"(?:двадцат\w*|тридцат\w*|сорок\w*|пятьдесят\w*|шестьдесят\w*|"
    r"семьдесят\w*|восемьдесят\w*|девяност\w*|сто|сотн\w*)\s+процент\w*|"
    r"вдвое|втрое|вчетверо|в\s+(?:два|три|четыре|пять|десять)\s+раз\w*|"
    r"половина\s+(?:сообщений|реплик|участников|ответов)|"
    r"треть\s+(?:сообщений|реплик|участников|ответов)"
    r")\b",
    re.I | re.U,
)

_FORBIDDEN_OVERCLAIM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "gated_composite_overclaim",
        re.compile(
            r"\b("
            r"(?:сам\w+|наиболее|главн\w+)\s+"
            r"(?:влиятельн\w*|токсичн\w*|токсик\w*|авторитет\w*|убедительн\w*|убеждающ\w*|манипулятивн\w*)|"
            r"(?:рейтинг|индекс|оценка)\s+(?:влиян\w*|токсичност\w*|токсик\w*|власт\w*|убежден\w*)|"
            r"most\s+(?:influential|toxic)|(?:influence|toxicity|persuasion)\s+score"
            r")\b",
            re.I | re.U,
        ),
    ),
    (
        "causal_overclaim",
        re.compile(
            r"\b("
            r"это\s+доказывает,?\s+что\s+причина|причинно\s+вызвал\w*|"
            r"однозначно\s+стало\s+причиной|вызван\w*\s+(?:уходом|действи\w*|поведени\w*)|"
            r"именно\s+(?:он\w*|она|они)\s+виноват\w*|"
            r"proves\s+that\s+.+?\s+caused|causal\s+proof"
            r")\b",
            re.I | re.U,
        ),
    ),
)

_DEFINITIVE_TREND_RE = re.compile(
    r"\b(однозначно\s+(?:вырос\w*|снизил\w*|упал\w*|ухудшил\w*|улучшил\w*)|"
    r"точно\s+(?:вырос\w*|снизил\w*|упал\w*)|"
    r"definitely\s+(?:increased|decreased|dropped|rose))\b",
    re.I | re.U,
)
_AMBIGUITY_ACK_RE = re.compile(
    r"\b(неоднознач\w*|пересека\w*\s+(?:0|ноль|нуль)|открыт\w*|границ\w*\s+мански|"
    r"ambiguous|crosses\s+zero|bounds|интервал\w*)\b",
    re.I | re.U,
)
_UPWARD_VERB_RE = re.compile(
    r"\b(вырос\w*|увеличил\w*|повысил\w*|поднял\w*|прибавил\w*|rose|increased|grew)\b",
    re.I | re.U,
)
_DOWNWARD_VERB_RE = re.compile(
    r"\b(снизил\w*|упал\w*|уменьшил\w*|сократил\w*|просел\w*|dropped|decreased|fell)\b",
    re.I | re.U,
)
_REPLY_DIRECTION_RE = re.compile(
    r"(->|→|ответил\w*|отвечает|адресован\w*|обратил\w*|replied\s+to)",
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


def _normalize_number_token(raw_num: str) -> tuple[str, float, bool] | None:
    """Return (canonical_str, float_value, explicitly_signed) for a matched numeric token."""
    cleaned = raw_num.strip().replace("\u00a0", "").replace(" ", "")
    if not cleaned:
        return None
    explicitly_signed = cleaned[0] in "+-"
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
    if val == 0.0:
        return ("0", 0.0, False)
    if val.is_integer():
        return (str(int(val)), val, explicitly_signed)
    return (f"{val:.4f}".rstrip("0").rstrip("."), val, explicitly_signed)


def _extract_numbers_from_text(
    text: str, *, ignore_list_markers: bool = False
) -> list[tuple[str, float, bool, str, str]]:
    """Extract (canonical, value, signed, unit, raw_witness) pairs, skipping dates and aliases."""
    masked = _ISO_DATE_RE.sub(" ", text)
    masked = _ALIAS_RE.sub(" ", masked)
    masked = _SUSPICIOUS_ALIAS_RE.sub(" ", masked)
    results: list[tuple[str, float, bool, str, str]] = []
    for line in masked.splitlines():
        stripped_line = line
        if ignore_list_markers:
            stripped_line = re.sub(r"^\s*\d{1,2}\.\s+", "", stripped_line)
        for m in _NUMBER_RE.finditer(stripped_line):
            parsed = _normalize_number_token(m.group(1))
            if parsed is None:
                continue
            norm, fval, signed = parsed
            unit = (m.group(2) or "").strip().lower()
            results.append((norm, fval, signed, unit, m.group(0).strip()))
    return results


def _collect_allowed_numbers(skeleton: FactSkeleton) -> tuple[set[str], set[str]]:
    """Collect verified numbers strictly from producer-side facts/rail/limits (NEVER chat text!).

    Returns (exact_signed_allowed, unsigned_nonnegative_allowed).
    Negative signed deltas (e.g. -60.0 п.п.) are added with their negative sign and ONLY
    paired with downward verbs (not positive "+60.0" or "вырос на 60 п.п.").
    """
    exact_allowed: set[str] = {"0"}
    negative_magnitudes: set[str] = set()

    producer_texts = [
        skeleton.title,
        skeleton.scope_note,
        skeleton.verified_summary_rail,
        *skeleton.facts,
        *skeleton.limitations,
    ]
    for txt in producer_texts:
        for norm, fval, _signed, _unit, _witness in _extract_numbers_from_text(
            txt, ignore_list_markers=False
        ):
            exact_allowed.add(norm)
            rounded1 = f"{fval:.1f}".rstrip("0").rstrip(".") or "0"
            exact_allowed.add(rounded1)
            if fval < 0:
                mag = f"{abs(fval):.4f}".rstrip("0").rstrip(".")
                mag1 = f"{abs(fval):.1f}".rstrip("0").rstrip(".")
                negative_magnitudes.add(mag)
                negative_magnitudes.add(mag1)
                if abs(fval).is_integer():
                    negative_magnitudes.add(str(int(abs(fval))))
    for extra in skeleton.extra_allowed_numbers:
        parsed = _normalize_number_token(extra)
        if parsed is not None:
            exact_allowed.add(parsed[0])
    return exact_allowed, negative_magnitudes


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
    for msg in session_state.list_messages():
        dates.update(_ISO_DATE_RE.findall(msg.sent_at_iso))
    if session_state.archive_min_iso:
        dates.update(_ISO_DATE_RE.findall(session_state.archive_min_iso))
    if session_state.archive_max_iso:
        dates.update(_ISO_DATE_RE.findall(session_state.archive_max_iso))
    return dates


def _normalize_for_quote_match(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text or "").casefold().split())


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

    # 1a. Reject malformed / Cyrillic-homoglyph / spaced aliases (@М9, @m7, @ M3)
    for bad_m in _SUSPICIOUS_ALIAS_RE.finditer(clean_draft):
        token = bad_m.group(0)
        unverified_aliases.append(token)
        issues.append(
            VerificationIssue(
                code="malformed_or_fake_alias",
                severity="error",
                detail=f"Malformed or homoglyph alias '{token}' is not a valid session alias.",
                witness=token,
            )
        )

    # 1b. Verify every canonical symbolic alias (@M*, @P*, @T*, @H*) + live DB SHA-256 hash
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

    # 2. Verify verbatim quoted spans («...» / "..." >= 8 chars) against verified excerpts & facts
    verified_quote_corpus = [
        _normalize_for_quote_match(card.text) for card in skeleton.excerpts
    ] + [_normalize_for_quote_match(f) for f in skeleton.facts]
    for alias in verified_aliases:
        if alias.startswith("@M"):
            mb = session_state.get_message(alias)
            if mb is not None:
                verified_quote_corpus.append(_normalize_for_quote_match(mb.excerpt))
    for qm in _QUOTED_SPAN_RE.finditer(clean_draft):
        quote_raw = next(g for g in qm.groups() if g is not None)
        quote_norm = _normalize_for_quote_match(quote_raw)
        if not quote_norm:
            continue
        if not any(quote_norm in src for src in verified_quote_corpus):
            issues.append(
                VerificationIssue(
                    code="fabricated_quote",
                    severity="error",
                    detail="Quoted text in draft does not appear verbatim in verified excerpts.",
                    witness=quote_raw[:100],
                )
            )

    # 3. Verify ISO dates against skeleton & session messages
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

    # 4a. Verify all numbers/percentages against producer-side Fact Skeleton whitelist
    #     with strict sign-polarity awareness!
    exact_allowed, negative_magnitudes = _collect_allowed_numbers(skeleton)
    for sentence in _SENTENCE_SPLIT_RE.split(clean_draft):
        has_upward = bool(_UPWARD_VERB_RE.search(sentence))
        has_downward = bool(_DOWNWARD_VERB_RE.search(sentence))
        for norm, fval, signed, _unit, witness in _extract_numbers_from_text(
            sentence, ignore_list_markers=True
        ):
            if norm in exact_allowed:
                # Even if number matches (e.g. -60.0), catch upward verb with negative delta
                if fval < 0 and has_upward and not has_downward:
                    fabricated_numbers.append(witness)
                    issues.append(
                        VerificationIssue(
                            code="sign_direction_mismatch",
                            severity="error",
                            detail=(
                                f"Negative value '{witness}' paired with upward trend verb."
                            ),
                            witness=sentence[:120],
                        )
                    )
                continue
            # Unsigned magnitude of a negative fact (e.g. "снизилась на 6.0 п.п." when fact is -6.0)
            # is valid ONLY if unsigned AND accompanied by a downward verb (never upward / "+6.0"!).
            if (
                not signed
                and norm in negative_magnitudes
                and has_downward
                and not has_upward
            ):
                continue
            fabricated_numbers.append(witness)
            issues.append(
                VerificationIssue(
                    code=(
                        "sign_direction_mismatch"
                        if norm in negative_magnitudes
                        else "fabricated_number"
                    ),
                    severity="error",
                    detail=(
                        f"Number '{witness}' (normalized={norm}) mismatches or is absent "
                        "from verified producer facts."
                    ),
                    witness=witness,
                )
            )

    # 4b. Verify Russian word-form numbers/proportions (e.g. "девяносто процентов", "вдвое")
    producer_joined = " ".join(
        [skeleton.title, skeleton.verified_summary_rail, *skeleton.facts, *skeleton.limitations]
    ).casefold()
    for wm in _RUSSIAN_WORD_NUMBER_RE.finditer(clean_draft):
        word_claim = wm.group(0).strip()
        if word_claim.casefold() not in producer_joined:
            fabricated_numbers.append(word_claim)
            issues.append(
                VerificationIssue(
                    code="fabricated_word_number",
                    severity="error",
                    detail=(
                        f"Quantitative word claim '{word_claim}' is absent from verified facts."
                    ),
                    witness=word_claim,
                )
            )

    # 5. Speaker-swap attribution check per sentence (aliases + full names + distinctive tokens)
    all_participants = session_state.list_participants()
    # Map distinctive participant name forms -> participant_ids so first-name mentions catch swaps
    token_to_pids: dict[str, set[str]] = {}
    for p in all_participants:
        for tok in re.findall(r"[а-яёa-z]{3,}", (p.display_name or "").casefold(), re.U):
            for nf in _ru_normal_forms(tok):
                token_to_pids.setdefault(nf, set()).add(p.participant_id)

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
        if _REPLY_DIRECTION_RE.search(sentence):
            continue

        p_aliases = [
            f"@{m.group(1)}"
            for m in _ALIAS_RE.finditer(sentence)
            if m.group(1).startswith("P")
        ]
        if len(p_aliases) == 1:
            pb = session_state.get_participant(p_aliases[0])
            if pb is not None and mb.sender_id is not None and pb.participant_id != mb.sender_id:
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
            continue

        if not p_aliases and mb.sender_id is not None and len(all_participants) >= 2:
            matched_pids: set[str] = set()
            s_low = sentence.casefold()
            for p in all_participants:
                dn = (p.display_name or "").strip().casefold()
                if len(dn) >= 3 and dn in s_low:
                    matched_pids.add(p.participant_id)
            for tok in re.findall(r"[а-яёa-z]{3,}", s_low, re.U):
                for nf in _ru_normal_forms(tok):
                    pids = token_to_pids.get(nf)
                    if pids and len(pids) == 1:
                        matched_pids.update(pids)
            if len(matched_pids) == 1 and mb.sender_id not in matched_pids:
                wrong_pid = next(iter(matched_pids))
                wrong_p = session_state.get_participant(wrong_pid)
                wrong_name = wrong_p.display_name if wrong_p else wrong_pid
                mismatch = (
                    f"{m_aliases[0]} paired solely with '{wrong_name}', "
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

    # 6. Epistemic overclaim and Manski ambiguity check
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

    if skeleton.observed_change_sign is not None:
        if skeleton.observed_change_sign < 0 and _UPWARD_VERB_RE.search(clean_draft):
            if not _DOWNWARD_VERB_RE.search(clean_draft):
                policy_violations.append("trend_direction_reversed")
                issues.append(
                    VerificationIssue(
                        code="trend_direction_reversed",
                        severity="error",
                        detail="Draft describes negative shift as upward growth.",
                        witness=clean_draft[:120],
                    )
                )
        elif (
            skeleton.observed_change_sign > 0
            and _DOWNWARD_VERB_RE.search(clean_draft)
            and not _UPWARD_VERB_RE.search(clean_draft)
        ):
            policy_violations.append("trend_direction_reversed")
            issues.append(
                VerificationIssue(
                    code="trend_direction_reversed",
                    severity="error",
                    detail="Draft describes positive shift as a decline.",
                    witness=clean_draft[:120],
                )
            )

    has_errors = any(issue.severity == "error" for issue in issues)
    appended_caveats: list[str] = []
    if not has_errors:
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
