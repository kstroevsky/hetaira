from __future__ import annotations

import io
import json
import math
import os
import subprocess
import sys
import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from prometheus_observatory.importers.service import ImportService
from prometheus_observatory.models import (
    Base,
    Corpus,
    ExcludedPerson,
    Participant,
    ParticipantIdentity,
    PersonConsent,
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
    PsychQuestionnaire,
    PsychRun,
    PsychTier2Lens,
    TraitResult,
)
from prometheus_observatory.object_store import ContentAddressedStore
from prometheus_observatory.person_profiles.gate import BOOTSTRAP_90, seed_bytes
from prometheus_observatory.person_profiles.psych.caps import (
    DAYS_IN_FLOOR,
    DAYS_OUT_FLOOR,
    PERM_FAST,
    PERM_SLOW,
)
from prometheus_observatory.person_profiles.psych.density import compute_density_rows
from prometheus_observatory.person_profiles.psych.discourse import SCHEMES
from prometheus_observatory.person_profiles.psych.ipc import (
    _axes,
    _bootstrap_axes,
    _ignore_rate,
    _ipc_bootstrap_stats,
    _parent_present_on_draw,
    _person_raw,
    _raw_on_draw,
    circular_mean,
    circular_wedge,
    coding_with_resampled_person,
    compute_ipc_person_rows,
    ipc_population,
    octant_of,
    wedge_octants,
)
from prometheus_observatory.person_profiles.psych.ipc_turns import complementarity_matrix
from prometheus_observatory.person_profiles.psych.observables import (
    CodedTurn,
    SnapshotCoding,
    code_snapshot,
    extract_day_observables,
    live_lexicons,
    nfc,
    yo_distinct,
)
from prometheus_observatory.person_profiles.psych.questionnaires import (
    BFI2_FACETS,
    IPIP_REVERSE,
    PVQ_SCALES,
    PVQRR_SCALES,
    Z_BAND,
    ConsentError,
    grant_consent,
    score_instrument,
    score_questionnaire,
    withdraw_consent,
)
from prometheus_observatory.person_profiles.psych.relational import FORBIDDEN_ATTACHMENT
from prometheus_observatory.person_profiles.psych.service import (
    PsychConflictError,
    PsychNotFoundError,
    get_psych_profile,
    get_psych_settings,
    llm_endpoint_allowed,
    run_psych_profile,
    update_psych_settings,
)
from prometheus_observatory.person_profiles.psych.tier2 import TYPE_TOKEN
from prometheus_observatory.person_profiles.service import (
    run_profile_f1,
    update_profile_settings,
)


def _session() -> Session:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return Session(engine, expire_on_commit=False)


def _import_json(
    session: Session,
    tmp_path: Path,
    corpus: Corpus,
    messages: list[dict],
    *,
    chat_id: str = "psych-chat",
) -> str:
    store = ContentAddressedStore(tmp_path / f"store_{corpus.id}")
    payload = {"id": chat_id, "name": "Клуб профилей", "messages": messages}
    obj = store.put_stream(io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    result = ImportService(session).import_object(
        corpus, obj, "export.json", "application/json", "telegram"
    )
    session.commit()
    return result.snapshot_id


def _msg(
    msg_id: int,
    when: datetime,
    name: str | None,
    uid: str | None,
    text: str,
    **extra: object,
) -> dict:
    row: dict = {
        "id": msg_id,
        "type": "message",
        "date": when.isoformat(),
        "from": name,
        "from_id": uid,
        "text": text,
    }
    row.update(extra)
    return row


def _archive(days: int = 12) -> list[dict]:
    base = datetime(2025, 1, 6, 10, 0, tzinfo=UTC)
    messages: list[dict] = []
    msg_id = 1
    names = [("Анна", "u1"), ("Борис", "u2"), ("Вера", "u3"), ("Глеб", "u4")]
    for day in range(days):
        when = base + timedelta(days=day)
        question_id = msg_id
        messages.append(
            _msg(msg_id, when, "Анна", "u1", f"Как проверить шаг {day}? Нужна свобода выбора.")
        )
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=1),
                "Борис",
                "u2",
                "Спасибо. Сначала смотрим исходный фрагмент и только потом делаем вывод.",
                reply_to_message_id=question_id,
            )
        )
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=2),
                "Вера",
                "u3",
                "Кажется, равенство и забота здесь важны. Я INTJ, если это кому-то интересно.",
            )
        )
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=3),
                "Глеб",
                "u4",
                "Борис говорит про справедливость и власть. Пожалуйста, продолжим.",
            )
        )
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(hours=2),
                None,
                None,
                "Реплика без установленного автора про свободу.",
            )
        )
        msg_id += 1
        _ = names
    return messages


def _complete_reserved(session: Session, snapshot_id: str) -> None:
    rows = session.execute(
        select(PortraitTrial).where(
            PortraitTrial.snapshot_id == snapshot_id,
            PortraitTrial.state == "reserved",
        )
    ).scalars()
    for row in rows:
        row.state = "done"
    session.flush()


def _readable(session: Session, corpus_id: str, snapshot_id: str) -> Participant:
    reserved = {
        row[0]
        for row in session.execute(
            select(PortraitTrial.participant_id).where(
                PortraitTrial.snapshot_id == snapshot_id,
                PortraitTrial.state == "reserved",
            )
        ).all()
    }
    people = list(
        session.execute(
            select(Participant)
            .where(Participant.corpus_id == corpus_id)
            .order_by(Participant.id.asc())
        ).scalars()
    )
    for person in people:
        if person.id not in reserved:
            return person
    raise AssertionError("expected a non-reserved participant")


def _ready(session: Session, tmp_path: Path, *, days: int = 12) -> tuple[Corpus, str]:
    corpus = Corpus(name="Псих", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _archive(days=days))
    run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    _complete_reserved(session, snapshot_id)
    session.commit()
    return corpus, snapshot_id


def test_psych_requires_finished_profile_run(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Рано", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _archive(days=3))
    try:
        run_psych_profile(session, corpus.id, snapshot_id)
        raise AssertionError("psych run must wait for a finished profile run")
    except PsychConflictError as exc:
        assert exc.code == "profile_run_required"


def test_yo_and_nfc_are_distinct() -> None:
    assert nfc("е") != nfc("ё")
    assert yo_distinct("елка", "ёлка")
    assert nfc("е\u0308") == "ё" or nfc("ё") == "ё"


def test_settings_default_off_and_update(tmp_path: Path) -> None:
    session = _session()
    corpus, _snapshot = _ready(session, tmp_path, days=3)
    settings = get_psych_settings(session, corpus.id)
    assert settings["tier2_on"] is False
    assert settings["llm_act_coding_on"] is False
    assert settings["moral_discourse_others_on"] is False
    updated = update_psych_settings(session, corpus.id, tier2_on=True)
    assert updated["tier2_on"] is True
    assert llm_endpoint_allowed("http://127.0.0.1:11434") is True
    assert llm_endpoint_allowed("http://example.com:11434") is False


def test_run_writes_psi_tables_and_excludes_unresolved(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path)
    payload = run_psych_profile(session, corpus.id, snapshot_id)
    session.commit()
    assert payload["status"] == "done"
    run = session.get(PsychRun, payload["id"])
    assert run is not None
    assert run.profile_run_id
    people = {
        row[0]
        for row in session.execute(
            select(Participant.id).where(Participant.corpus_id == corpus.id)
        ).all()
    }
    days = list(
        session.execute(
            select(PsychDayObservable).where(PsychDayObservable.run_id == run.id)
        ).scalars()
    )
    assert days
    assert all(row.participant_id in people for row in days)
    families = {row.family_id for row in days}
    for family in (
        "soc_starts",
        "cur_questions",
        "hh_fair",
        "anx_hedge",
        "energy_rate",
    ):
        assert family in families
    manifests = list(
        session.execute(
            select(PsychLexiconManifest).where(PsychLexiconManifest.corpus_id == corpus.id)
        ).scalars()
    )
    assert manifests
    live = live_lexicons()
    for row in manifests:
        assert len(row.sha256) == 64
        assert row.item_count > 0
        blob = json.dumps({"scheme": row.scheme, "sha256": row.sha256})
        assert "свобода" not in blob
        assert "Как проверить" not in blob
        assert row.scheme in live
        assert row.item_count == len(live[row.scheme])
    schwartz19 = next(row for row in manifests if row.scheme == "schwartz19")
    live_stems = sum(len(stems) for stems in SCHEMES["schwartz19"].values())
    assert schwartz19.item_count == live_stems
    assert schwartz19.item_count > 12


def test_density_has_no_trait_names_or_clock_hours(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path)
    run_psych_profile(session, corpus.id, snapshot_id)
    session.commit()
    person = _readable(session, corpus.id, snapshot_id)
    profile = get_psych_profile(session, corpus.id, snapshot_id, person.id)
    assert profile["density"]
    blob = json.dumps(profile["density"], ensure_ascii=False).lower()
    for token in (
        "экстраверт",
        "добросовестн",
        "hour_histogram",
        "clock_hour",
        "peak_hour",
        "честный",
        "honest",
    ):
        assert token not in blob
    row = profile["density"][0]
    for key in (
        "mu_raw",
        "mu_eb",
        "mu_mean",
        "sigma",
        "iqr",
        "skew",
        "peak_hi",
        "peak_lo",
        "low",
        "high",
        "days",
        "cases",
        "reliability",
        "shrink_weight",
        "state",
        "evidence",
        "counter",
    ):
        assert key in row
    stored = list(
        session.execute(
            select(PsychDensityParam).where(
                PsychDensityParam.participant_id == person.id
            )
        ).scalars()
    )
    assert stored
    assert all(item.tier == 1 for item in stored)


def test_caps_bh_and_ipc_wedge(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path)
    run_psych_profile(session, corpus.id, snapshot_id)
    session.commit()
    caps = list(session.execute(select(PsychCapsSignature)).scalars())
    assert caps
    sample = caps[0]
    assert sample.p_value is not None
    assert sample.days_in is not None
    assert sample.half_agree is not None
    person = _readable(session, corpus.id, snapshot_id)
    profile = get_psych_profile(session, corpus.id, snapshot_id, person.id)
    assert profile["caps"]
    assert {"p1", "p0", "e", "T", "p_value", "days_in", "days_out", "half_agree"} <= set(
        profile["caps"][0]
    )
    ipc = session.execute(
        select(PsychIpcPerson).where(PsychIpcPerson.participant_id == person.id)
    ).scalar_one()
    assert ipc.wedge_octants is not None
    if ipc.octant is not None:
        assert ipc.octant in ipc.wedge_octants or len(ipc.wedge_octants) <= 2
    pairs = list(
        session.execute(
            select(PsychIpcPair).where(PsychIpcPair.participant_id == person.id)
        ).scalars()
    )
    assert pairs
    assert all(row.participant_id != row.partner_id for row in pairs)
    wedge = wedge_octants(0.0, 0.1)
    assert octant_of(0.0) in wedge


def test_discourse_hides_moral_about_others_by_default(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path)
    run_psych_profile(session, corpus.id, snapshot_id)
    session.commit()
    hits = list(session.execute(select(PsychDiscourseHit)).scalars())
    assert hits
    for hit in hits:
        assert hit.span_end > hit.span_start
        assert hit.scheme in {"schwartz10", "schwartz19", "mfq2", "liberty_talk"}
    gleb = session.execute(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Глеб"
        )
    ).scalar_one()
    _complete_reserved(session, snapshot_id)
    profile = get_psych_profile(session, corpus.id, snapshot_id, gleb.id)
    if profile.get("reason") == "reserved":
        _complete_reserved(session, snapshot_id)
        profile = get_psych_profile(session, corpus.id, snapshot_id, gleb.id)
    assert all(hit["source"] != "other" for hit in profile["discourse_hits"])
    other_hits = [hit for hit in hits if hit.participant_id == gleb.id and hit.source == "other"]
    if other_hits:
        hidden_labels = {(hit.scheme, hit.label) for hit in other_hits}
        self_labels = {
            (hit.scheme, hit.label)
            for hit in hits
            if hit.participant_id == gleb.id and hit.source != "other"
        }
        leaked = hidden_labels - self_labels
        shown = {(row["scheme"], row["label"]) for row in profile["discourse"]}
        assert leaked.isdisjoint(shown)
    update_psych_settings(session, corpus.id, moral_discourse_others_on=True)
    session.commit()
    # Settings change does not rewrite stored hits; reader uses current flag.
    opened = get_psych_profile(session, corpus.id, snapshot_id, gleb.id)
    assert opened["settings"]["moral_discourse_others_on"] is True


def test_humour_off_without_tone_and_relational_has_no_attachment(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path)
    payload = run_psych_profile(session, corpus.id, snapshot_id)
    session.commit()
    assert payload["summary"]["humour_gate"] == "off"
    person = _readable(session, corpus.id, snapshot_id)
    profile = get_psych_profile(session, corpus.id, snapshot_id, person.id)
    humour = [row for row in profile["density"] if row["family_id"].startswith("hum_")]
    assert humour
    assert all(row["state"] in {"off", "little_data"} for row in humour)
    measures = list(session.execute(select(PsychPairMeasure)).scalars())
    assert measures
    names = {row.measure for row in measures}
    assert names == {
        "lsm",
        "latency_asym",
        "volume_asym",
        "reassurance",
        "withdraw",
        "disclose_recip",
    }
    blob = json.dumps(profile["pairs"], ensure_ascii=False).lower()
    for banned in FORBIDDEN_ATTACHMENT:
        assert banned not in blob
    assert "типом привязанности" in profile["pairs"][0]["caveat"]


def test_tier2_default_off_then_on_without_type_codes(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path)
    run_psych_profile(session, corpus.id, snapshot_id)
    session.commit()
    assert list(session.execute(select(PsychTier2Lens)).scalars()) == []
    person = _readable(session, corpus.id, snapshot_id)
    profile = get_psych_profile(session, corpus.id, snapshot_id, person.id)
    assert profile["tier2"] == []
    lore = list(session.execute(select(PsychLoreTag)).scalars())
    assert lore
    assert all(row.attribution in {"self_disclosed", "peer_attributed"} for row in lore)
    update_psych_settings(session, corpus.id, tier2_on=True)
    session.commit()
    run_psych_profile(session, corpus.id, snapshot_id)
    session.commit()
    lenses = list(session.execute(select(PsychTier2Lens)).scalars())
    assert lenses
    for row in lenses:
        blob = json.dumps(row.payload, ensure_ascii=False)
        assert TYPE_TOKEN.search(blob) is None
        assert "quadra" not in blob.lower()
        assert row.entropy is not None
        assert row.entropy_norm is not None
        assert row.badge in {"experimental", "low_contrast"}
        if row.lens == "socionics_dich":
            assert "dichotomies" in (row.payload or {})
            assert "quadra" not in (row.payload or {})


def test_consent_withdraw_and_questionnaire_scoring(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path, days=3)
    person = session.execute(
        select(Participant).where(Participant.corpus_id == corpus.id)
    ).scalars().first()
    assert person is not None
    consent = grant_consent(session, corpus.id, person.id)
    session.commit()
    bfi = score_questionnaire(
        session, corpus.id, person.id, consent["id"], "bfi2_ru", [3] * 60
    )
    ipip = score_questionnaire(
        session, corpus.id, person.id, consent["id"], "ipip50_ru", [4] * 50
    )
    session.commit()
    assert bfi["alpha_used"] > 0
    assert bfi["bands"]
    assert set(BFI2_FACETS) <= set(bfi["scores"])
    assert ipip["scores"]["extraversion"] > 0
    stored = list(session.execute(select(PsychQuestionnaire)).scalars())
    traits = list(session.execute(select(TraitResult)).scalars())
    assert stored and traits
    withdraw_consent(session, corpus.id, person.id, consent["id"])
    session.commit()
    assert list(session.execute(select(PsychQuestionnaire)).scalars()) == []
    assert list(session.execute(select(TraitResult)).scalars()) == []
    leftover = session.get(PersonConsent, consent["id"])
    assert leftover is not None and leftover.withdrawn_at is not None
    _ = snapshot_id


def test_profile_off_and_cross_corpus_isolation(tmp_path: Path) -> None:
    session = _session()
    first, snap_a = _ready(session, tmp_path, days=4)
    second = Corpus(name="Другой", language="ru")
    session.add(second)
    session.commit()
    snap_b = _import_json(session, tmp_path, second, _archive(days=4), chat_id="other")
    run_profile_f1(session, second.id, snap_b)
    session.commit()
    _complete_reserved(session, snap_b)
    run_psych_profile(session, first.id, snap_a)
    run_psych_profile(session, second.id, snap_b)
    session.commit()
    person = _readable(session, first.id, snap_a)
    update_profile_settings(session, first.id, person.id, profile_off=True)
    session.commit()
    hidden = get_psych_profile(session, first.id, snap_a, person.id)
    assert hidden["reason"] == "profile_off"
    assert hidden["density"] == []
    foreign = session.execute(
        select(Participant).where(Participant.corpus_id == second.id)
    ).scalars().first()
    assert foreign is not None
    try:
        get_psych_profile(session, first.id, snap_a, foreign.id)
        raise AssertionError("foreign participant must 404")
    except PsychNotFoundError:
        pass
    runs_a = list(
        session.execute(select(PsychRun).where(PsychRun.corpus_id == first.id)).scalars()
    )
    runs_b = list(
        session.execute(select(PsychRun).where(PsychRun.corpus_id == second.id)).scalars()
    )
    assert runs_a and runs_b
    assert {row.snapshot_id for row in runs_a} == {snap_a}


def _hashseed_digest(tmp_path: Path, seed: str) -> str:
    env = os.environ.copy()
    env["PYTHONHASHSEED"] = seed
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    work = tmp_path / f"seed_{seed}"
    work.mkdir()
    script_path = work / "run_seed.py"
    script_path.write_text(
        "\n".join(
            [
                "import io, json, sys",
                "from datetime import UTC, datetime, timedelta",
                "from pathlib import Path",
                "from sqlalchemy import create_engine, select",
                "from sqlalchemy.orm import Session",
                "from prometheus_observatory.importers.service import ImportService",
                "from prometheus_observatory.models import (",
                "    Base, Corpus, Participant, PortraitTrial,",
                ")",
                "from prometheus_observatory.object_store import ContentAddressedStore",
                "from prometheus_observatory.person_profiles.psych.service import (",
                "    get_psych_profile, run_psych_profile,",
                ")",
                "from prometheus_observatory.person_profiles.service import run_profile_f1",
                "root = Path(sys.argv[1])",
                "engine = create_engine(f'sqlite:///{root / \"db.sqlite\"}')",
                "Base.metadata.create_all(engine)",
                "session = Session(engine, expire_on_commit=False)",
                "corpus = Corpus(name='Псих', language='ru')",
                "session.add(corpus)",
                "session.commit()",
                "base = datetime(2025, 1, 6, 10, 0, tzinfo=UTC)",
                "messages = []",
                "msg_id = 1",
                "for day in range(6):",
                "    when = base + timedelta(days=day)",
                "    qid = msg_id",
                "    messages.append({",
                "        'id': msg_id, 'type': 'message', 'date': when.isoformat(),",
                "        'from': 'Анна', 'from_id': 'u1',",
                "        'text': f'Как проверить шаг {day}? Нужна свобода выбора.',",
                "    })",
                "    msg_id += 1",
                "    messages.append({",
                "        'id': msg_id, 'type': 'message',",
                "        'date': (when + timedelta(minutes=1)).isoformat(),",
                "        'from': 'Борис', 'from_id': 'u2',",
                "        'text': 'Спасибо. Сначала смотрим исходный фрагмент.',",
                "        'reply_to_message_id': qid,",
                "    })",
                "    msg_id += 1",
                "store = ContentAddressedStore(root / 'store')",
                "payload = {'id': 'psych-chat', 'name': 'Клуб', 'messages': messages}",
                "raw = json.dumps(payload, ensure_ascii=False).encode('utf-8')",
                "obj = store.put_stream(io.BytesIO(raw))",
                "imported = ImportService(session).import_object(",
                "    corpus, obj, 'export.json', 'application/json', 'telegram'",
                ")",
                "snapshot_id = imported.snapshot_id",
                "session.commit()",
                "run_profile_f1(session, corpus.id, snapshot_id)",
                "session.commit()",
                "rows = session.execute(",
                "    select(PortraitTrial).where(",
                "        PortraitTrial.snapshot_id == snapshot_id,",
                "        PortraitTrial.state == 'reserved',",
                "    )",
                ").scalars()",
                "for row in rows:",
                "    row.state = 'done'",
                "session.commit()",
                "run_psych_profile(session, corpus.id, snapshot_id)",
                "session.commit()",
                "person = session.execute(",
                "    select(Participant).where(",
                "        Participant.corpus_id == corpus.id,",
                "        Participant.display_name == 'Анна',",
                "    )",
                ").scalar_one()",
                "profile = get_psych_profile(session, corpus.id, snapshot_id, person.id)",
                "density = []",
                "for row in profile['density']:",
                "    item = dict(row)",
                "    item.pop('evidence', None)",
                "    item.pop('counter', None)",
                "    density.append(item)",
                "caps = []",
                "for row in profile['caps']:",
                "    item = dict(row)",
                "    item.pop('situation_key', None)",
                "    caps.append(item)",
                "caps.sort(key=lambda row: (",
                "    row['act_id'], row['situation_kind'], row['days_in'],",
                "    row['days_out'], str(row['p0']), str(row['p1']), str(row['p_value']),",
                "))",
                "print(json.dumps({",
                "    'density': density,",
                "    'ipc': profile['ipc'],",
                "    'caps': caps,",
                "}, sort_keys=True, default=str))",
            ]
        ),
        encoding="utf-8",
    )
    completed = subprocess.run(
        [sys.executable, str(script_path), str(work)],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return completed.stdout.strip()


def test_pythonhashseed_determinism(tmp_path: Path) -> None:
    first = _hashseed_digest(tmp_path, "1")
    second = _hashseed_digest(tmp_path, "2")
    assert first
    assert first == second


def test_density_eb_shrinks_toward_group() -> None:
    class Turn:
        def __init__(self) -> None:
            self.participant_id = "p"
            self.message_id = "m"
            self.revision_id = "r"
            self.day = 1
            self.sent_at = datetime(2025, 1, 1, tzinfo=UTC)
            self.word_count = 4
            self.is_question = False
            self.acts = frozenset()

    class Coding:
        by_person = {"a": [Turn()], "b": [Turn()]}
        turns = []

    rows = []
    for person, even_k, odd_k in (("a", 1, 3), ("b", 7, 9)):
        for day in range(20):
            k = even_k if day % 2 == 0 else odd_k
            rows.append(
                {
                    "participant_id": person,
                    "family_id": "cur_questions",
                    "day": day,
                    "k": k,
                    "n": 10,
                    "n_unresolved": 0,
                    "value": k / 10,
                }
            )
    out = compute_density_rows(Coding(), rows, run_id="run")  # type: ignore[arg-type]
    by_person = {
        row["participant_id"]: row for row in out if row["family_id"] == "cur_questions"
    }
    assert by_person["a"]["mu_raw"] is not None
    assert by_person["a"]["mu_eb"] is not None
    group = (by_person["a"]["mu_raw"] + by_person["b"]["mu_raw"]) / 2.0
    assert abs(by_person["a"]["mu_eb"] - group) < abs(by_person["a"]["mu_raw"] - group)


def test_caps_floors_and_perm_budget() -> None:
    assert DAYS_IN_FLOOR == 30
    assert DAYS_OUT_FLOOR == 60
    assert PERM_FAST == 600
    assert PERM_SLOW == 20_000


def test_circular_wedge_wraps_across_pi() -> None:
    wrap = wedge_octants(3.0, -3.0)
    linear = wedge_octants(-3.0, 3.0)
    assert wrap
    assert octant_of(3.0) in wrap or octant_of(-3.0) in wrap
    assert len(wrap) <= 3
    assert len(linear) >= len(wrap)


def test_questionnaire_published_keys() -> None:
    odd_high = [5 if i % 2 else 1 for i in range(1, 61)]
    bfi = score_instrument("bfi2_ru", odd_high)
    assert set(BFI2_FACETS) <= set(bfi["scores"])
    domain_scores = [
        bfi["scores"][name]
        for name in (
            "extraversion",
            "agreeableness",
            "conscientiousness",
            "negative_emotionality",
            "open_mindedness",
        )
    ]
    assert len(set(domain_scores)) > 1
    hex60 = score_instrument("hexaco_ru", [3] * 60)
    hex100 = score_instrument("hexaco_ru", [4] * 100)
    assert "honesty_humility" in hex60["scores"]
    assert "sincerity" in hex60["scores"]
    assert "altruism" in hex100["scores"]
    assert "modesty" in hex100["scores"]
    baseline = [3] * 100
    raised = [3] * 100
    raised[92] = 5
    before = score_instrument("hexaco_ru", baseline)
    after = score_instrument("hexaco_ru", raised)
    assert after["scores"]["patience"] < before["scores"]["patience"]
    assert after["scores"]["agreeableness"] < before["scores"]["agreeableness"]
    pvq = score_instrument("pvq_ru", [4] * 40)
    pvqrr = score_instrument("pvqrr_ru", [5] * 57)
    assert set(pvq["scores"]) == set(PVQ_SCALES)
    assert set(pvqrr["scores"]) == set(PVQRR_SCALES)
    assert len(pvqrr["scores"]) == 19
    assert set(pvqrr["scores"]) != set(pvq["scores"])


def _archive_help_and_ignore() -> list[dict]:
    base = datetime(2025, 1, 6, 10, 0, tzinfo=UTC)
    messages: list[dict] = []
    msg_id = 1
    for day in range(4):
        when = base + timedelta(days=day)
        help_id = msg_id
        messages.append(
            _msg(msg_id, when, "Анна", "u1", "Подскажите, кто знает ответ?")
        )
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=1),
                "Борис",
                "u2",
                "Помогите пожалуйста с этим шагом.",
                reply_to_message_id=help_id,
            )
        )
        msg_id += 1
        messages.append(
            _msg(
                msg_id,
                when + timedelta(minutes=2),
                "Вера",
                "u3",
                "Анна, я отвечу на твой вопрос позже.",
                reply_to_message_id=help_id,
            )
        )
        msg_id += 1
        messages.append(
            _msg(msg_id, when + timedelta(minutes=3), "Глеб", "u4", "Обычная реплика без вопроса.")
        )
        msg_id += 1
    return messages


def test_comp_help_and_ignores_direct_address(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Помощь", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _archive_help_and_ignore())
    run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    coding = code_snapshot(session, corpus.id, snapshot_id)
    people = {
        row.display_name: row.id
        for row in session.execute(
            select(Participant).where(Participant.corpus_id == corpus.id)
        ).scalars()
    }
    anna = people["Анна"]
    boris = people["Борис"]
    gleb = people["Глеб"]
    rows = extract_day_observables(coding)
    anna_help = [
        row
        for row in rows
        if row["participant_id"] == anna and row["family_id"] == "comp_help"
    ]
    gleb_help = [
        row
        for row in rows
        if row["participant_id"] == gleb and row["family_id"] == "comp_help"
    ]
    assert anna_help
    assert all(row["n"] == 0 for row in gleb_help)
    raw = _person_raw(coding)
    assert raw[anna]["ignores_direct_address"] > 0.0
    assert raw[boris]["ignores_direct_address"] is None


class _LoopbackCoder:
    base_url = "http://127.0.0.1:9"
    model = "loopback-test"

    def generate_structured(self, task, bundle, output_schema, policy):
        codes = []
        for item in bundle.items:
            codes.append(
                {
                    "message_id": item.evidence_id,
                    "span_start": 0,
                    "span_end": min(4, len(item.text)),
                    "act_id": "warm_reply",
                    "label": "warm",
                    "abstain": False,
                }
            )

        class Result:
            value = {"codes": codes}

        _ = (task, output_schema, policy)
        return Result()


def test_llm_act_coding_requires_loopback_client(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path, days=3)
    update_psych_settings(session, corpus.id, llm_act_coding_on=True)
    session.commit()
    bare = run_psych_profile(session, corpus.id, snapshot_id)
    session.commit()
    run = session.get(PsychRun, bare["id"])
    assert run is not None
    assert run.llm_model_id is None
    assert list(session.execute(select(PsychLlmActCode)).scalars()) == []
    coded = run_psych_profile(
        session,
        corpus.id,
        snapshot_id,
        llm_base_url="http://127.0.0.1:9",
        llm_client=_LoopbackCoder(),
    )
    session.commit()
    coded_run = session.get(PsychRun, coded["id"])
    assert coded_run is not None
    rows = list(session.execute(select(PsychLlmActCode)).scalars())
    assert rows
    assert coded_run.llm_model_id == "loopback-test"
    assert {row.pass_index for row in rows} == {0, 1, 2}


def _archive_shown(days: int = 96) -> list[dict]:
    base = datetime(2025, 1, 6, 10, 0, tzinfo=UTC)
    names = [
        ("Анна", "u1"),
        ("Борис", "u2"),
        ("Вера", "u3"),
        ("Глеб", "u4"),
        ("Дина", "u5"),
        ("Егор", "u6"),
        ("Жанна", "u7"),
        ("Илья", "u8"),
    ]
    messages: list[dict] = []
    msg_id = 1
    for day in range(days):
        when = base + timedelta(days=day)
        if day < 36:
            question_id = msg_id
            messages.append(_msg(msg_id, when, "Борис", "u2", f"Как проверить шаг {day}?"))
            msg_id += 1
            messages.append(
                _msg(
                    msg_id,
                    when + timedelta(minutes=1),
                    "Анна",
                    "u1",
                    "Понимаю, сначала смотрим исходный фрагмент.",
                    reply_to_message_id=question_id,
                )
            )
            msg_id += 1
        else:
            messages.append(
                _msg(msg_id, when, "Анна", "u1", "Обычная спокойная реплика без вопроса сегодня.")
            )
            msg_id += 1
            messages.append(
                _msg(
                    msg_id,
                    when + timedelta(minutes=1),
                    "Борис",
                    "u2",
                    "Спасибо, продолжим спокойно.",
                    reply_to_message_id=msg_id - 1,
                )
            )
            msg_id += 1
        for index, (name, uid) in enumerate(names[2:], start=2):
            text = "Спасибо." if index % 2 == 0 else "Кажется, можно продолжить."
            extra = 2 if index == 2 else 1
            for copy in range(extra):
                messages.append(
                    _msg(
                        msg_id,
                        when + timedelta(minutes=3 + index + copy),
                        name,
                        uid,
                        text,
                    )
                )
                msg_id += 1
    return messages


def test_shown_density_caps_ipc_paths(tmp_path: Path) -> None:
    session = _session()
    corpus = Corpus(name="Длинный", language="ru")
    session.add(corpus)
    session.commit()
    snapshot_id = _import_json(session, tmp_path, corpus, _archive_shown())
    run_profile_f1(session, corpus.id, snapshot_id)
    session.commit()
    _complete_reserved(session, snapshot_id)
    session.commit()
    run_psych_profile(session, corpus.id, snapshot_id)
    session.commit()
    anna = session.execute(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    ).scalar_one()
    _complete_reserved(session, snapshot_id)
    profile = get_psych_profile(session, corpus.id, snapshot_id, anna.id)
    if profile.get("reason") == "reserved":
        _complete_reserved(session, snapshot_id)
        profile = get_psych_profile(session, corpus.id, snapshot_id, anna.id)
    assert any(row["state"] == "shown" for row in profile["density"])
    caps = list(
        session.execute(
            select(PsychCapsSignature).where(PsychCapsSignature.participant_id == anna.id)
        ).scalars()
    )
    assert any(row.days_in >= 30 and row.days_out >= 60 for row in caps)
    assert any(row.state == "shown" for row in caps)
    ipc = session.execute(
        select(PsychIpcPerson).where(PsychIpcPerson.participant_id == anna.id)
    ).scalar_one()
    assert ipc.days >= 20
    assert ipc.state == "shown"
    pairs = list(
        session.execute(
            select(PsychIpcPair).where(
                PsychIpcPair.participant_id == anna.id, PsychIpcPair.state == "shown"
            )
        ).scalars()
    )
    assert pairs
    assert any(
        row.complementarity is not None and row.complementarity != 1.0 for row in pairs
    ) or any(row.agency != 0.0 or row.communion != 0.0 for row in pairs)
    coding = code_snapshot(session, corpus.id, snapshot_id)
    raw = _person_raw(coding)
    population = ipc_population(raw)
    assert len(population) >= 8
    assert any(row.agency != 0.0 or row.communion != 0.0 for row in pairs)


def test_ipip50_official_reverse_means_and_sem_scale() -> None:
    assert frozenset(
        {6, 16, 26, 36, 46, 2, 12, 22, 32, 8, 18, 28, 38, 4, 14, 24, 29, 34, 39, 44, 49, 10, 20, 30}
    ) == IPIP_REVERSE
    assert 42 not in IPIP_REVERSE
    assert 45 not in IPIP_REVERSE
    assert 48 not in IPIP_REVERSE
    all_five = score_instrument("ipip50_ru", [5] * 50)
    all_one = score_instrument("ipip50_ru", [1] * 50)
    assert all_five["scores"]["extraversion"] == 3.0
    assert all_five["scores"]["agreeableness"] == 3.4
    assert all_five["scores"]["conscientiousness"] == 3.4
    assert all_five["scores"]["emotional_stability"] == 1.8
    assert all_five["scores"]["intellect"] == 3.8
    assert all_one["scores"]["extraversion"] == 3.0
    assert all_one["scores"]["agreeableness"] == 2.6
    assert all_one["scores"]["emotional_stability"] == 4.2
    mixed = [5 if i % 2 else 1 for i in range(50)]
    scored = score_instrument("ipip50_ru", mixed)
    band = scored["bands"]["extraversion"]
    assert 1.0 <= scored["scores"]["extraversion"] <= 5.0
    assert band["sem"] == band["sem"]
    half = Z_BAND * band["sem"]
    assert abs((band["high"] - band["low"]) / 2.0 - half) < 1e-9
    assert band["sem"] < 2.0
    bfi = score_instrument("bfi2_ru", [5] * 60)
    assert 1.0 <= bfi["scores"]["extraversion"] <= 5.0
    hexaco = score_instrument("hexaco_ru", [4] * 60)
    assert 1.0 <= hexaco["scores"]["honesty_humility"] <= 5.0


def test_pvq_mrat_centering_and_strict_likert() -> None:
    pvqrr = score_instrument("pvqrr_ru", [6] * 57)
    assert all(value == 0.0 for value in pvqrr["scores"].values())
    assert all(value == 6.0 for value in pvqrr["raw_means"].values())
    pvq = score_instrument("pvq_ru", [6] * 40)
    assert all(value == 0.0 for value in pvq["scores"].values())
    try:
        score_instrument("ipip50_ru", [True] + [3] * 49)
        raise AssertionError("bool Likert answers must be rejected")
    except ConsentError as exc:
        assert str(exc) == "answer_out_of_range"
    try:
        score_instrument("ipip50_ru", [6] * 50)
        raise AssertionError("IPIP-50 must reject values above 5")
    except ConsentError as exc:
        assert str(exc) == "answer_out_of_range"
    try:
        score_instrument("bfi2_ru", [3.0] * 60)
        raise AssertionError("non-int Likert answers must be rejected")
    except ConsentError as exc:
        assert str(exc) == "answer_out_of_range"
    pvq_ok = score_instrument("pvq_ru", [6] * 40)
    assert pvq_ok["mrat"] == 6.0


def _coded_turn(
    message_id: str,
    participant_id: str,
    external_id: str,
    day: int,
    *,
    reply_to: str | None = None,
) -> CodedTurn:
    when = datetime(2025, 1, 6 + day, 10, 0, tzinfo=UTC)
    return CodedTurn(
        message_id=message_id,
        revision_id=f"r-{message_id}",
        participant_id=participant_id,
        conversation_id="c1",
        external_id=external_id,
        reply_to_external_id=reply_to,
        sent_at=when,
        day=day,
        text="текст",
        own="текст",
        talk_id="t1",
        kinds=0,
        acts=frozenset(),
        nouns=(),
        word_count=1,
        is_question=False,
    )


def test_ipc_bootstrap_resamples_ignore_rate_and_missing_ignore() -> None:
    anna_d0 = _coded_turn("a0", "anna", "1", 0)
    boris_d0 = _coded_turn("b0", "boris", "2", 0, reply_to="1")
    anna_reply_d0 = _coded_turn("a0r", "anna", "3", 0, reply_to="2")
    anna_d1 = _coded_turn("a1", "anna", "4", 1)
    boris_d1 = _coded_turn("b1", "boris", "5", 1, reply_to="4")
    turns = (anna_d0, boris_d0, anna_reply_d0, anna_d1, boris_d1)
    coding = SnapshotCoding(
        corpus_id="corp",
        snapshot_id="snap",
        h0=0,
        turns=turns,
        unresolved=(),
        by_person={"anna": [anna_d0, anna_reply_d0, anna_d1], "boris": [boris_d0, boris_d1]},
        first_day={"anna": 0, "boris": 0},
    )
    assert _ignore_rate(coding, "anna") == 0.5
    day0 = coding_with_resampled_person(coding, "anna", [anna_d0, anna_reply_d0])
    day1 = coding_with_resampled_person(coding, "anna", [anna_d1])
    assert _ignore_rate(day0, "anna") == 0.0
    assert _ignore_rate(day1, "anna") == 1.0
    lonely = SnapshotCoding(
        corpus_id="corp",
        snapshot_id="snap",
        h0=0,
        turns=(anna_d0,),
        unresolved=(),
        by_person={"anna": [anna_d0]},
        first_day={"anna": 0},
    )
    assert _ignore_rate(lonely, "anna") is None
    raw = _person_raw(lonely)
    assert raw["anna"]["ignores_direct_address"] is None


_IPC_FIXTURE_PEOPLE = tuple(f"p{i}" for i in range(8))


def _ipc_fixture_turn(
    index: int,
    participant_id: str,
    day: int,
    *,
    reply_to: str | None = None,
    acts: tuple[str, ...] = (),
    word_count: int = 4,
) -> CodedTurn:
    when = datetime(2025, 1, 1, 10, 0, tzinfo=UTC) + timedelta(days=day, minutes=index)
    return CodedTurn(
        message_id=f"m{index}",
        revision_id=f"r{index}",
        participant_id=participant_id,
        conversation_id="c1",
        external_id=str(index),
        reply_to_external_id=reply_to,
        sent_at=when,
        day=day,
        text="текст",
        own="текст",
        talk_id="t1",
        kinds=0,
        acts=frozenset(acts),
        nouns=(),
        word_count=word_count,
        is_question="help_question" in acts,
    )


def _ipc_coding_from_turns(turns: list[CodedTurn]) -> SnapshotCoding:
    by_person: dict[str, list[CodedTurn]] = {pid: [] for pid in _IPC_FIXTURE_PEOPLE}
    for turn in turns:
        by_person[turn.participant_id].append(turn)
    return SnapshotCoding(
        corpus_id="corp",
        snapshot_id="snap",
        h0=0,
        turns=tuple(turns),
        unresolved=(),
        by_person=by_person,
        first_day={pid: 0 for pid in _IPC_FIXTURE_PEOPLE},
    )


def _ipc_background_turns() -> tuple[list[CodedTurn], int]:
    turns: list[CodedTurn] = []
    index = 0
    for day in range(20):
        for pid in _IPC_FIXTURE_PEOPLE:
            acts: list[str] = []
            if (day + int(pid[1])) % 3 == 0:
                acts.append("direct")
            if (day + int(pid[1])) % 4 == 0:
                acts.append("thanks")
            if (day + int(pid[1])) % 5 == 0:
                acts.append("repair")
            turns.append(_ipc_fixture_turn(index, pid, day, acts=tuple(acts)))
            index += 1
    return turns, index


def _reference_bootstrap_axes(
    coding: SnapshotCoding,
    person_id: str,
    population: list[str],
    run_id: str,
) -> tuple[float, float, float, float, float, float, float, float, float]:
    turns = coding.by_person.get(person_id, [])
    days = sorted({turn.day for turn in turns})
    raw = _person_raw(coding)
    agency, communion = _axes(raw, person_id, population)
    theta = math.atan2(communion, agency)
    if len(days) < 2:
        return agency, agency, agency, communion, communion, communion, theta, theta, theta
    rng = np.random.Generator(
        np.random.PCG64(int.from_bytes(seed_bytes(run_id, person_id, "ipc")[:8], "big"))
    )
    samples_a = np.empty(BOOTSTRAP_90, dtype=float)
    samples_c = np.empty(BOOTSTRAP_90, dtype=float)
    samples_t = np.empty(BOOTSTRAP_90, dtype=float)
    by_day: dict[int, list[CodedTurn]] = defaultdict(list)
    for turn in turns:
        by_day[turn.day].append(turn)
    for draw in range(BOOTSTRAP_90):
        picked = [days[int(i)] for i in rng.integers(0, len(days), size=len(days))]
        fake_turns = [turn for day in picked for turn in by_day[day]]
        fake = coding_with_resampled_person(coding, person_id, fake_turns)
        fake_raw = _person_raw(fake)
        a, c = _axes(fake_raw, person_id, population)
        samples_a[draw] = a
        samples_c[draw] = c
        samples_t[draw] = math.atan2(c, a)
    a_low = float(np.quantile(samples_a, 0.05, method="linear"))
    a_high = float(np.quantile(samples_a, 0.95, method="linear"))
    c_low = float(np.quantile(samples_c, 0.05, method="linear"))
    c_high = float(np.quantile(samples_c, 0.95, method="linear"))
    t_low, t_high = circular_wedge(samples_t, circular_mean(samples_t))
    return agency, a_low, a_high, communion, c_low, c_high, theta, t_low, t_high


def _assert_bootstrap_close(
    got: tuple[float, ...], expected: tuple[float, ...], *, label: str
) -> None:
    assert len(got) == len(expected)
    for left, right in zip(got, expected, strict=True):
        assert math.isclose(left, right, abs_tol=1e-11, rel_tol=0.0), (
            f"{label}: {got} != {expected}"
        )


def _assert_draw_raw_close(
    coding: SnapshotCoding, person_id: str, picked: list[int]
) -> dict[str, dict[str, float | None]]:
    by_day: dict[int, list[CodedTurn]] = defaultdict(list)
    for turn in coding.by_person[person_id]:
        by_day[turn.day].append(turn)
    fake_turns = [turn for day in picked for turn in by_day[day]]
    expected = _person_raw(coding_with_resampled_person(coding, person_id, fake_turns))
    multiplicity: dict[int, int] = {}
    for day in picked:
        multiplicity[day] = multiplicity.get(day, 0) + 1
    got = _raw_on_draw(
        _ipc_bootstrap_stats(coding), person_id, set(multiplicity), multiplicity
    )
    for pid, blob in expected.items():
        for key, value in blob.items():
            if key in {"days", "messages"}:
                continue
            observed = got[pid][key]
            if value is None or observed is None:
                assert observed is value, f"{person_id} {picked} {pid} {key}"
                continue
            assert math.isclose(float(observed), float(value), abs_tol=1e-11, rel_tol=0.0), (
                f"{person_id} {picked} {pid} {key}: {observed} != {value}"
            )
    return expected


def _assert_fixture_bootstrap_parity(coding: SnapshotCoding, person_id: str) -> None:
    raw = _person_raw(coding)
    population = ipc_population(raw)
    assert len(population) >= 8
    expected = _reference_bootstrap_axes(coding, person_id, population, "ipc-eq")
    got = _bootstrap_axes(coding, person_id, population, "ipc-eq")
    _assert_bootstrap_close(got, expected, label=person_id)


def test_ipc_bootstrap_self_reply_help_matches_turn_resampling() -> None:
    turns, index = _ipc_background_turns()
    help_id = str(index)
    turns.append(_ipc_fixture_turn(index, "p0", 0, acts=("help_question",)))
    index += 1
    turns.append(_ipc_fixture_turn(index, "p0", 1, reply_to=help_id))
    coding = _ipc_coding_from_turns(turns)
    raw = _person_raw(coding)
    assert raw["p0"]["answers_help"] is not None and raw["p0"]["answers_help"] > 0.0
    p0_days = sorted({turn.day for turn in coding.by_person["p0"]})
    omitted = _assert_draw_raw_close(coding, "p0", [day for day in p0_days if day != 0])
    kept = _assert_draw_raw_close(coding, "p0", p0_days)
    duplicated = _assert_draw_raw_close(
        coding, "p0", ([0, 0] + [day for day in p0_days if day != 0])[: len(p0_days)]
    )
    assert omitted["p0"]["answers_help"] == 0.0
    assert kept["p0"]["answers_help"] is not None and kept["p0"]["answers_help"] > 0.0
    assert duplicated["p0"]["answers_help"] is not None
    _assert_fixture_bootstrap_parity(coding, "p0")


def test_ipc_bootstrap_cross_person_help_matches_turn_resampling() -> None:
    turns, index = _ipc_background_turns()
    help_id = str(index)
    turns.append(_ipc_fixture_turn(index, "p0", 2, acts=("help_question",)))
    index += 1
    turns.append(_ipc_fixture_turn(index, "p1", 3, reply_to=help_id))
    coding = _ipc_coding_from_turns(turns)
    raw = _person_raw(coding)
    assert raw["p1"]["answers_help"] is not None and raw["p1"]["answers_help"] > 0.0
    p0_days = sorted({turn.day for turn in coding.by_person["p0"]})
    omitted = _assert_draw_raw_close(coding, "p0", [day for day in p0_days if day != 2])
    duplicated = _assert_draw_raw_close(
        coding, "p0", ([2, 2] + [day for day in p0_days if day != 2])[: len(p0_days)]
    )
    assert omitted["p1"]["answers_help"] == 0.0
    assert duplicated["p1"]["answers_help"] == raw["p1"]["answers_help"]
    _assert_fixture_bootstrap_parity(coding, "p0")
    _assert_fixture_bootstrap_parity(coding, "p1")


def test_ipc_bootstrap_missing_parent_help_stays_zero() -> None:
    turns, index = _ipc_background_turns()
    turns.append(_ipc_fixture_turn(index, "p1", 4, reply_to="missing-parent"))
    coding = _ipc_coding_from_turns(turns)
    raw = _person_raw(coding)
    assert raw["p1"]["answers_help"] == 0.0
    assert _parent_present_on_draw(None, None, "p0", {0, 1, 2, 3, 4}) is False
    p0_days = sorted({turn.day for turn in coding.by_person["p0"]})
    drawn = _assert_draw_raw_close(coding, "p0", p0_days)
    omitted = _assert_draw_raw_close(coding, "p0", p0_days[1:] + p0_days[:1])
    assert drawn["p1"]["answers_help"] == 0.0
    assert omitted["p1"]["answers_help"] == 0.0
    _assert_fixture_bootstrap_parity(coding, "p0")
    _assert_fixture_bootstrap_parity(coding, "p1")


def test_ipc_bootstrap_zero_ignore_opportunities_stay_none() -> None:
    turns, index = _ipc_background_turns()
    parent_id = str(index)
    turns.append(_ipc_fixture_turn(index, "p0", 5))
    index += 1
    turns.append(_ipc_fixture_turn(index, "p2", 5, reply_to=parent_id))
    coding = _ipc_coding_from_turns(turns)
    raw = _person_raw(coding)
    assert raw["p7"]["ignores_direct_address"] is None
    assert raw["p0"]["ignores_direct_address"] == 1.0
    p0_days = sorted({turn.day for turn in coding.by_person["p0"]})
    omitted_parent = _assert_draw_raw_close(coding, "p0", [day for day in p0_days if day != 5])
    kept = _assert_draw_raw_close(coding, "p0", p0_days)
    assert omitted_parent["p0"]["ignores_direct_address"] is None
    assert kept["p0"]["ignores_direct_address"] == 1.0
    assert kept["p7"]["ignores_direct_address"] is None
    _assert_fixture_bootstrap_parity(coding, "p0")
    _assert_fixture_bootstrap_parity(coding, "p7")


def test_ipc_bootstrap_ignore_uses_presence_for_pstar_and_multiplicity_for_others() -> None:
    turns, index = _ipc_background_turns()
    p1_d7 = str(index)
    turns.append(_ipc_fixture_turn(index, "p1", 7))
    index += 1
    turns.append(_ipc_fixture_turn(index, "p0", 7, reply_to=p1_d7))
    index += 1
    p1_d8 = str(index)
    turns.append(_ipc_fixture_turn(index, "p1", 8))
    index += 1
    p0_ask = str(index)
    turns.append(_ipc_fixture_turn(index, "p0", 8, reply_to=p1_d8))
    index += 1
    turns.append(_ipc_fixture_turn(index, "p1", 8, reply_to=p0_ask))
    coding = _ipc_coding_from_turns(turns)
    p0_days = sorted({turn.day for turn in coding.by_person["p0"]})
    mixed = ([7, 7, 8] + [day for day in p0_days if day not in {7, 8}])[: len(p0_days)]
    drawn = _assert_draw_raw_close(coding, "p0", mixed)
    assert drawn["p1"]["ignores_direct_address"] == 2.0 / 3.0
    duplicated = _assert_draw_raw_close(
        coding,
        "p0",
        ([7, 7] + [day for day in p0_days if day not in {7, 8}])[: len(p0_days)],
    )
    assert duplicated["p1"]["ignores_direct_address"] == 1.0
    _assert_fixture_bootstrap_parity(coding, "p0")


def test_ipc_bootstrap_rng_stream_matches_reference_day_draws() -> None:
    turns, _index = _ipc_background_turns()
    coding = _ipc_coding_from_turns(turns)
    person_id = "p0"
    days = sorted({turn.day for turn in coding.by_person[person_id]})
    rng = np.random.Generator(
        np.random.PCG64(int.from_bytes(seed_bytes("ipc-eq", person_id, "ipc")[:8], "big"))
    )
    reference = [
        [days[int(i)] for i in rng.integers(0, len(days), size=len(days))]
        for _ in range(BOOTSTRAP_90)
    ]
    replay = np.random.Generator(
        np.random.PCG64(int.from_bytes(seed_bytes("ipc-eq", person_id, "ipc")[:8], "big"))
    )
    replayed = [
        [days[int(i)] for i in replay.integers(0, len(days), size=len(days))]
        for _ in range(BOOTSTRAP_90)
    ]
    assert replayed == reference
    _assert_fixture_bootstrap_parity(coding, person_id)


def test_ipc_day_bootstrap_p10_n2000_under_two_seconds() -> None:
    people = tuple(f"p{i}" for i in range(10))
    turns: list[CodedTurn] = []
    by_person: dict[str, list[CodedTurn]] = {pid: [] for pid in people}
    for index in range(2000):
        pid = people[index % 10]
        day = (index // 10) % 40
        reply_to = str(index - 10) if index >= 10 else None
        acts = ("help_question",) if index % 17 == 0 else ()
        turn = _ipc_fixture_turn(index, pid, day, reply_to=reply_to, acts=acts)
        turns.append(turn)
        by_person[pid].append(turn)
    coding = SnapshotCoding(
        corpus_id="corp",
        snapshot_id="snap",
        h0=0,
        turns=tuple(turns),
        unresolved=(),
        by_person=by_person,
        first_day={pid: 0 for pid in people},
    )
    raw = _person_raw(coding)
    population = ipc_population(raw)
    started = time.perf_counter()
    _bootstrap_axes(coding, "p0", population, "run-bench")
    elapsed = time.perf_counter() - started
    assert elapsed < 2.0, f"IPC day-bootstrap took {elapsed:.3f}s"
    rows = compute_ipc_person_rows(coding, run_id="run-bench")
    assert len(rows) == 10


def test_ipc_turn_octant_agency_maps_to_pa() -> None:
    payload = complementarity_matrix(
        [
            {
                "agency": 1.0,
                "communion": 0.0,
                "next_agency": 1.0,
                "next_communion": 0.0,
            }
        ]
    )
    assert payload["matrix"]["PA"]["PA"] == 1
    assert payload["matrix"]["DE"]["DE"] == 0
    assert octant_of(0.0) == "PA"


def test_excluded_participant_cannot_score_questionnaire(tmp_path: Path) -> None:
    session = _session()
    corpus, _snapshot_id = _ready(session, tmp_path, days=3)
    person = session.execute(
        select(Participant).where(Participant.corpus_id == corpus.id)
    ).scalars().first()
    assert person is not None
    identity = session.execute(
        select(ParticipantIdentity).where(
            ParticipantIdentity.corpus_id == corpus.id,
            ParticipantIdentity.participant_id == person.id,
        )
    ).scalars().first()
    assert identity is not None
    consent = grant_consent(session, corpus.id, person.id)
    session.add(ExcludedPerson(external_id=identity.external_id, checked_corpus_ids=[]))
    session.commit()
    try:
        score_questionnaire(
            session, corpus.id, person.id, consent["id"], "ipip50_ru", [3] * 50
        )
        raise AssertionError("excluded participants must not be scored")
    except ConsentError as exc:
        assert str(exc) == "participant_excluded"


def test_excluded_psych_profile_and_hidden_partners(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path, days=4)
    run_psych_profile(session, corpus.id, snapshot_id)
    session.commit()
    people = list(
        session.execute(
            select(Participant)
            .where(Participant.corpus_id == corpus.id)
            .order_by(Participant.display_name.asc())
        ).scalars()
    )
    person = _readable(session, corpus.id, snapshot_id)
    partner = next(item for item in people if item.id != person.id)
    identity = session.execute(
        select(ParticipantIdentity).where(
            ParticipantIdentity.corpus_id == corpus.id,
            ParticipantIdentity.participant_id == partner.id,
        )
    ).scalars().first()
    assert identity is not None
    session.add(ExcludedPerson(external_id=identity.external_id, checked_corpus_ids=[]))
    session.commit()
    hidden_partner = get_psych_profile(session, corpus.id, snapshot_id, person.id)
    assert all(row["partner_id"] != partner.id for row in hidden_partner["pairs"])
    assert all(row["partner_id"] != partner.id for row in hidden_partner["ipc_pairs"])
    person_identity = session.execute(
        select(ParticipantIdentity).where(
            ParticipantIdentity.corpus_id == corpus.id,
            ParticipantIdentity.participant_id == person.id,
        )
    ).scalars().first()
    assert person_identity is not None
    session.add(
        ExcludedPerson(external_id=person_identity.external_id, checked_corpus_ids=[])
    )
    session.commit()
    blocked = get_psych_profile(session, corpus.id, snapshot_id, person.id)
    assert blocked["reason"] == "excluded"
    assert blocked["pairs"] == []
    assert blocked["density"] == []


def test_sender_rewrite_invalidates_psych_run_cache(tmp_path: Path) -> None:
    session = _session()
    corpus, snapshot_id = _ready(session, tmp_path, days=4)
    first = run_psych_profile(session, corpus.id, snapshot_id)
    session.commit()
    again = run_psych_profile(session, corpus.id, snapshot_id)
    assert again["id"] == first["id"]
    anna = session.execute(
        select(Participant).where(
            Participant.corpus_id == corpus.id, Participant.display_name == "Анна"
        )
    ).scalar_one()
    identity = session.execute(
        select(ParticipantIdentity).where(
            ParticipantIdentity.corpus_id == corpus.id,
            ParticipantIdentity.participant_id == anna.id,
        )
    ).scalars().first()
    assert identity is not None
    session.add(ExcludedPerson(external_id=identity.external_id, checked_corpus_ids=[]))
    session.commit()
    rebuilt = run_psych_profile(session, corpus.id, snapshot_id)
    session.commit()
    assert rebuilt["id"] != first["id"]
    assert rebuilt["config_hash"] != first["config_hash"]
