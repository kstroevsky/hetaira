"""Model-Free Deterministic Output Guardrail (Keel Layer 6).

Best-effort deterministic lexical guardrail checking LLM-generated drafts strictly against:
1. Bound session aliases (@M*, @P*, @T*, @H*, @D*) + homoglyph/fullwidth/spaced/glued alias
   rejection + immutable snapshot MessageRevision SHA-256 verification.
2. Verbatim quote verification («...», "...", “...”, „...“ >= 6 chars) strictly against
   archive excerpts (NEVER user query strings or titles!), masking verified quotes before
   numeric checks so legitimate quoted numbers pass (R2-8!).
3. Producer-only quantitative numbers, signed deltas, from->to rate ordering, dates, and
   Russian word-form numbers (NEVER whitelisting numbers from chat text, user queries, or
   participant display names like "Вася 97%" — closing R2-2!).
4. Speaker-to-alias attribution consistency using full names + distinctive tokens AND
   rejecting attribution of unresolved senders (sender_id IS NULL) to named participants.
5. Hetaira epistemic boundaries (composite/comparative labels, causal claims, trend sign
   reversals including negated-pair forms, and ignored Manski ambiguity warnings).

Note: Because this guardrail is lexical/rule-based rather than a formal semantic prover,
the verified Fact Card remains the primary source of truth.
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
from .verifier_attribution import (
    ABBR_G_OR_SM_RE,
    ABBR_NEVER_FINAL_RE,
    ABBR_SENT_END_RE,
    ALIAS_RE,
    INITIAL_OR_ELLIPSIS_RE,
    SENTENCE_SPLIT_RE,
    ParticipantIndex,
    strip_emphasis_preserving_names,
    verify_alias_speaker_attribution,
    verify_quotes_and_attribution,
)

# Catch fullwidth ＠, Cyrillic homoglyphs (@М9), lowercase (@m7), spaced (@ M3, @M 1),
# or glued trailing letters (@M999а)
_SUSPICIOUS_ALIAS_RE = re.compile(
    r"(?:"
    r"\uff20\s*[A-Za-zА-Яа-яЁё]\s*\d+|"
    r"@\s+[A-Za-zА-Яа-яЁё]\s*\d+|"
    r"@[MPTHD]\s+\d+|"
    r"@[mpthdМРТНДмртнд]\s*\d+|"
    r"@[MPTHD]\d+[A-Za-zА-Яа-яЁё]+"
    r")",
    re.U,
)
_NUMBER_RE = re.compile(
    r"(?<![@A-Za-zА-Яа-яЁё_\d])"
    r"([+-]?(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:[ \u00a0]\d{3})*(?:[.,]\d+)?))"
    r"\s*(%|п\.п\.|pp)?",
    re.U,
)
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_RATE_TRANSITION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:с|от|from)\s+(\d+(?:[.,]\d+)?)\s*%?\s+(?:до|на|к|to)\s+(\d+(?:[.,]\d+)?)\s*%",
        re.I | re.U,
    ),
    re.compile(
        r"\b(?:было|раньше|до)\s+(\d+(?:[.,]\d+)?)\s*%[^.!?\n]{0,30}"
        r"\b(?:стало|теперь|после)\s+(\d+(?:[.,]\d+)?)\s*%",
        re.I | re.U,
    ),
    re.compile(
        r"(\d+(?:[.,]\d+)?)\s*%\s*(?:->|→|=>)\s*(\d+(?:[.,]\d+)?)\s*%",
        re.I | re.U,
    ),
)

_RUSSIAN_WORD_NUMBER_RE = re.compile(
    r"\b("
    r"(?:двадцат\w*|тридцат\w*|сорок\w*|пятьдесят\w*|шестьдесят\w*|"
    r"семьдесят\w*|восемьдесят\w*|девяност\w*)"
    r"(?:\s+(?:один|одна|одного|два|две|двух|три|трёх|трех|четыре|четырёх|четырех|"
    r"пять|пяти|шесть|шести|семь|семи|восемь|восьми|девять|девяти))?\s+процент\w*|"
    r"(?:один|одна|одного|два|две|двух|три|трёх|трех|четыре|четырёх|четырех|"
    r"пять|пяти|шесть|шести|семь|семи|восемь|восьми|девять|девяти|"
    r"десят\w*|одиннадцат\w*|двенадцат\w*|тринадцат\w*|четырнадцат\w*|"
    r"пятнадцат\w*|шестнадцат\w*|семнадцат\w*|восемнадцат\w*|девятнадцат\w*|"
    r"сто|ста|сотн\w*)\s+процент\w*|"
    r"вдвое|втрое|вчетверо|"
    r"в\s+(?:полтора|полторы|два\s+с\s+половиной|"
    r"два|три|четыре|пять|шесть|семь|восемь|девять|десять)\s+раз\w*|"
    r"кажд\w+\s+(?:втор\w+|трет\w+|четв[её]рт\w+|пят\w+)\s+"
    r"(?:вопрос\w*|сообщени\w*|реплик\w*|участник\w*|ответ\w*)|"
    r"(?:половин\w*|треть|четверть)\s+(?:сообщений|реплик|участников|ответов|вопросов)|"
    r"две\s+трети|три\s+четверти"
    r")\b",
    re.I | re.U,
)

_FORBIDDEN_OVERCLAIM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "gated_composite_overclaim",
        re.compile(
            r"\b("
            r"(?:сам\w+|наиболее|главн\w+|более|менее)\s+(?:[а-яёa-z]+\s+и\s+)?"
            r"(?:влиятельн\w*|влиятелен|токсичн\w*|токсичен|токсик\w*|"
            r"авторитет\w*|авторитетен|убедительн\w*|убедителен|"
            r"убеждающ\w*|манипулятивн\w*|агрессивен)|"
            r"(?:сам\w+|наиболее|главн\w+|менее)\s+(?:[а-яёa-z]+\s+и\s+)?агрессивн\w*|"
            r"(?:более|менее)\s+агрессивн\w*[ \t]*[,:—–]?[ \t]*(?:чем|нежели)[ \t]+"
            r"(?!(?:прежн\w*|прежде|раньше)[ \t]*(?=[.!?…\r\n]|$))(?:@P\d+|[а-яёa-z]{2,})|"
            r"(?:влиятельнее|токсичнее|убедительнее|авторитетнее|агрессивнее)"
            r"(?:[ \t]*[,:—–]?[ \t]*(?:чем|нежели)[ \t]+"
            r"(?!(?:прежн\w*|прежде|раньше)[ \t]*(?=[.!?…\r\n]|$))(?:@P\d+|[а-яёa-z]{2,})|"
            r"\s+(?:всех|остальных|других|@P\d+|"
            r"(?!(?:прежн\w*|прежде|раньше)[ \t]*(?=[.!?…\r\n]|$))[а-яёa-z]{3,}))|"
            r"всех\s+(?:влиятельнее|токсичнее|убедительнее|авторитетнее|агрессивнее)|"
            r"(?:влиятельнее|токсичнее|авторитетнее)"
            r"(?=[.,!?;:…\r\n]|$|\s+прежн\w*|\s+прежде|\s+раньше)|"
            r"по\s+(?:убывани\w*|возрастани\w*)\s+"
            r"(?:влиян\w*|токсичност\w*|токсик\w*|власт\w*|убедительност\w*|агрессивност\w*)|"
            r"лидер\w*\s+мнений|"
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
            r"однозначно\s+стало\s+причиной|"
            r"вызвал\w*\s+(?:спад|рост|снижен\w*|конфликт|уход|падени\w*)|"
            r"(?:вызван\w*|обусловлен\w*)\s+(?:уходом|действи\w*|поведени\w*)|"
            r"из-за\s+(?:ухода\s+)?[а-яёa-z]+\s+.{0,45}\b"
            r"(?:упал\w*|снизил\w*|вырос\w*|возрос\w*|стали\s+(?:меньше|реже|больше|чаще))|"
            r"(?:упал\w*|снизил\w*|вырос\w*|возрос\w*|спад\w*|падени\w*)\s+.{0,40}\b"
            r"из-за\s+[а-яёa-z]+|"
            r"стал[аои]?\s+причиной\s+(?:спада|роста|конфликта|ухода|снижения|падения)|"
            r"причиной\s+(?:спада|роста|конфликта|ухода|снижения|падения)\s+стал\w*|"
            r"по\s+вине\s+[а-яёa-z]+|"
            r"прив[её]л\w*\s+к\s+(?:спаду|падени\w*|росту|снижени\w*|конфликт\w*|уходу)|"
            r"именно\s+(?:он\w*|она|они)\s+виноват\w*|"
            r"proves\s+that\s+.+?\s+caused|causal\s+proof"
            r")\b",
            re.I | re.U,
        ),
    ),
)

_DEFINITIVE_TREND_RE = re.compile(
    r"\b(однозначно\s+(?:вырос\w*|возрос\w*|снизил\w*|упал\w*|ухудшил\w*|улучшил\w*)|"
    r"точно\s+(?:вырос\w*|возрос\w*|снизил\w*|упал\w*)|"
    r"definitely\s+(?:increased|decreased|dropped|rose))\b",
    re.I | re.U,
)
_AMBIGUITY_ACK_RE = re.compile(
    r"\b(неоднознач\w*|пересека\w*\s+(?:0|ноль|нуль)|открыт\w*|границ\w*\s+мански|"
    r"ambiguous|crosses\s+zero|bounds|интервал\w*)\b",
    re.I | re.U,
)
_UPWARD_VERB_RE = re.compile(
    r"\b("
    r"вырос\w*|возрос\w*|раст[её]т|растут|рос|росла|росло|росли|"
    r"увеличи\w*|увеличени\w*|повыси\w*|повышени\w*|"
    r"поднял(?:ся|ась|ось|ись)|подскочи\w*|взлете\w*|прибави\w*|прирост\w*|"
    r"стал[аои]?\s+(?:заметно\s+|существенно\s+|значительно\s+)?(?:выше|больше|чаще)|"
    r"rose|increased|grew|higher"
    r")\b",
    re.I | re.U,
)
_DOWNWARD_VERB_RE = re.compile(
    r"\b("
    r"снизи\w*|снижени\w*|упа\w*|падени\w*|уменьши\w*|уменьшени\w*|"
    r"сократи\w*|сокращени\w*|просел\w*|"
    r"стал[аои]?\s+(?:заметно\s+|существенно\s+|значительно\s+)?(?:ниже|меньше|реже)|"
    r"dropped|decreased|fell|lower"
    r")\b",
    re.I | re.U,
)
_DENIED_DOWNWARD_RE = re.compile(
    r"\b(?:не\s+(?:снизи\w*|упа\w*|уменьши\w*|сократи\w*|просел\w*)|"
    r"(?:никакого|нет)\s+(?:снижени\w*|падени\w*|спада)(?:\s+не\s+было)?)\b",
    re.I | re.U,
)
_DENIED_UPWARD_RE = re.compile(
    r"\b(?:не\s+(?:вырос\w*|возрос\w*|увеличи\w*|повыси\w*|подскочи\w*)|"
    r"(?:никакого|нет)\s+(?:роста|увеличени\w*)(?:\s+не\s+было)?)\b",
    re.I | re.U,
)
_NEGATED_CLAUSE_RE = re.compile(
    r"\b(?:а\s+)?не\s+(?:упа\w*|снизи\w*|уменьши\w*|сократи\w*|вырос\w*|возрос\w*|увеличи\w*)",
    re.I | re.U,
)
_CLAUSE_SPLIT_RE = re.compile(r",\s*(?:а|но|однако|при\s+этом)\s+", re.I | re.U)
_CONCESSIVE_START_RE = re.compile(
    r"^\s*(?:хотя|несмотря\s+на|при\s+том\s+что|даже\s+если)\b", re.I | re.U
)
_PERSON_COMPOSITE_STEM_RE = re.compile(
    r"\b(?:токсичн\w*|токсичен|токсичнее|токсик(?:а|у|ом|е|и|ов|ам|ами|ах)?|"
    r"агрессивн\w*|агрессивен|агрессивнее|"
    r"влиятельн\w*|влиятелен|влиятельнее|"
    r"авторитетн\w*|авторитетен|авторитетнее|"
    r"убедительн\w*|убедителен|убедительнее|"
    r"манипулятор\w*|манипулятивн\w*)\b",
    re.I | re.U,
)
_ANY_QUOTED_UNTRUSTED_RE = re.compile(
    r"«[^»\n]*»|\"[^\"\n]*\"|“[^”\n]*”|„[^“”\"\n]*[“”\"]|‹[^›\n]*›|'[^'\n]*'"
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
    masked = _ISO_DATE_RE.sub(" ", text)
    masked = ALIAS_RE.sub(" ", masked)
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


def _strip_untrusted_text(
    text: str,
    skeleton: FactSkeleton,
    session_state: ObservatorySessionState,
) -> str:
    """Remove ALL quoted strings (incl. short single quotes), queries, handle summaries,
    and participant/thread labels before numeric or word-number whitelisting (R4-6!)."""
    cleaned = _ANY_QUOTED_UNTRUSTED_RE.sub(" ", text or "")
    scrub_targets: set[str] = set(skeleton.untrusted_strings)
    for p in session_state.list_participants():
        if p.display_name and len(p.display_name.strip()) >= 2:
            scrub_targets.add(p.display_name.strip())
    for th in session_state.list_threads():
        if th.title and len(th.title.strip()) >= 2:
            scrub_targets.add(th.title.strip())
    for h in session_state.list_handles():
        if h.summary and len(h.summary.strip()) >= 2:
            scrub_targets.add(h.summary.strip())
    for t in sorted(scrub_targets, key=len, reverse=True):
        if t:
            cleaned = cleaned.replace(t, " ")
    return cleaned


def _collect_allowed_numbers(
    skeleton: FactSkeleton,
    session_state: ObservatorySessionState,
) -> tuple[set[str], set[str]]:
    """Collect verified numbers strictly from producer stats (NEVER queries/names/chat text!)."""
    exact_allowed: set[str] = {"0"}
    negative_magnitudes: set[str] = set()

    def _add_val(norm: str, fval: float) -> None:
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

    if skeleton.trusted_numeric_values is not None:
        for raw in skeleton.trusted_numeric_values:
            parsed = _normalize_number_token(raw)
            if parsed is not None:
                _add_val(parsed[0], parsed[1])
    else:
        producer_texts = [
            *skeleton.facts,
            skeleton.verified_summary_rail,
            *skeleton.limitations,
        ]
        for txt in producer_texts:
            scrubbed = _strip_untrusted_text(txt, skeleton, session_state)
            for norm, fval, _signed, _unit, _witness in _extract_numbers_from_text(
                scrubbed, ignore_list_markers=False
            ):
                _add_val(norm, fval)

    for extra in skeleton.extra_allowed_numbers:
        parsed = _normalize_number_token(extra)
        if parsed is not None:
            _add_val(parsed[0], parsed[1])
    return exact_allowed, negative_magnitudes


def _collect_allowed_dates(
    skeleton: FactSkeleton, session_state: ObservatorySessionState
) -> set[str]:
    dates: set[str] = set()
    for txt in [
        skeleton.scope_note,
        skeleton.verified_summary_rail,
        *skeleton.facts,
        *skeleton.limitations,
    ]:
        scrubbed = _strip_untrusted_text(txt, skeleton, session_state)
        dates.update(_ISO_DATE_RE.findall(scrubbed))
    for card in skeleton.excerpts:
        dates.update(_ISO_DATE_RE.findall(card.sent_at_date))
    for msg in session_state.list_messages():
        dates.update(_ISO_DATE_RE.findall(msg.sent_at_iso))
    if session_state.archive_min_iso:
        dates.update(_ISO_DATE_RE.findall(session_state.archive_min_iso))
    if session_state.archive_max_iso:
        dates.update(_ISO_DATE_RE.findall(session_state.archive_max_iso))
    return dates


def _verify_aliases(
    clean_draft: str,
    session_state: ObservatorySessionState,
    session: Session | None,
) -> tuple[list[str], list[str], list[VerificationIssue]]:
    """Sub-verifier 1: reject malformed aliases and verify canonical session aliases + DB hashes."""
    verified_aliases: list[str] = []
    unverified_aliases: list[str] = []
    issues: list[VerificationIssue] = []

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

    seen_aliases: set[str] = set()
    for m in ALIAS_RE.finditer(clean_draft):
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
        elif prefix == "D":
            if session_state.get_dossier(alias) is None:
                unverified_aliases.append(alias)
                issues.append(
                    VerificationIssue(
                        code="unknown_dossier_alias",
                        severity="error",
                        detail=f"Referenced dossier alias {alias} does not exist in session.",
                        witness=alias,
                    )
                )
            else:
                verified_aliases.append(alias)

    return verified_aliases, unverified_aliases, issues


def _verify_dates_and_numbers(
    draft_unquoted: str,
    draft_unquoted_kept: str,
    skeleton: FactSkeleton,
    session_state: ObservatorySessionState,
) -> tuple[list[str], list[str], list[VerificationIssue]]:
    """Sub-verifier 3 & 4: ISO dates, producer-only numbers, rate transitions, and word numbers."""
    fabricated_numbers: list[str] = []
    policy_violations: list[str] = []
    issues: list[VerificationIssue] = []

    allowed_dates = _collect_allowed_dates(skeleton, session_state)
    for date_str in _ISO_DATE_RE.findall(draft_unquoted):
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

    exact_allowed, negative_magnitudes = _collect_allowed_numbers(skeleton, session_state)
    for sentence in SENTENCE_SPLIT_RE.split(draft_unquoted_kept):
        dir_probe = _NEGATED_CLAUSE_RE.sub(" ", sentence)
        has_upward = bool(_UPWARD_VERB_RE.search(dir_probe))
        has_downward = bool(_DOWNWARD_VERB_RE.search(dir_probe))

        if skeleton.observed_change_sign is not None:
            for trans_re in _RATE_TRANSITION_PATTERNS:
                for ft in trans_re.finditer(sentence):
                    p_from = _normalize_number_token(ft.group(1))
                    p_to = _normalize_number_token(ft.group(2))
                    if p_from and p_to:
                        if skeleton.observed_change_sign < 0 and p_to[1] > p_from[1]:
                            policy_violations.append("trend_direction_reversed")
                            issues.append(
                                VerificationIssue(
                                    code="trend_direction_reversed",
                                    severity="error",
                                    detail=(
                                        "Draft reversed before->after rate order relative "
                                        "to observed decline."
                                    ),
                                    witness=ft.group(0),
                                )
                            )
                        elif skeleton.observed_change_sign > 0 and p_to[1] < p_from[1]:
                            policy_violations.append("trend_direction_reversed")
                            issues.append(
                                VerificationIssue(
                                    code="trend_direction_reversed",
                                    severity="error",
                                    detail=(
                                        "Draft reversed before->after rate order relative "
                                        "to observed rise."
                                    ),
                                    witness=ft.group(0),
                                )
                            )

        for norm, fval, signed, _unit, witness in _extract_numbers_from_text(
            sentence, ignore_list_markers=True
        ):
            if norm in exact_allowed:
                if fval < 0 and has_upward and not has_downward:
                    fabricated_numbers.append(witness)
                    issues.append(
                        VerificationIssue(
                            code="sign_direction_mismatch",
                            severity="error",
                            detail=f"Negative value '{witness}' paired with upward trend verb.",
                            witness=sentence[:120],
                        )
                    )
                continue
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

    producer_joined = " ".join(
        _strip_untrusted_text(txt, skeleton, session_state)
        for txt in [skeleton.verified_summary_rail, *skeleton.facts, *skeleton.limitations]
    ).casefold()
    for wm in _RUSSIAN_WORD_NUMBER_RE.finditer(draft_unquoted):
        word_claim = wm.group(0).strip()
        if word_claim.casefold() not in producer_joined:
            fabricated_numbers.append(word_claim)
            issues.append(
                VerificationIssue(
                    code="fabricated_word_number",
                    severity="error",
                    detail=f"Quantitative word claim '{word_claim}' is absent from verified facts.",
                    witness=word_claim,
                )
            )

    return fabricated_numbers, policy_violations, issues


def _verify_epistemic_policies(
    draft_unquoted: str,
    draft_unquoted_kept: str,
    skeleton: FactSkeleton,
    p_index: ParticipantIndex,
) -> tuple[list[str], list[VerificationIssue]]:
    """Sub-verifier 6: gated composites, causal overclaims, Manski bounds, and trend polarity."""
    policy_violations: list[str] = []
    issues: list[VerificationIssue] = []

    draft_unquoted_flat = re.sub(r"[*_]+", "", draft_unquoted)
    for code, pattern in _FORBIDDEN_OVERCLAIM_PATTERNS:
        hit = pattern.search(draft_unquoted_kept) or pattern.search(draft_unquoted_flat)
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

    if "gated_composite_overclaim" not in policy_violations:
        masked_for_comp = ABBR_NEVER_FINAL_RE.sub(
            lambda m: m.group(0).replace(".", " "), draft_unquoted_kept
        )
        masked_for_comp = ABBR_SENT_END_RE.sub(
            lambda m: m.group(0).replace(".", " "), masked_for_comp
        )
        masked_for_comp = ABBR_G_OR_SM_RE.sub(
            lambda m: m.group(0).replace(".", " "), masked_for_comp
        )
        masked_for_comp = INITIAL_OR_ELLIPSIS_RE.sub(
            lambda m: m.group(0).replace(".", " "), masked_for_comp
        )
        for sent_kept in SENTENCE_SPLIT_RE.split(masked_for_comp):
            sent_flat = re.sub(r"[*_]+", "", sent_kept)
            comp_hit = _PERSON_COMPOSITE_STEM_RE.search(sent_kept) or (
                _PERSON_COMPOSITE_STEM_RE.search(sent_flat)
            )
            if comp_hit and (
                p_index.extract_mentioned_pids(sent_kept)
                | p_index.extract_mentioned_pids(sent_flat)
            ):
                policy_violations.append("gated_composite_overclaim")
                issues.append(
                    VerificationIssue(
                        code="gated_composite_overclaim",
                        severity="error",
                        detail=(
                            "Draft violates Hetaira epistemic policy "
                            "(gated_composite_overclaim)."
                        ),
                        witness=comp_hit.group(0),
                    )
                )
                break

    has_ambig_ack = bool(
        _AMBIGUITY_ACK_RE.search(draft_unquoted_kept)
        or _AMBIGUITY_ACK_RE.search(draft_unquoted_flat)
    )
    if (
        skeleton.direction_ambiguous
        and (
            _DEFINITIVE_TREND_RE.search(draft_unquoted_kept)
            or _DEFINITIVE_TREND_RE.search(draft_unquoted_flat)
        )
        and not has_ambig_ack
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
                witness=draft_unquoted[:140],
            )
        )

    if skeleton.observed_change_sign is not None:
        if (
            skeleton.observed_change_sign < 0
            and (
                _DENIED_DOWNWARD_RE.search(draft_unquoted_kept)
                or _DENIED_DOWNWARD_RE.search(draft_unquoted_flat)
            )
            and not has_ambig_ack
        ):
            policy_violations.append("trend_direction_reversed")
            issues.append(
                VerificationIssue(
                    code="trend_direction_reversed",
                    severity="error",
                    detail="Draft directly denies an observed decline without uncertainty framing.",
                    witness=draft_unquoted[:120],
                )
            )
        elif (
            skeleton.observed_change_sign > 0
            and (
                _DENIED_UPWARD_RE.search(draft_unquoted_kept)
                or _DENIED_UPWARD_RE.search(draft_unquoted_flat)
            )
            and not has_ambig_ack
        ):
            policy_violations.append("trend_direction_reversed")
            issues.append(
                VerificationIssue(
                    code="trend_direction_reversed",
                    severity="error",
                    detail="Draft directly denies an observed rise without uncertainty framing.",
                    witness=draft_unquoted[:120],
                )
            )

        dir_all = _NEGATED_CLAUSE_RE.sub(" ", draft_unquoted_flat)
        up_all = bool(_UPWARD_VERB_RE.search(dir_all))
        down_all = bool(_DOWNWARD_VERB_RE.search(dir_all))
        if skeleton.observed_change_sign < 0 and up_all and not down_all:
            policy_violations.append("trend_direction_reversed")
            issues.append(
                VerificationIssue(
                    code="trend_direction_reversed",
                    severity="error",
                    detail="Draft describes negative shift as upward growth.",
                    witness=draft_unquoted[:120],
                )
            )
        elif skeleton.observed_change_sign > 0 and down_all and not up_all:
            policy_violations.append("trend_direction_reversed")
            issues.append(
                VerificationIssue(
                    code="trend_direction_reversed",
                    severity="error",
                    detail="Draft describes positive shift as a decline.",
                    witness=draft_unquoted[:120],
                )
            )
        else:
            for sentence in SENTENCE_SPLIT_RE.split(draft_unquoted_flat):
                clauses = _CLAUSE_SPLIT_RE.split(sentence)
                if len(clauses) < 2:
                    continue
                primary = clauses[0]
                if _CONCESSIVE_START_RE.match(primary):
                    continue
                p_clean = _NEGATED_CLAUSE_RE.sub(" ", primary)
                p_up = bool(_UPWARD_VERB_RE.search(p_clean))
                p_down = bool(_DOWNWARD_VERB_RE.search(p_clean))
                if skeleton.observed_change_sign < 0 and p_up and not p_down:
                    policy_violations.append("trend_direction_reversed")
                    issues.append(
                        VerificationIssue(
                            code="trend_direction_reversed",
                            severity="error",
                            detail="Primary clause describes negative shift as upward growth.",
                            witness=primary[:120],
                        )
                    )
                elif skeleton.observed_change_sign > 0 and p_down and not p_up:
                    policy_violations.append("trend_direction_reversed")
                    issues.append(
                        VerificationIssue(
                            code="trend_direction_reversed",
                            severity="error",
                            detail="Primary clause describes positive shift as a decline.",
                            witness=primary[:120],
                        )
                    )

    return policy_violations, issues


def _finalize_verification_output(
    clean_draft: str,
    skeleton: FactSkeleton,
    *,
    has_errors: bool,
    fallback_budget_tokens: int,
) -> tuple[list[str], str, bool]:
    """Append omitted mandatory caveats on pass, or emit verified Fact Card fallback on fail."""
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
        return appended_caveats, safe_output, False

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
    return appended_caveats, safe_output, True


def verify_draft_against_skeleton(
    draft_text: str,
    skeleton: FactSkeleton,
    session_state: ObservatorySessionState,
    *,
    session: Session | None = None,
    fallback_budget_tokens: int = 750,
) -> VerificationReport:
    """Deterministically check an LLM draft against the immutable FactSkeleton and snapshot."""
    clean_draft = unicodedata.normalize("NFC", draft_text or "").strip()
    issues: list[VerificationIssue] = []

    if not clean_draft:
        issues.append(
            VerificationIssue(
                code="empty_draft",
                severity="error",
                detail="LLM draft is empty.",
                witness="",
            )
        )

    # 1. Verify canonical & suspicious aliases (+ live immutable DB SHA-256 hash)
    verified_aliases, unverified_aliases, alias_issues = _verify_aliases(
        clean_draft, session_state, session
    )
    issues.extend(alias_issues)

    # Build participant lookup tables once for quote attribution, @M* speaker checks, and policies
    p_index = ParticipantIndex.build(session_state)

    # 2. Verify verbatim quotes strictly against archive excerpts + quote-level speaker attribution
    draft_unquoted, quote_mismatches, quote_raw_issues = verify_quotes_and_attribution(
        clean_draft, skeleton, p_index, verified_aliases
    )
    speaker_mismatches = list(quote_mismatches)
    issues.extend(VerificationIssue(*raw) for raw in quote_raw_issues)

    # Strip word-edge emphasis once (preserving bound names containing '*'/'_')
    draft_unquoted_kept = strip_emphasis_preserving_names(
        draft_unquoted, list(p_index.all_display_names)
    )

    # 3 & 4. Verify ISO dates, producer-only numbers, rate transitions, and Russian word numbers
    fabricated_numbers, num_policy_violations, num_issues = _verify_dates_and_numbers(
        draft_unquoted, draft_unquoted_kept, skeleton, session_state
    )
    policy_violations = list(num_policy_violations)
    issues.extend(num_issues)

    # 5. Verify @M* alias speaker consistency & unresolved-sender isolation
    alias_mismatches, alias_speaker_raw = verify_alias_speaker_attribution(
        draft_unquoted_kept, p_index
    )
    speaker_mismatches.extend(alias_mismatches)
    issues.extend(VerificationIssue(*raw) for raw in alias_speaker_raw)

    # 6. Verify epistemic boundaries (gated composites, causal claims, Manski, trend reversals)
    ep_policy_violations, ep_issues = _verify_epistemic_policies(
        draft_unquoted, draft_unquoted_kept, skeleton, p_index
    )
    policy_violations.extend(ep_policy_violations)
    issues.extend(ep_issues)

    has_errors = any(issue.severity == "error" for issue in issues)
    appended_caveats, safe_output, used_fallback = _finalize_verification_output(
        clean_draft,
        skeleton,
        has_errors=has_errors,
        fallback_budget_tokens=fallback_budget_tokens,
    )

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
