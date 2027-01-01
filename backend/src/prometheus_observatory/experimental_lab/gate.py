"""V-EL-5 laboratory gate: default OFF, consent, submodule flags, hard output bans."""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..excluded_people import excluded_participants
from ..models import Corpus, CorpusSnapshot, Participant, PersonProfileSettings
from ..models_profiles import ExperimentalLabSettings, PortraitTrial

RULES_VERSION = "experimental-lab-ru@0.1.0"
CONSENT_TEXT_VERSION = "lab-consent-ru@0.1.0"

SUBMODULE_FLAGS = (
    "clinical_signals",
    "cognitive_complexity",
    "sensitivity_triggers",
    "comparative_rankings",
    "csd_patterns",
    "bradley_terry",
    "cutler_breiman",
    "signed_balance",
)

WAVE4_SUBMODULES = (
    "clinical_signals",
    "cognitive_complexity",
    "sensitivity_triggers",
    "comparative_rankings",
)

_LATIN_TO_CYRILLIC = str.maketrans(
    {
        "a": "а",
        "c": "с",
        "d": "д",
        "e": "е",
        "o": "о",
        "p": "р",
        "x": "х",
        "y": "у",
        "k": "к",
        "m": "м",
        "t": "т",
        "h": "н",
        "b": "в",
        "A": "А",
        "C": "С",
        "D": "Д",
        "E": "Е",
        "O": "О",
        "P": "Р",
        "X": "Х",
        "Y": "У",
        "K": "К",
        "M": "М",
        "T": "Т",
        "H": "Н",
        "B": "В",
    }
)

_CYRILLIC_TO_LATIN = str.maketrans(
    {
        "а": "a",
        "с": "c",
        "е": "e",
        "о": "o",
        "р": "p",
        "х": "x",
        "у": "y",
        "к": "k",
        "м": "m",
        "т": "t",
        "н": "h",
        "в": "b",
        "и": "i",
        "і": "i",
        "А": "A",
        "С": "C",
        "Е": "E",
        "О": "O",
        "Р": "P",
        "Х": "X",
        "У": "Y",
        "К": "K",
        "М": "M",
        "Т": "T",
        "Н": "H",
        "В": "B",
        "И": "I",
        "І": "I",
    }
)

BANNED_LABEL_PATTERNS = (
    re.compile(r"депресси", re.IGNORECASE),
    re.compile(r"depress", re.IGNORECASE),
    re.compile(r"\bdepression\b", re.IGNORECASE),
    re.compile(r"anxiety disorder", re.IGNORECASE),
    re.compile(r"тревожн", re.IGNORECASE),
    re.compile(r"выгоран", re.IGNORECASE),
    re.compile(r"биполяр", re.IGNORECASE),
    re.compile(r"шизофрен", re.IGNORECASE),
    re.compile(r"adhd", re.IGNORECASE),
    re.compile(r"сдвг", re.IGNORECASE),
    re.compile(r"hypomania", re.IGNORECASE),
    re.compile(r"гипомани", re.IGNORECASE),
    re.compile(r"burnout diagnosis", re.IGNORECASE),
    re.compile(r"диагноз\w*\s+выгоран", re.IGNORECASE),
    re.compile(r"suicid", re.IGNORECASE),
    re.compile(r"суицид", re.IGNORECASE),
    re.compile(r"самоубий", re.IGNORECASE),
    re.compile(r"suicide[-_ ]?risk", re.IGNORECASE),
    re.compile(r"риск\w*\s+суицид", re.IGNORECASE),
    re.compile(r"\biq\b", re.IGNORECASE),
    re.compile(r"\biq\s*[:=]?\s*\d", re.IGNORECASE),
    re.compile(r"\biq[-_ ]?(score|number|percentile)\b", re.IGNORECASE),
    re.compile(r"айкью\s*\d", re.IGNORECASE),
    re.compile(r"коэффициент интеллекта\s*\d", re.IGNORECASE),
    re.compile(r"\bумный\b", re.IGNORECASE),
    re.compile(r"\bглупый\b", re.IGNORECASE),
    re.compile(r"intelligence percentile", re.IGNORECASE),
)

BANNED_KEYS = frozenset(
    {
        "diagnosis",
        "iq",
        "iq_score",
        "iq_number",
        "suicide_risk",
        "suicide_risk_score",
        "g_factor",
        "intelligence_percentile",
        "adhd",
        "сдвг",
        "depression",
        "suicide",
    }
)

BANNED_KIND_VALUES = frozenset(
    {
        "iq",
        "adhd",
        "diagnosis",
        "depression",
        "suicide",
        "suicide_risk",
        "iq_score",
        "сдвг",
        "депрессия",
        "биполяр",
        "шизофрен",
    }
)

E1_COMPETING = (
    "рабочая нагрузка или экзамен / дедлайн",
    "смена часового пояса или поездка",
    "ссора или конфликтная нить",
    "болезнь",
    "шутка / ролевая игра / цитата",
    "новый телефон или привычка набора",
    "событие всего чата",
)

E1_PPV_CAVEAT = (
    "положительная прогностическая ценность неизвестна; "
    "базовую частоту в этом чате мы не знаем"
)

E1_BASELINE_CAVEAT = (
    "сдвиг считается относительно собственной более ранней базы этого участника "
    "и сравнивается со сдвигом чата; это не диагноз"
)

E2_CONSTRUCT_CAVEAT = (
    "Измеряется наблюдаемая текстовая и аргументативная сложность в этом чате, "
    "не клинический IQ и не g-фактор."
)

E2_COMPETING = (
    "объём текста и длина реплик",
    "образование и привычный регистр",
    "тема разговора",
    "усталость или спешка",
    "шутка / короткий бантер",
)

E4_ROLE_CAVEAT = "Это роль в этом архиве, не оценка человека."


class LabError(Exception):
    """Typed laboratory error with a frozen HTTP mapping."""

    http_status = 400
    code = "lab_error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code
        self.message = message


class LabDisabledError(LabError):
    """Laboratory is off or consent is missing. PLAN §5.8 maps this to HTTP 404."""

    http_status = 404
    code = "lab_disabled"


class LabSubmoduleDisabledError(LabError):
    """Laboratory is on but the requested submodule toggle is off. HTTP 404."""

    http_status = 404
    code = "lab_submodule_disabled"


class LabNotFoundError(LabError):
    """Missing or foreign corpus, snapshot, participant, or run. HTTP 404."""

    http_status = 404
    code = "lab_not_found"


class LabConsentError(LabError, ValueError):
    """Consent boxes or consent_text_version / consented_at missing. HTTP 422."""

    http_status = 422
    code = "lab_consent_required"


class LabConflictError(LabError):
    """A laboratory run is already running for this snapshot. HTTP 409."""

    http_status = 409
    code = "lab_conflict"


class LabBannedOutputError(LabError):
    """Sanitizer refused a diagnostic, IQ, or suicide-risk payload."""

    http_status = 422
    code = "lab_banned_output"


def _as_utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text or "")


def _strip_combining_marks(text: str) -> str:
    return "".join(char for char in text if unicodedata.category(char) != "Mn")


def sanitize_scan_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text or "")
    stripped = _strip_combining_marks(normalized)
    return stripped.translate(_LATIN_TO_CYRILLIC)


def _latin_scan_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text or "")
    stripped = _strip_combining_marks(normalized)
    return stripped.translate(_CYRILLIC_TO_LATIN)


def _scan_variants(text: str) -> tuple[str, ...]:
    normalized = _strip_combining_marks(unicodedata.normalize("NFKC", text or ""))
    cyrillic_folded = normalized.translate(_LATIN_TO_CYRILLIC)
    latin_folded = normalized.translate(_CYRILLIC_TO_LATIN)
    variants = [normalized, cyrillic_folded, latin_folded]
    for item in (normalized, cyrillic_folded, latin_folded):
        collapsed_space = " ".join(item.split())
        alpha = "".join(char for char in item if char.isalpha())
        variants.append(collapsed_space)
        variants.append(alpha)
    # Preserve order while dropping duplicates.
    seen: set[str] = set()
    unique: list[str] = []
    for item in variants:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return tuple(unique)


_IQ_DISCLAIMER_MARKERS = (
    "не клинический",
    "не является",
    "не тест",
    "не измеряет",
    "not a clinical",
    "not an iq",
)


def _base_scan_text(text: str) -> str:
    return _strip_combining_marks(unicodedata.normalize("NFKC", text or ""))


def _iq_disclaimer(base_text: str, start: int | None = None) -> bool:
    folded = base_text.casefold()
    window = (
        folded
        if start is None or start > len(folded)
        else folded[max(0, start - 32) : start]
    )
    return any(marker in window for marker in _IQ_DISCLAIMER_MARKERS)


def _banned_kind_value(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    candidates: set[str] = set()
    for variant in _scan_variants(value):
        folded = variant.casefold().strip()
        candidates.add(folded)
        candidates.add("".join(char for char in folded if char.isalpha()))
        candidates.add(folded.replace("-", "_").replace(" ", "_"))
    return any(item in BANNED_KIND_VALUES for item in candidates if item)


def default_settings_payload() -> dict[str, Any]:
    payload: dict[str, Any] = {"lab_enabled": False}
    for flag in SUBMODULE_FLAGS:
        payload[flag] = False
    payload["consent_text_version"] = None
    payload["consented_at"] = None
    return payload


def settings_payload(row: ExperimentalLabSettings | None) -> dict[str, Any]:
    if row is None:
        return default_settings_payload()
    payload: dict[str, Any] = {"lab_enabled": bool(row.lab_enabled)}
    for flag in SUBMODULE_FLAGS:
        payload[flag] = bool(getattr(row, flag))
    payload["consent_text_version"] = row.consent_text_version
    consented = row.consented_at
    payload["consented_at"] = _as_utc(consented).isoformat() if consented is not None else None
    return payload


def require_corpus(session: Session, corpus_id: str) -> Corpus:
    corpus = session.get(Corpus, corpus_id)
    if corpus is None:
        raise LabNotFoundError("corpus_not_found")
    return corpus


def require_snapshot(session: Session, corpus_id: str, snapshot_id: str) -> CorpusSnapshot:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        raise LabNotFoundError("snapshot_not_found")
    return snapshot


def require_participant(session: Session, corpus_id: str, participant_id: str) -> Participant:
    participant = session.get(Participant, participant_id)
    if participant is None or participant.corpus_id != corpus_id:
        raise LabNotFoundError("participant_not_found")
    return participant


def load_settings_row(session: Session, corpus_id: str) -> ExperimentalLabSettings | None:
    return session.scalar(
        select(ExperimentalLabSettings).where(ExperimentalLabSettings.corpus_id == corpus_id)
    )


def consent_is_complete(row: ExperimentalLabSettings | None) -> bool:
    if row is None:
        return False
    if not row.consent_text_version:
        return False
    if row.consented_at is None:
        return False
    _as_utc(row.consented_at)
    return True


def require_lab_enabled(session: Session, corpus_id: str) -> ExperimentalLabSettings:
    require_corpus(session, corpus_id)
    row = load_settings_row(session, corpus_id)
    if row is None or not bool(row.lab_enabled) or not consent_is_complete(row):
        raise LabDisabledError("laboratory_disabled")
    return row


def require_submodule(session: Session, corpus_id: str, flag: str) -> ExperimentalLabSettings:
    row = require_lab_enabled(session, corpus_id)
    if flag not in SUBMODULE_FLAGS:
        raise LabNotFoundError("unknown_submodule")
    if not bool(getattr(row, flag)):
        raise LabSubmoduleDisabledError("submodule_disabled")
    return row


def profile_is_off(session: Session, corpus_id: str, participant_id: str) -> bool:
    row = session.scalar(
        select(PersonProfileSettings).where(
            PersonProfileSettings.corpus_id == corpus_id,
            PersonProfileSettings.participant_id == participant_id,
        )
    )
    return bool(row is not None and row.profile_off)


def reserved_participant_ids(
    session: Session, corpus_id: str, snapshot_id: str
) -> frozenset[str]:
    rows = session.execute(
        select(PortraitTrial.participant_id).where(
            PortraitTrial.corpus_id == corpus_id,
            PortraitTrial.snapshot_id == snapshot_id,
            PortraitTrial.state == "reserved",
        )
    ).scalars()
    return frozenset(rows)


def suppressed_participant_ids(
    session: Session, corpus_id: str, snapshot_id: str
) -> frozenset[str]:
    """profile_off, W-7 reserved holdouts, and globally excluded people."""
    suppressed = set(excluded_participants(session, corpus_id))
    suppressed.update(reserved_participant_ids(session, corpus_id, snapshot_id))
    people = session.execute(
        select(Participant.id).where(Participant.corpus_id == corpus_id)
    ).scalars()
    for participant_id in people:
        if profile_is_off(session, corpus_id, participant_id):
            suppressed.add(participant_id)
    return frozenset(suppressed)


def person_is_suppressed(
    session: Session, corpus_id: str, snapshot_id: str, participant_id: str
) -> bool:
    return participant_id in suppressed_participant_ids(session, corpus_id, snapshot_id)


def require_person_readable(
    session: Session,
    corpus_id: str,
    participant_id: str,
    snapshot_id: str | None = None,
) -> Participant:
    participant = require_participant(session, corpus_id, participant_id)
    if profile_is_off(session, corpus_id, participant_id):
        raise LabNotFoundError("profile_off")
    if participant_id in excluded_participants(session, corpus_id):
        raise LabNotFoundError("excluded")
    if snapshot_id is not None and participant_id in reserved_participant_ids(
        session, corpus_id, snapshot_id
    ):
        raise LabNotFoundError("reserved")
    return participant


def enabled_submodules(row: ExperimentalLabSettings) -> list[str]:
    return [flag for flag in SUBMODULE_FLAGS if bool(getattr(row, flag))]


def _walk_banned(value: Any, path: str) -> None:
    if isinstance(value, Mapping):
        if any(_banned_kind_value(item) for item in value.values()):
            raise LabBannedOutputError(f"banned_kind:{path}")
        for key, item in value.items():
            key_text = str(key)
            folded = sanitize_scan_text(key_text).casefold()
            latin_folded = _latin_scan_text(key_text).casefold()
            compact = folded.replace("-", "_")
            latin_compact = latin_folded.replace("-", "_")
            if (
                folded in BANNED_KEYS
                or compact in BANNED_KEYS
                or latin_folded in BANNED_KEYS
                or latin_compact in BANNED_KEYS
                or key_text.casefold() in BANNED_KEYS
                or key_text.casefold().replace("-", "_") in BANNED_KEYS
            ):
                raise LabBannedOutputError(f"banned_key:{path}.{key_text}")
            _walk_banned(item, f"{path}.{key_text}")
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _walk_banned(item, f"{path}[{index}]")
        return
    if isinstance(value, str):
        base_text = _base_scan_text(value)
        for variant in _scan_variants(value):
            for pattern in BANNED_LABEL_PATTERNS:
                prev_iq_end = 0
                for match in pattern.finditer(variant):
                    if pattern.pattern == r"\biq\b":
                        if len(variant) == len(base_text):
                            folded = base_text.casefold()
                            window = folded[max(prev_iq_end, match.start() - 32) : match.start()]
                            prev_iq_end = match.end()
                            if any(marker in window for marker in _IQ_DISCLAIMER_MARKERS):
                                continue
                        elif _iq_disclaimer(base_text, None):
                            continue
                    raise LabBannedOutputError(f"banned_label:{path}")
        return
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        leaf = path.rsplit(".", 1)[-1].casefold()
        if "iq" in leaf or "suicide" in leaf or "diagnos" in leaf or "adhd" in leaf:
            raise LabBannedOutputError(f"banned_numeric:{path}")


def sanitize_lab_payload(payload: Any) -> Any:
    """Refuse diagnostic labels, IQ numbers, and suicide-risk scores even after opt-in."""
    _walk_banned(payload, "$")
    return payload


def seed_bytes(*parts: str) -> bytes:
    material = "\n".join(parts).encode("utf-8")
    return hashlib.sha256(material).digest()


def rng_from_seed(seed: bytes) -> np.random.Generator:
    return np.random.Generator(np.random.PCG64(int.from_bytes(seed[:8], "big")))


def median(values: Sequence[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(float(item) for item in values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def mad(values: Sequence[float]) -> float:
    centre = median(values)
    if centre is None:
        return 0.0
    deviations = [abs(float(item) - centre) for item in values]
    result = median(deviations)
    return 0.0 if result is None else result


def bootstrap_interval(
    values: Sequence[float],
    *,
    seed: bytes,
    draws: int = 400,
    middle: float = 0.90,
) -> tuple[float | None, float | None, float | None]:
    if not values:
        return None, None, None
    array = np.asarray(list(values), dtype=float)
    point = float(np.median(array))
    if array.size == 1:
        return point, point, point
    rng = rng_from_seed(seed)
    samples = np.empty(draws, dtype=float)
    n = array.size
    for index in range(draws):
        picked = rng.integers(0, n, size=n)
        samples[index] = float(np.median(array[picked]))
    tail = (1.0 - middle) / 2.0
    low = float(np.quantile(samples, tail, method="linear"))
    high = float(np.quantile(samples, 1.0 - tail, method="linear"))
    return point, low, high


def intervals_overlap(
    low_a: float | None, high_a: float | None, low_b: float | None, high_b: float | None
) -> bool:
    if None in {low_a, high_a, low_b, high_b}:
        return False
    return not (high_a < low_b or high_b < low_a)  # type: ignore[operator]


def finite_or_none(value: float | None) -> float | None:
    if value is None:
        return None
    if not math.isfinite(value):
        return None
    return float(value)
