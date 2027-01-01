"""Psych run orchestration, settings, and corpus+snapshot-scoped readers."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ...excluded_people import excluded_participants
from ...model_gateway import (
    EvidenceBundle,
    EvidenceItem,
    LocalOpenAICompatibleAdapter,
    ModelPolicy,
)
from ...models import (
    CorpusSnapshot,
    Participant,
    PersonProfileRun,
    PersonProfileSettings,
    PortraitTrial,
    PsychCapsSignature,
    PsychDayObservable,
    PsychDensityParam,
    PsychDiscourseHit,
    PsychIpcPair,
    PsychIpcPerson,
    PsychLexiconManifest,
    PsychLlmActCode,
    PsychLoreTag,
    PsychPairMeasure,
    PsychRun,
    PsychSettings,
    PsychTier2Lens,
    new_id,
    now_utc,
)
from ...ontology import PrivacyPolicy
from ..service import _identity_digest, get_profile_settings
from .caps import compute_caps_rows, replace_caps_signatures
from .cognitive import COG_FAMILIES, extract_cognitive_day_rows
from .conflict import CONFLICT_FAMILIES, extract_conflict_day_rows
from .density import compute_density_rows, replace_density_params
from .discourse import (
    extract_discourse_counts,
    extract_discourse_hits,
    replace_discourse,
    visible_discourse_counts,
    visible_discourse_hits,
)
from .humour import HUMOUR_FAMILIES, extract_humour_day_rows
from .ipc import compute_ipc_pair_rows, compute_ipc_person_rows, replace_ipc
from .observables import (
    LEXICON_VERSION,
    PSYCH_RULES_VERSION,
    SnapshotCoding,
    code_snapshot,
    extract_day_observables,
    replace_day_observables,
    write_lexicon_manifests,
)
from .questionnaires import read_questionnaires
from .relational import RELATIONAL_CAVEAT, compute_pair_measure_rows, replace_pair_measures
from .tier2 import TYPE_TOKEN, compute_tier2_rows, extract_lore_tags, replace_tier2_and_lore

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1"})
LLM_WEEK_DAYS = 7
LLM_PASSES = 3
LLM_REJECT = re.compile(
    r"\b(INTJ|INTP|ENTJ|ENTP|INFJ|INFP|ENFJ|ENFP|ISTJ|ISFJ|ESTJ|ESFJ|"
    r"ISTP|ISFP|ESTP|ESFP|IEI|ILE|4w5)\b",
    re.IGNORECASE,
)
LLM_SCHEMA = {
    "type": "object",
    "properties": {
        "codes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "message_id": {"type": "string"},
                    "span_start": {"type": "integer"},
                    "span_end": {"type": "integer"},
                    "act_id": {"type": "string"},
                    "label": {"type": ["string", "null"]},
                    "abstain": {"type": "boolean"},
                },
                "required": ["message_id", "span_start", "span_end", "act_id", "abstain"],
            },
        }
    },
    "required": ["codes"],
}


class PsychNotFoundError(LookupError):
    """Missing or foreign corpus, snapshot, participant, or psych run."""


class PsychConflictError(RuntimeError):
    """A psych run is already running, or the profile run is not finished."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _require_snapshot(session: Session, corpus_id: str, snapshot_id: str) -> CorpusSnapshot:
    snapshot = session.get(CorpusSnapshot, snapshot_id)
    if snapshot is None or snapshot.corpus_id != corpus_id:
        raise PsychNotFoundError("snapshot_not_found")
    return snapshot


def _require_participant(session: Session, corpus_id: str, participant_id: str) -> Participant:
    participant = session.get(Participant, participant_id)
    if participant is None or participant.corpus_id != corpus_id:
        raise PsychNotFoundError("participant_not_found")
    return participant


def _settings_row(session: Session, corpus_id: str) -> PsychSettings | None:
    return session.execute(
        select(PsychSettings).where(PsychSettings.corpus_id == corpus_id)
    ).scalar_one_or_none()


def get_psych_settings(session: Session, corpus_id: str) -> dict[str, Any]:
    row = _settings_row(session, corpus_id)
    if row is None:
        return {
            "corpus_id": corpus_id,
            "tier2_on": False,
            "llm_act_coding_on": False,
            "moral_discourse_others_on": False,
        }
    return {
        "corpus_id": corpus_id,
        "tier2_on": bool(row.tier2_on),
        "llm_act_coding_on": bool(row.llm_act_coding_on),
        "moral_discourse_others_on": bool(row.moral_discourse_others_on),
    }


def update_psych_settings(
    session: Session,
    corpus_id: str,
    *,
    tier2_on: bool | None = None,
    llm_act_coding_on: bool | None = None,
    moral_discourse_others_on: bool | None = None,
) -> dict[str, Any]:
    for name, value in (
        ("tier2_on", tier2_on),
        ("llm_act_coding_on", llm_act_coding_on),
        ("moral_discourse_others_on", moral_discourse_others_on),
    ):
        if value is not None and not isinstance(value, bool):
            raise ValueError(f"{name}_must_be_bool")
    row = _settings_row(session, corpus_id)
    stamp = now_utc()
    if row is None:
        row = PsychSettings(
            id=new_id(),
            corpus_id=corpus_id,
            created_at=stamp,
            tier2_on=bool(tier2_on) if tier2_on is not None else False,
            llm_act_coding_on=bool(llm_act_coding_on) if llm_act_coding_on is not None else False,
            moral_discourse_others_on=(
                bool(moral_discourse_others_on) if moral_discourse_others_on is not None else False
            ),
            updated_at=stamp,
        )
        session.add(row)
    else:
        if tier2_on is not None:
            row.tier2_on = tier2_on
        if llm_act_coding_on is not None:
            row.llm_act_coding_on = llm_act_coding_on
        if moral_discourse_others_on is not None:
            row.moral_discourse_others_on = moral_discourse_others_on
        row.updated_at = stamp
    session.flush()
    return get_psych_settings(session, corpus_id)


def _finished_profile_run(
    session: Session, corpus_id: str, snapshot_id: str
) -> PersonProfileRun:
    run = session.execute(
        select(PersonProfileRun)
        .where(
            PersonProfileRun.corpus_id == corpus_id,
            PersonProfileRun.snapshot_id == snapshot_id,
            PersonProfileRun.status == "done",
        )
        .order_by(PersonProfileRun.created_at.desc(), PersonProfileRun.id.desc())
    ).scalars().first()
    if run is None:
        raise PsychConflictError(
            "profile_run_required", "finished person_profile_runs row required"
        )
    return run


def _config_hash(
    corpus_id: str,
    snapshot_id: str,
    settings: dict[str, Any],
    *,
    llm_ready: bool = False,
    identity_digest: str | None = None,
) -> str:
    payload = {
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "rules_version": PSYCH_RULES_VERSION,
        "lexicon_version": LEXICON_VERSION,
        "settings": {
            "tier2_on": settings["tier2_on"],
            "llm_act_coding_on": settings["llm_act_coding_on"],
            "moral_discourse_others_on": settings["moral_discourse_others_on"],
        },
        "llm_ready": bool(llm_ready and settings["llm_act_coding_on"]),
        "identity_digest": identity_digest,
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def llm_endpoint_allowed(base_url: str | None) -> bool:
    if not base_url:
        return False
    parsed = urlparse(base_url)
    return parsed.scheme == "http" and parsed.hostname in LOOPBACK_HOSTS


def _llm_client(base_url: str | None, client: Any | None) -> Any | None:
    if client is not None:
        base = getattr(client, "base_url", None)
        if base is not None and not llm_endpoint_allowed(str(base)):
            return None
        return client
    if not llm_endpoint_allowed(base_url):
        return None
    return LocalOpenAICompatibleAdapter(base_url=base_url or "", model="local")


def _week_turns(coding: SnapshotCoding, person_id: str) -> list[Any]:
    turns = coding.by_person.get(person_id, [])
    if not turns:
        return []
    last_day = max(turn.day for turn in turns)
    start = last_day - LLM_WEEK_DAYS + 1
    return [turn for turn in turns if turn.day >= start]


def _parse_llm_codes(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        rows = payload.get("codes", [])
    else:
        return []
    parsed: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        blob = json.dumps(row, ensure_ascii=False)
        if LLM_REJECT.search(blob) or TYPE_TOKEN.search(blob):
            continue
        try:
            parsed.append(
                {
                    "message_id": str(row["message_id"]),
                    "span_start": int(row["span_start"]),
                    "span_end": int(row["span_end"]),
                    "act_id": str(row["act_id"])[:40],
                    "label": None if row.get("label") is None else str(row.get("label"))[:40],
                    "abstain": bool(row.get("abstain")),
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    return parsed


def _majority_or_abstain(pass_rows: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    votes: dict[tuple[str, int, int, str], int] = {}
    abstain_votes: dict[tuple[str, int, int, str], int] = {}
    for codes in pass_rows:
        seen: set[tuple[str, int, int, str]] = set()
        for code in codes:
            key = (code["message_id"], code["span_start"], code["span_end"], code["act_id"])
            if key in seen:
                continue
            seen.add(key)
            if code["abstain"]:
                abstain_votes[key] = abstain_votes.get(key, 0) + 1
            else:
                votes[key] = votes.get(key, 0) + 1
    decided: list[dict[str, Any]] = []
    for key in sorted(set(votes) | set(abstain_votes)):
        keep = votes.get(key, 0) >= 2 and votes.get(key, 0) > abstain_votes.get(key, 0)
        decided.append(
            {
                "message_id": key[0],
                "span_start": key[1],
                "span_end": key[2],
                "act_id": key[3],
                "abstain": not keep,
            }
        )
    return decided


def _maybe_llm_codes(
    session: Session,
    *,
    corpus_id: str,
    snapshot_id: str,
    run_id: str,
    settings: dict[str, Any],
    coding: SnapshotCoding,
    base_url: str | None,
    client: Any | None = None,
) -> tuple[str | None, list[dict[str, Any]]]:
    llm_pass_failures: list[dict[str, Any]] = []
    if not settings["llm_act_coding_on"]:
        return None, llm_pass_failures
    adapter = _llm_client(base_url, client)
    if adapter is None:
        return None, llm_pass_failures
    session.execute(
        delete(PsychLlmActCode).where(
            PsychLlmActCode.corpus_id == corpus_id, PsychLlmActCode.run_id == run_id
        )
    )
    model_id = str(getattr(adapter, "model", "local"))[:80]
    written = 0
    stamp = now_utc()
    policy = ModelPolicy(privacy_policy=PrivacyPolicy.LOCAL_ONLY)
    turns_by_id = {turn.message_id: turn for turn in coding.turns}
    for person_id in sorted(coding.by_person):
        week = _week_turns(coding, person_id)
        if not week:
            continue
        bundle = EvidenceBundle(
            items=[
                EvidenceItem(evidence_id=turn.message_id, text=turn.own, participant=None)
                for turn in week
            ],
            privacy_policy=PrivacyPolicy.LOCAL_ONLY,
            reason="psych_llm_act_coding",
        )
        prompt_hash = hashlib.sha256(
            json.dumps(
                [{"id": item.evidence_id, "text": item.text} for item in bundle.items],
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        pass_rows: list[list[dict[str, Any]]] = []
        for pass_index in range(LLM_PASSES):
            try:
                result = adapter.generate_structured(
                    "Code observable speech acts. Return JSON {codes:[{message_id,span_start,"
                    "span_end,act_id,label,abstain}]}. Abstain if unsure. No type names.",
                    bundle,
                    LLM_SCHEMA,
                    policy,
                )
                codes = _parse_llm_codes(getattr(result, "value", result))
            except Exception as exc:
                codes = []
                llm_pass_failures.append(
                    {
                        "pass_index": pass_index,
                        "error_type": type(exc).__name__,
                    }
                )
            pass_rows.append(codes)
            seen_keys: set[tuple[str, int, int, str]] = set()
            for code in codes:
                turn = turns_by_id.get(code["message_id"])
                if turn is None or turn.participant_id != person_id:
                    continue
                key = (
                    code["message_id"],
                    code["span_start"],
                    code["span_end"],
                    code["act_id"],
                )
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                session.add(
                    PsychLlmActCode(
                        id=new_id(),
                        corpus_id=corpus_id,
                        created_at=stamp,
                        run_id=run_id,
                        snapshot_id=snapshot_id,
                        participant_id=person_id,
                        message_id=turn.message_id,
                        revision_id=turn.revision_id,
                        span_start=code["span_start"],
                        span_end=code["span_end"],
                        act_id=code["act_id"],
                        pass_index=pass_index,
                        label=code["label"],
                        abstain=code["abstain"],
                        model_id=model_id,
                        prompt_hash=prompt_hash,
                    )
                )
                written += 1
        _majority_or_abstain(pass_rows)
    session.flush()
    if written == 0:
        return None, llm_pass_failures
    return model_id, llm_pass_failures


def run_psych_profile(
    session: Session,
    corpus_id: str,
    snapshot_id: str,
    *,
    llm_base_url: str | None = None,
    llm_client: Any | None = None,
) -> dict[str, Any]:
    _require_snapshot(session, corpus_id, snapshot_id)
    profile_run = _finished_profile_run(session, corpus_id, snapshot_id)
    running = session.execute(
        select(PsychRun).where(
            PsychRun.corpus_id == corpus_id,
            PsychRun.snapshot_id == snapshot_id,
            PsychRun.status == "running",
        )
    ).scalars().first()
    if running is not None:
        raise PsychConflictError("psych_run_running", "psych run already running")
    settings = get_psych_settings(session, corpus_id)
    llm_ready = llm_client is not None or llm_endpoint_allowed(llm_base_url)
    identity_digest = _identity_digest(session, corpus_id, snapshot_id)
    config_hash = _config_hash(
        corpus_id,
        snapshot_id,
        settings,
        llm_ready=llm_ready,
        identity_digest=identity_digest,
    )
    existing = session.execute(
        select(PsychRun)
        .where(
            PsychRun.corpus_id == corpus_id,
            PsychRun.snapshot_id == snapshot_id,
            PsychRun.status == "done",
        )
        .order_by(PsychRun.created_at.desc(), PsychRun.id.desc())
    ).scalars().first()
    if existing is not None and existing.config_hash == config_hash:
        return _run_payload(existing)

    run = PsychRun(
        id=new_id(),
        corpus_id=corpus_id,
        created_at=now_utc(),
        snapshot_id=snapshot_id,
        profile_run_id=profile_run.id,
        rules_version=PSYCH_RULES_VERSION,
        lexicon_version=LEXICON_VERSION,
        llm_model_id=None,
        config_hash=config_hash,
        status="running",
        finished_at=None,
        error_code=None,
        summary=None,
    )
    session.add(run)
    session.flush()
    try:
        coding = code_snapshot(session, corpus_id, snapshot_id)
        write_lexicon_manifests(session, corpus_id)
        day_rows = extract_day_observables(coding)
        cog_rows = extract_cognitive_day_rows(coding)
        humour_rows, humour_gate = extract_humour_day_rows(session, coding)
        conflict_rows = extract_conflict_day_rows(coding)
        all_day = day_rows + cog_rows + humour_rows + conflict_rows
        replace_day_observables(
            session,
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            run_id=run.id,
            rows=all_day,
        )
        extra = COG_FAMILIES + CONFLICT_FAMILIES
        if humour_gate == "on":
            extra = extra + HUMOUR_FAMILIES
        density_rows = compute_density_rows(
            coding, all_day, run_id=run.id, extra_families=extra
        )
        if humour_gate != "on":
            for person_id in sorted(coding.by_person):
                for family_id in HUMOUR_FAMILIES:
                    density_rows.append(
                        {
                            "participant_id": person_id,
                            "family_id": family_id,
                            "tier": 1,
                            "mu_raw": None,
                            "mu_eb": None,
                            "mu_mean": None,
                            "sigma": None,
                            "iqr": None,
                            "skew": None,
                            "peak_hi": None,
                            "peak_lo": None,
                            "low": None,
                            "high": None,
                            "days": 0,
                            "cases": 0,
                            "reliability": 0.0,
                            "shrink_weight": None,
                            "state": "off" if humour_gate == "off" else "little_data",
                            "evidence": [],
                            "counter": [],
                        }
                    )
        replace_density_params(
            session,
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            run_id=run.id,
            rows=density_rows,
        )
        caps_rows = compute_caps_rows(coding, run_id=run.id)
        replace_caps_signatures(
            session,
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            run_id=run.id,
            rows=caps_rows,
        )
        ipc_person = compute_ipc_person_rows(coding, run_id=run.id)
        ipc_pair = compute_ipc_pair_rows(coding)
        replace_ipc(
            session,
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            run_id=run.id,
            person_rows=ipc_person,
            pair_rows=ipc_pair,
        )
        hits = extract_discourse_hits(session, coding)
        counts = extract_discourse_counts(coding, hits, run_id=run.id)
        replace_discourse(
            session,
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            run_id=run.id,
            hits=hits,
            counts=counts,
        )
        pair_rows = compute_pair_measure_rows(coding, run_id=run.id)
        replace_pair_measures(
            session,
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            run_id=run.id,
            rows=pair_rows,
        )
        lore = extract_lore_tags(session, coding)
        lenses = compute_tier2_rows(coding, density_rows, tier2_on=settings["tier2_on"])
        replace_tier2_and_lore(
            session,
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            run_id=run.id,
            lenses=lenses,
            lore=lore,
        )
        model_id, llm_pass_failures = _maybe_llm_codes(
            session,
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            run_id=run.id,
            settings=settings,
            coding=coding,
            base_url=llm_base_url,
            client=llm_client,
        )
        run.llm_model_id = model_id
        run.status = "done"
        run.finished_at = now_utc()
        run.summary = {
            "turns": len(coding.turns),
            "unresolved": len(coding.unresolved),
            "day_rows": len(all_day),
            "density": len(density_rows),
            "caps": len(caps_rows),
            "ipc_person": len(ipc_person),
            "discourse_hits": len(hits),
            "pair_measures": len(pair_rows),
            "tier2": len(lenses),
            "lore": len(lore),
            "humour_gate": humour_gate,
            "llm_act_coding_on": settings["llm_act_coding_on"],
            "llm_pass_failures": llm_pass_failures,
        }
        session.flush()
        return _run_payload(run)
    except Exception:
        run.status = "failed"
        run.error_code = "failed"
        run.finished_at = now_utc()
        session.flush()
        raise


def _run_payload(run: PsychRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "corpus_id": run.corpus_id,
        "snapshot_id": run.snapshot_id,
        "profile_run_id": run.profile_run_id,
        "rules_version": run.rules_version,
        "lexicon_version": run.lexicon_version,
        "status": run.status,
        "summary": run.summary,
        "config_hash": run.config_hash,
    }


def _latest_psych_run(session: Session, corpus_id: str, snapshot_id: str) -> PsychRun:
    run = session.execute(
        select(PsychRun)
        .where(
            PsychRun.corpus_id == corpus_id,
            PsychRun.snapshot_id == snapshot_id,
            PsychRun.status == "done",
        )
        .order_by(PsychRun.created_at.desc(), PsychRun.id.desc())
    ).scalars().first()
    if run is None:
        raise PsychNotFoundError("psych_run_not_found")
    return run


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


def _hidden_partner_ids(
    session: Session, corpus_id: str, snapshot_id: str
) -> set[str]:
    excluded = set(excluded_participants(session, corpus_id))
    off_ids = {
        str(participant_id)
        for participant_id, profile_off in session.execute(
            select(PersonProfileSettings.participant_id, PersonProfileSettings.profile_off).where(
                PersonProfileSettings.corpus_id == corpus_id
            )
        )
        if profile_off
    }
    reserved_ids = {
        str(participant_id)
        for (participant_id,) in session.execute(
            select(PortraitTrial.participant_id).where(
                PortraitTrial.corpus_id == corpus_id,
                PortraitTrial.snapshot_id == snapshot_id,
                PortraitTrial.state == "reserved",
            )
        )
    }
    return excluded | off_ids | reserved_ids


def _suppressed(
    session: Session, corpus_id: str, snapshot_id: str, participant_id: str
) -> dict[str, Any] | None:
    if participant_id in excluded_participants(session, corpus_id):
        return {"reason": "excluded"}
    settings = get_profile_settings(session, corpus_id, participant_id)
    if settings["profile_off"]:
        return {"reason": "profile_off", "profile_off": True}
    if _reserved(session, corpus_id, snapshot_id, participant_id):
        return {"reason": "reserved", "state": "reserved"}
    return None


def get_psych_profile(
    session: Session, corpus_id: str, snapshot_id: str, participant_id: str
) -> dict[str, Any]:
    _require_snapshot(session, corpus_id, snapshot_id)
    _require_participant(session, corpus_id, participant_id)
    run = _latest_psych_run(session, corpus_id, snapshot_id)
    blocked = _suppressed(session, corpus_id, snapshot_id, participant_id)
    if blocked is not None:
        return {
            "corpus_id": corpus_id,
            "snapshot_id": snapshot_id,
            "participant_id": participant_id,
            "run_id": run.id,
            **blocked,
            "density": [],
            "caps": [],
            "ipc": None,
            "discourse": [],
            "pairs": [],
            "tier2": [],
            "lore": [],
        }
    settings = get_psych_settings(session, corpus_id)
    density = [
        {
            "family_id": row.family_id,
            "tier": row.tier,
            "mu_raw": row.mu_raw,
            "mu_eb": row.mu_eb,
            "mu_mean": row.mu_mean,
            "sigma": row.sigma,
            "iqr": row.iqr,
            "skew": row.skew,
            "peak_hi": row.peak_hi,
            "peak_lo": row.peak_lo,
            "low": row.low,
            "high": row.high,
            "days": row.days,
            "cases": row.cases,
            "reliability": row.reliability,
            "shrink_weight": row.shrink_weight,
            "state": row.state,
            "evidence": row.evidence,
            "counter": row.counter,
        }
        for row in session.execute(
            select(PsychDensityParam)
            .where(
                PsychDensityParam.corpus_id == corpus_id,
                PsychDensityParam.snapshot_id == snapshot_id,
                PsychDensityParam.run_id == run.id,
                PsychDensityParam.participant_id == participant_id,
            )
            .order_by(PsychDensityParam.family_id.asc())
        ).scalars()
    ]
    caps = [
        {
            "act_id": row.act_id,
            "situation_kind": row.situation_kind,
            "situation_key": row.situation_key,
            "p1": row.p1,
            "p0": row.p0,
            "e": row.e,
            "T": row.T,
            "p_value": row.p_value,
            "days_in": row.days_in,
            "days_out": row.days_out,
            "half_agree": row.half_agree,
            "state": row.state,
        }
        for row in session.execute(
            select(PsychCapsSignature).where(
                PsychCapsSignature.corpus_id == corpus_id,
                PsychCapsSignature.snapshot_id == snapshot_id,
                PsychCapsSignature.run_id == run.id,
                PsychCapsSignature.participant_id == participant_id,
            )
        ).scalars()
    ]
    ipc_row = session.execute(
        select(PsychIpcPerson).where(
            PsychIpcPerson.corpus_id == corpus_id,
            PsychIpcPerson.snapshot_id == snapshot_id,
            PsychIpcPerson.run_id == run.id,
            PsychIpcPerson.participant_id == participant_id,
        )
    ).scalar_one_or_none()
    ipc = None
    if ipc_row is not None:
        ipc = {
            "agency": ipc_row.agency,
            "communion": ipc_row.communion,
            "agency_low": ipc_row.agency_low,
            "agency_high": ipc_row.agency_high,
            "communion_low": ipc_row.communion_low,
            "communion_high": ipc_row.communion_high,
            "theta": ipc_row.theta,
            "theta_low": ipc_row.theta_low,
            "theta_high": ipc_row.theta_high,
            "octant": ipc_row.octant,
            "wedge_octants": ipc_row.wedge_octants,
            "days": ipc_row.days,
            "partners": ipc_row.partners,
            "state": ipc_row.state,
        }
    hits = [
        {
            "message_id": row.message_id,
            "revision_id": row.revision_id,
            "span_start": row.span_start,
            "span_end": row.span_end,
            "scheme": row.scheme,
            "label": row.label,
            "source": row.source,
            "day": row.day,
        }
        for row in session.execute(
            select(PsychDiscourseHit).where(
                PsychDiscourseHit.corpus_id == corpus_id,
                PsychDiscourseHit.snapshot_id == snapshot_id,
                PsychDiscourseHit.run_id == run.id,
                PsychDiscourseHit.participant_id == participant_id,
            )
        ).scalars()
    ]
    hits = visible_discourse_hits(
        hits, moral_discourse_others_on=settings["moral_discourse_others_on"]
    )
    coding = code_snapshot(session, corpus_id, snapshot_id)
    stored_hits = [
        {
            "participant_id": participant_id,
            "message_id": hit["message_id"],
            "revision_id": hit["revision_id"],
            "span_start": hit["span_start"],
            "span_end": hit["span_end"],
            "scheme": hit["scheme"],
            "label": hit["label"],
            "source": hit["source"],
            "day": hit["day"],
        }
        for hit in hits
    ]
    discourse = [
        {
            "scheme": row["scheme"],
            "label": row["label"],
            "messages": row["messages"],
            "days": row["days"],
            "low": row["low"],
            "high": row["high"],
            "state": row["state"],
        }
        for row in visible_discourse_counts(
            coding,
            stored_hits,
            run_id=run.id,
            moral_discourse_others_on=settings["moral_discourse_others_on"],
        )
        if row["participant_id"] == participant_id
    ]
    hidden_partners = _hidden_partner_ids(session, corpus_id, snapshot_id)
    pairs = [
        {
            "partner_id": row.partner_id,
            "measure": row.measure,
            "value": row.value,
            "low": row.low,
            "high": row.high,
            "days": row.days,
            "state": row.state,
            "caveat": RELATIONAL_CAVEAT,
        }
        for row in session.execute(
            select(PsychPairMeasure).where(
                PsychPairMeasure.corpus_id == corpus_id,
                PsychPairMeasure.snapshot_id == snapshot_id,
                PsychPairMeasure.run_id == run.id,
                PsychPairMeasure.participant_id == participant_id,
            )
        ).scalars()
        if row.partner_id not in hidden_partners
    ]
    ipc_pairs = [
        {
            "partner_id": row.partner_id,
            "agency": row.agency,
            "communion": row.communion,
            "complementarity": row.complementarity,
            "days": row.days,
            "state": row.state,
        }
        for row in session.execute(
            select(PsychIpcPair).where(
                PsychIpcPair.corpus_id == corpus_id,
                PsychIpcPair.snapshot_id == snapshot_id,
                PsychIpcPair.run_id == run.id,
                PsychIpcPair.participant_id == participant_id,
            )
        ).scalars()
        if row.partner_id not in hidden_partners
    ]
    tier2: list[dict[str, Any]] = []
    if settings["tier2_on"]:
        for row in session.execute(
            select(PsychTier2Lens).where(
                PsychTier2Lens.corpus_id == corpus_id,
                PsychTier2Lens.snapshot_id == snapshot_id,
                PsychTier2Lens.run_id == run.id,
                PsychTier2Lens.participant_id == participant_id,
            )
        ).scalars():
            payload = dict(row.payload or {})
            blob = json.dumps(payload, ensure_ascii=False)
            if any(token in blob for token in ("INTJ", "INFP", "quadra")):
                payload = {key: value for key, value in payload.items() if key != "quadra"}
            tier2.append(
                {
                    "lens": row.lens,
                    "payload": payload,
                    "entropy": row.entropy,
                    "entropy_norm": row.entropy_norm,
                    "state": row.state,
                    "badge": row.badge,
                }
            )
    lore = [
        {
            "message_id": row.message_id,
            "revision_id": row.revision_id,
            "span_start": row.span_start,
            "span_end": row.span_end,
            "system": row.system,
            "tag": row.tag,
            "attribution": row.attribution,
            "said_at": row.said_at.isoformat(),
            "state": row.state,
        }
        for row in session.execute(
            select(PsychLoreTag).where(
                PsychLoreTag.corpus_id == corpus_id,
                PsychLoreTag.snapshot_id == snapshot_id,
                PsychLoreTag.run_id == run.id,
                PsychLoreTag.participant_id == participant_id,
            )
        ).scalars()
    ]
    manifests = [
        {
            "scheme": row.scheme,
            "sha256": row.sha256,
            "item_count": row.item_count,
            "lexicon_version": row.lexicon_version,
        }
        for row in session.execute(
            select(PsychLexiconManifest).where(
                PsychLexiconManifest.corpus_id == corpus_id
            )
        ).scalars()
    ]
    day_count = session.execute(
        select(PsychDayObservable.id).where(
            PsychDayObservable.corpus_id == corpus_id,
            PsychDayObservable.snapshot_id == snapshot_id,
            PsychDayObservable.run_id == run.id,
            PsychDayObservable.participant_id == participant_id,
        )
    ).all()
    return {
        "corpus_id": corpus_id,
        "snapshot_id": snapshot_id,
        "participant_id": participant_id,
        "run_id": run.id,
        "profile_off": False,
        "density": density,
        "caps": caps,
        "ipc": ipc,
        "ipc_pairs": ipc_pairs,
        "discourse_hits": hits,
        "discourse": discourse,
        "pairs": pairs,
        "tier2": tier2,
        "lore": lore,
        "lexicon_manifests": manifests,
        "day_observables": len(day_count),
        "questionnaires": read_questionnaires(session, corpus_id, participant_id),
        "settings": settings,
    }


def latest_psych_run(session: Session, corpus_id: str, snapshot_id: str) -> dict[str, Any]:
    _require_snapshot(session, corpus_id, snapshot_id)
    return _run_payload(_latest_psych_run(session, corpus_id, snapshot_id))
