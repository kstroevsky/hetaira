"""W-7 / Q-17 blinded recognition trials for reserved portrait profiles."""

from __future__ import annotations

import hashlib
import math
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    Participant,
    PersonFinding,
    PersonMeasure,
    PersonProfileRun,
    PortraitTrial,
    new_id,
)
from .gate import PersonActivity, comparison_group
from .service import ProfileNotFoundError, get_person_profile

TRIAL_RESERVED = "reserved"
TRIAL_COMPLETED = "completed"
DISTRACTORS = 4
Z_90 = 1.6448536269514722
_TOKEN = re.compile(r"[0-9A-Za-zА-Яа-яЁё]+", re.UNICODE)
_UUID = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)


class RecognitionError(ValueError):
    """Invalid recognition trial request."""


def _require_run(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str
) -> PersonProfileRun:
    run = session.get(PersonProfileRun, run_id)
    if run is None or run.corpus_id != corpus_id or run.snapshot_id != snapshot_id:
        raise ProfileNotFoundError("profile_run_not_found")
    return run


def _lottery(corpus_id: str, snapshot_id: str, *parts: str) -> str:
    material = ":".join(("w7r", corpus_id, snapshot_id, *parts)).encode()
    return hashlib.sha256(material).hexdigest()


def _identity_tokens(session: Session, corpus_id: str) -> set[str]:
    tokens: set[str] = set()
    for display, pseudo in session.execute(
        select(Participant.display_name, Participant.pseudonym).where(
            Participant.corpus_id == corpus_id
        )
    ).all():
        for raw in (display, pseudo):
            for token in _TOKEN.findall((raw or "").casefold()):
                if len(token) >= 2:
                    tokens.add(token)
    return tokens


def _own_word_tokens(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    participant_id: str,
) -> set[str]:
    rows = session.execute(
        select(PersonFinding.subject_key).where(
            PersonFinding.corpus_id == corpus_id,
            PersonFinding.snapshot_id == snapshot_id,
            PersonFinding.run_id == run_id,
            PersonFinding.participant_id == participant_id,
            PersonFinding.kind == "own_word",
        )
    ).all()
    tokens: set[str] = set()
    for (subject,) in rows:
        folded = (subject or "").casefold()
        if folded and not folded.startswith("p8_"):
            tokens.add(folded)
    return tokens


def _redact_line(text: str, banned: set[str]) -> str:
    cleaned = _UUID.sub(" ", text)
    parts: list[str] = []
    for token in _TOKEN.findall(cleaned):
        if token.casefold() in banned:
            continue
        parts.append(token)
    return " ".join(parts).strip()


def _shown_lines(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    participant_id: str,
    *,
    with_topics: bool,
    banned: set[str],
) -> list[str]:
    hide = set(banned) | _own_word_tokens(
        session, corpus_id, snapshot_id, run_id, participant_id
    )
    lines: list[str] = []
    measures = session.execute(
        select(PersonMeasure)
        .where(
            PersonMeasure.corpus_id == corpus_id,
            PersonMeasure.snapshot_id == snapshot_id,
            PersonMeasure.run_id == run_id,
            PersonMeasure.participant_id == participant_id,
            PersonMeasure.state == "shown",
        )
        .order_by(PersonMeasure.measure.asc())
    ).scalars()
    for row in measures:
        word = row.word or "shown"
        line = _redact_line(f"{row.measure}:{word}", hide)
        if line:
            lines.append(line)
    findings = session.execute(
        select(PersonFinding)
        .where(
            PersonFinding.corpus_id == corpus_id,
            PersonFinding.snapshot_id == snapshot_id,
            PersonFinding.run_id == run_id,
            PersonFinding.participant_id == participant_id,
            PersonFinding.state == "shown",
        )
        .order_by(PersonFinding.kind.asc(), PersonFinding.subject_key.asc())
    ).scalars()
    for row in findings:
        if row.kind == "own_word":
            continue
        if not with_topics and row.kind == "topic":
            continue
        subject = row.subject_key
        if row.kind == "if_then" and str(subject).find("pair:") >= 0:
            subject = str(subject).split("pair:", 1)[0] + "pair"
        line = _redact_line(f"{row.kind}:{subject}", hide)
        if line:
            lines.append(line)
    return lines


def _activity_map(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str
) -> dict[str, PersonActivity]:
    rows = session.execute(
        select(PersonMeasure.participant_id, PersonMeasure.cases, PersonMeasure.period).where(
            PersonMeasure.corpus_id == corpus_id,
            PersonMeasure.snapshot_id == snapshot_id,
            PersonMeasure.run_id == run_id,
        )
    ).all()
    messages: dict[str, int] = {}
    months: dict[str, set[str]] = {}
    for person_id, cases, period in rows:
        messages[person_id] = max(messages.get(person_id, 0), int(cases or 0))
        months.setdefault(person_id, set())
        if period and period != "all":
            months[person_id].add(period)
    if not months:
        for (person_id,) in session.execute(
            select(Participant.id).where(Participant.corpus_id == corpus_id)
        ).all():
            months.setdefault(person_id, {"all"})
            messages.setdefault(person_id, 1)
    return {
        person_id: PersonActivity(
            participant_id=person_id,
            messages=max(messages.get(person_id, 1), 1),
            months=frozenset(months.get(person_id) or {"all"}),
        )
        for person_id in months
    }


def _load_trials(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str
) -> list[PortraitTrial]:
    return list(
        session.execute(
            select(PortraitTrial)
            .where(
                PortraitTrial.corpus_id == corpus_id,
                PortraitTrial.snapshot_id == snapshot_id,
                PortraitTrial.run_id == run_id,
            )
            .order_by(PortraitTrial.participant_id.asc(), PortraitTrial.id.asc())
        ).scalars()
    )


def _ensure_round_two(
    session: Session, corpus_id: str, snapshot_id: str, run_id: str
) -> None:
    rows = _load_trials(session, corpus_id, snapshot_id, run_id)
    have_topics = {
        row.participant_id for row in rows if row.with_topics
    }
    bases = [row for row in rows if not row.with_topics]
    created = False
    for base in bases:
        if base.participant_id in have_topics:
            continue
        session.add(
            PortraitTrial(
                id=new_id(),
                corpus_id=corpus_id,
                run_id=run_id,
                snapshot_id=snapshot_id,
                participant_id=base.participant_id,
                state=TRIAL_RESERVED,
                with_topics=True,
                candidates=None,
                chosen_id=None,
                correct=None,
            )
        )
        created = True
    if created:
        session.flush()


def generate_recognition_trials(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    *,
    with_topics: bool = False,
) -> list[dict[str, Any]]:
    """Fill blinded candidates for reserved trials. Names and handles stay hidden."""
    _require_run(session, corpus_id, snapshot_id, run_id)
    _ensure_round_two(session, corpus_id, snapshot_id, run_id)
    reserved = [
        row
        for row in _load_trials(session, corpus_id, snapshot_id, run_id)
        if row.state == TRIAL_RESERVED
    ]
    reserved_ids = {row.participant_id for row in reserved}
    activities = _activity_map(session, corpus_id, snapshot_id, run_id)
    banned = _identity_tokens(session, corpus_id)
    generated: list[dict[str, Any]] = []
    for trial in reserved:
        if trial.with_topics != with_topics:
            continue
        target = activities.get(trial.participant_id)
        pool = [
            person_id
            for person_id in sorted(reserved_ids)
            if person_id != trial.participant_id
        ]
        if target is not None:
            members, _band = comparison_group(
                target,
                [activities[pid] for pid in pool if pid in activities],
            )
            matched = [pid for pid in members if pid in reserved_ids]
            if len(matched) >= DISTRACTORS:
                pool = matched
        ranked = sorted(
            pool,
            key=lambda person_id: _lottery(
                corpus_id, snapshot_id, trial.participant_id, person_id, str(with_topics)
            ),
        )
        distractors = ranked[:DISTRACTORS]
        candidate_ids = [trial.participant_id, *distractors]
        candidate_ids = sorted(
            candidate_ids,
            key=lambda person_id: _lottery(
                corpus_id, snapshot_id, trial.id, person_id, "order"
            ),
        )
        options = []
        token_map: dict[str, str] = {}
        for index, person_id in enumerate(candidate_ids, start=1):
            token = f"cand_{index}"
            token_map[token] = person_id
            options.append(
                {
                    "candidate_id": token,
                    "lines": _shown_lines(
                        session,
                        corpus_id,
                        snapshot_id,
                        run_id,
                        person_id,
                        with_topics=with_topics,
                        banned=banned,
                    ),
                }
            )
        trial.candidates = {
            "with_topics": with_topics,
            "options": options,
            "token_map": token_map,
        }
        generated.append(_public_trial(trial, reveal=False))
    session.flush()
    return generated


def _public_candidates(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    options = []
    for item in raw.get("options") or []:
        if not isinstance(item, dict):
            continue
        options.append(
            {
                "candidate_id": item.get("candidate_id"),
                "lines": list(item.get("lines") or []),
            }
        )
    return {"with_topics": bool(raw.get("with_topics")), "options": options}


def _public_trial(trial: PortraitTrial, *, reveal: bool) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": trial.id,
        "corpus_id": trial.corpus_id,
        "snapshot_id": trial.snapshot_id,
        "run_id": trial.run_id,
        "state": trial.state,
        "with_topics": bool(trial.with_topics),
        "candidates": _public_candidates(trial.candidates),
    }
    if reveal:
        payload["participant_id"] = trial.participant_id
        payload["chosen_id"] = trial.chosen_id
        payload["correct"] = trial.correct
    return payload


def _rounds_finished(session: Session, corpus_id: str, snapshot_id: str, run_id: str) -> bool:
    rows = _load_trials(session, corpus_id, snapshot_id, run_id)
    if not rows:
        return False
    has_plain = any(not row.with_topics for row in rows)
    has_topics = any(row.with_topics for row in rows)
    if not (has_plain and has_topics):
        return False
    return all(row.state == TRIAL_COMPLETED for row in rows)


def _resolve_choice(trial: PortraitTrial, chosen_id: str) -> str | None:
    raw = trial.candidates if isinstance(trial.candidates, dict) else {}
    token_map = raw.get("token_map") if isinstance(raw.get("token_map"), dict) else {}
    if chosen_id in token_map:
        return str(token_map[chosen_id])
    options = [
        item.get("candidate_id")
        for item in (raw.get("options") or [])
        if isinstance(item, dict)
    ]
    if chosen_id in options:
        return str(token_map.get(chosen_id) or "")
    return None


def submit_recognition_guess(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    trial_id: str,
    chosen_id: str,
) -> dict[str, Any]:
    trial = session.get(PortraitTrial, trial_id)
    if (
        trial is None
        or trial.corpus_id != corpus_id
        or trial.snapshot_id != snapshot_id
    ):
        raise ProfileNotFoundError("trial_not_found")
    if trial.state != TRIAL_RESERVED:
        raise RecognitionError("trial_not_reserved")
    resolved = _resolve_choice(trial, chosen_id)
    if not resolved:
        raise RecognitionError("chosen_id_not_in_candidates")
    trial.chosen_id = chosen_id
    trial.correct = resolved == trial.participant_id
    trial.state = TRIAL_COMPLETED
    session.flush()
    reveal = _rounds_finished(session, corpus_id, snapshot_id, trial.run_id)
    payload = _public_trial(trial, reveal=reveal)
    if reveal:
        payload["profile"] = get_person_profile(
            session, corpus_id, snapshot_id, trial.participant_id
        )
    return payload


def _wilson_interval(successes: int, n: int, z: float = Z_90) -> tuple[float, float]:
    if n <= 0:
        return 0.0, 1.0
    phat = successes / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (phat + z2 / (2.0 * n)) / denom
    margin = z * math.sqrt((phat * (1.0 - phat) / n) + z2 / (4.0 * n * n)) / denom
    return max(0.0, center - margin), min(1.0, center + margin)


def _binom_cdf(k: int, n: int, p: float) -> float:
    if p <= 0.0:
        return 1.0
    if p >= 1.0:
        return 1.0 if k >= n else 0.0
    total = 0.0
    log_term = n * math.log(1.0 - p)
    total += math.exp(log_term)
    for i in range(1, k + 1):
        log_term += math.log(n - i + 1) - math.log(i) + math.log(p) - math.log(1.0 - p)
        total += math.exp(log_term)
    return min(1.0, max(0.0, total))


def _clopper_pearson(successes: int, n: int, alpha: float = 0.10) -> tuple[float, float]:
    if n <= 0:
        return 0.0, 1.0
    if successes <= 0:
        low = 0.0
    else:
        lo, hi = 0.0, 1.0
        for _ in range(60):
            mid = (lo + hi) / 2.0
            tail = 1.0 - _binom_cdf(successes - 1, n, mid)
            if tail > alpha / 2.0:
                hi = mid
            else:
                lo = mid
        low = (lo + hi) / 2.0
    if successes >= n:
        high = 1.0
    else:
        lo, hi = 0.0, 1.0
        for _ in range(60):
            mid = (lo + hi) / 2.0
            tail = _binom_cdf(successes, n, mid)
            if tail > alpha / 2.0:
                lo = mid
            else:
                hi = mid
        high = (lo + hi) / 2.0
    return low, high


def recognition_accuracy(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    *,
    with_topics: bool | None = None,
) -> dict[str, Any]:
    _require_run(session, corpus_id, snapshot_id, run_id)
    stmt = select(PortraitTrial).where(
        PortraitTrial.corpus_id == corpus_id,
        PortraitTrial.snapshot_id == snapshot_id,
        PortraitTrial.run_id == run_id,
        PortraitTrial.state == TRIAL_COMPLETED,
    )
    if with_topics is not None:
        stmt = stmt.where(PortraitTrial.with_topics.is_(with_topics))
    rows = list(session.execute(stmt).scalars())
    n = len(rows)
    successes = sum(1 for row in rows if row.correct)
    accuracy = (successes / n) if n else None
    wilson = _wilson_interval(successes, n) if n else (None, None)
    clopper = _clopper_pearson(successes, n) if n else (None, None)
    reveal = _rounds_finished(session, corpus_id, snapshot_id, run_id)
    payload: dict[str, Any] = {
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "run_id": run_id,
        "n": n,
        "successes": successes,
        "accuracy": accuracy,
        "wilson_90": {"low": wilson[0], "high": wilson[1]},
        "clopper_pearson_90": {"low": clopper[0], "high": clopper[1]},
        "rounds_finished": reveal,
    }
    if not reveal:
        payload["accuracy"] = None
        payload["successes"] = None
    return payload
