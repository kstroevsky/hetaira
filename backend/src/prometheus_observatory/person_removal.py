"""Take a person's traces out of every archive that still holds them."""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Collection
from typing import Any

from sqlalchemy import JSON, delete, or_, select, union
from sqlalchemy.orm import Session

from .database import Base
from .models import (
    ChatDictionaryEntry,
    ClaimChallengePacket,
    ClaimChallengeReview,
    CorpusReadEpoch,
    CorpusSnapshot,
    CulturePhraseLineage,
    IdentityMergeCandidate,
    LabArchetypeWeight,
    LabBtScore,
    LabClinicalWindow,
    LabCognitiveIndicator,
    LabCsdWindow,
    LabRankEstimate,
    LabSensitivityRow,
    Message,
    MultiplexPairEdge,
    MultiplexRoleSignature,
    Participant,
    ParticipantIdentity,
    PersonConsent,
    PersonCorrection,
    PersonFinding,
    PersonMeasure,
    PersonProfileSettings,
    PortraitTrial,
    ProfileAliasBinding,
    ProfileAliasDiscovery,
    ProfileAliasPosterior,
    ProfileCommunityAttribute,
    ProfileDisambiguationQueue,
    ProfileFactReconciliationLink,
    ProfileFactReview,
    ProfileMentionResolution,
    ProfileNilCluster,
    ProfilePeerFactClaim,
    ProfileSelfFactClaim,
    PsychCapsSignature,
    PsychCopeAct,
    PsychDayObservable,
    PsychDensityParam,
    PsychDiscourseCount,
    PsychDiscourseHit,
    PsychFrameAct,
    PsychIdioDayState,
    PsychIdioEdge,
    PsychIdioLoop,
    PsychIpcPair,
    PsychIpcPerson,
    PsychIpcTurn,
    PsychJohariCell,
    PsychLlmActCode,
    PsychLoreTag,
    PsychNarrativeEpisode,
    PsychPairMeasure,
    PsychQuestionnaire,
    PsychTier2Lens,
    ReactionGlossEntry,
    SnapshotMessageReactor,
    SnapshotReadCache,
    TraitResult,
)

# Message-level census and source/identity rows stay after purge_person.
_JSON_SCRUB_SKIP_TABLES = frozenset(
    {
        "person_message_facts",
        "snapshot_tone_facts",
        "snapshot_sign_uses",
        "lab_message_facts",
        "snapshot_voice_facts",
        "snapshot_irony_pairs",
        "snapshot_frame_facts",
        "snapshot_reply_opportunities",
        "snapshot_talk_shapes",
        "snapshot_lemma_shift",
        "snapshot_reaction_cascades",
        "snapshot_reaction_events",
        "snapshot_message_facts",
        "participants",
        "participant_identities",
        "messages",
        "conversations",
        "message_revisions",
        "snapshot_message_revisions",
        "snapshot_message_observations",
    }
)


def _participant_ids(session: Session, external_ids: Collection[str]) -> list[str]:
    ids = sorted(external_ids)
    if not ids:
        return []
    return list(
        session.scalars(
            select(ParticipantIdentity.participant_id)
            .where(ParticipantIdentity.external_id.in_(ids))
            .distinct()
            .order_by(ParticipantIdentity.participant_id)
        )
    )


def _delete_where(session: Session, model: type, *clauses: object) -> None:
    session.execute(delete(model).where(*clauses).execution_options(synchronize_session=False))


def _decode_json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            return value
        if isinstance(decoded, (dict, list)):
            return decoded
    return value


_STRUCTURAL_JSON_KEYS = frozenset(
    {
        "state",
        "status",
        "kind",
        "act",
        "flag",
        "reason",
        "level",
        "type",
        "domain",
        "direction",
        "unit",
        "code",
        "mode",
        "scope",
        "label_key",
        "sign_key",
        "cue",
        "instrument",
        "role",
        "relation_kind",
        "metric",
        "measure",
        "verdict",
        "protocol",
        "version",
    }
)


def _scrub_person_ids(
    value: Any,
    banned: set[str],
    names_cf: set[str] | None = None,
    parent_key: str | None = None,
) -> Any:
    names = names_cf or set()
    if isinstance(value, dict):
        cleaned: dict[Any, Any] = {}
        for key, item in value.items():
            if isinstance(key, str) and key in banned:
                continue
            child_key = key if isinstance(key, str) else None
            cleaned[key] = _scrub_person_ids(item, banned, names, child_key)
        return cleaned
    if isinstance(value, list):
        cleaned_list: list[Any] = []
        for item in value:
            if isinstance(item, str) and item in banned:
                continue
            cleaned_list.append(_scrub_person_ids(item, banned, names, parent_key))
        return cleaned_list
    if isinstance(value, str) and value in banned:
        return None
    if (
        isinstance(value, str)
        and names
        and parent_key not in _STRUCTURAL_JSON_KEYS
        and _nfc_fold(value) in names
    ):
        return None
    return value


def _refresh_adopter_counts(evidence: dict[str, Any]) -> None:
    adopters = evidence.get("adopters")
    if isinstance(adopters, list):
        evidence["adopter_count"] = len(adopters)
        if "n_adopters" in evidence:
            evidence["n_adopters"] = len(adopters)
    for key in ("first_adopters", "adopter_ids"):
        values = evidence.get(key)
        if isinstance(values, list) and f"{key}_count" in evidence:
            evidence[f"{key}_count"] = len(values)


def _nfc_fold(text: str) -> str:
    return unicodedata.normalize("NFC", text or "").casefold()


def _purged_labels_by_corpus(
    session: Session, participant_ids: list[str]
) -> dict[str, set[str]]:
    labels: dict[str, set[str]] = {}
    if not participant_ids:
        return labels
    people = session.execute(
        select(
            Participant.id,
            Participant.corpus_id,
            Participant.display_name,
            Participant.pseudonym,
        ).where(Participant.id.in_(participant_ids))
    )
    for _pid, corpus_id, display_name, pseudonym in people:
        bucket = labels.setdefault(corpus_id, set())
        if display_name:
            bucket.add(_nfc_fold(display_name))
        if pseudonym:
            bucket.add(_nfc_fold(pseudonym))
    identities = session.execute(
        select(
            ParticipantIdentity.corpus_id,
            ParticipantIdentity.display_name,
        ).where(ParticipantIdentity.participant_id.in_(participant_ids))
    )
    for corpus_id, display_name in identities:
        if display_name:
            labels.setdefault(corpus_id, set()).add(_nfc_fold(display_name))
    return labels


def _corpus_ids_for_participants(session: Session, participant_ids: list[str]) -> list[str]:
    if not participant_ids:
        return []
    return list(
        session.scalars(
            select(Participant.corpus_id)
            .where(Participant.id.in_(participant_ids))
            .distinct()
            .order_by(Participant.corpus_id)
        )
    )


def _json_columns(table: Any) -> list[Any]:
    return [column for column in table.c if isinstance(column.type, JSON)]


def _strip_purged_json_refs(session: Session, participant_ids: list[str]) -> None:
    banned = set(participant_ids)
    if not banned:
        return
    corpus_ids = _corpus_ids_for_participants(session, participant_ids)
    if not corpus_ids:
        return
    session.flush()
    names_by_corpus = {
        corpus_id: {label for label in labels if len(label) >= 2}
        for corpus_id, labels in _purged_labels_by_corpus(session, participant_ids).items()
    }
    for table in Base.metadata.sorted_tables:
        if table.name in _JSON_SCRUB_SKIP_TABLES or "corpus_id" not in table.c:
            continue
        json_columns = _json_columns(table)
        pk_columns = list(table.primary_key.columns)
        if not json_columns or not pk_columns:
            continue
        rows = session.execute(select(table).where(table.c.corpus_id.in_(corpus_ids))).mappings()
        for row in rows:
            updates: dict[str, Any] = {}
            drop_row = False
            names_cf = names_by_corpus.get(str(row["corpus_id"]), set())
            for column in json_columns:
                original = row[column.name]
                if original is None:
                    continue
                decoded = _decode_json(original)
                scrubbed = _scrub_person_ids(decoded, banned, names_cf)
                if (
                    table.name == "culture_phrase_lineages"
                    and column.name == "evidence"
                    and isinstance(scrubbed, dict)
                ):
                    scrubbed = dict(scrubbed)
                    _refresh_adopter_counts(scrubbed)
                if table.name == "profile_alias_discoveries" and column.name == "speaker_ids":
                    speakers = list(scrubbed) if isinstance(scrubbed, list) else []
                    if not speakers:
                        drop_row = True
                        break
                    scrubbed = speakers
                if scrubbed != decoded:
                    updates[column.name] = scrubbed
            pk_filter = [table.c[column.name] == row[column.name] for column in pk_columns]
            if drop_row:
                session.execute(
                    delete(table).where(*pk_filter).execution_options(synchronize_session=False)
                )
                continue
            if updates:
                session.execute(
                    table.update()
                    .where(*pk_filter)
                    .values(**updates)
                    .execution_options(synchronize_session=False)
                )
    session.flush()


def _purge_person_scoped_rows(session: Session, participant_ids: list[str]) -> None:
    """Drop derived person rows. Message-level census facts stay in place."""
    if not participant_ids:
        return
    person = participant_ids
    _delete_where(session, PersonMeasure, PersonMeasure.participant_id.in_(person))
    _delete_where(
        session,
        PersonFinding,
        or_(
            PersonFinding.participant_id.in_(person),
            PersonFinding.about_participant_id.in_(person),
        ),
    )
    _delete_where(session, PersonProfileSettings, PersonProfileSettings.participant_id.in_(person))
    _delete_where(session, PersonCorrection, PersonCorrection.participant_id.in_(person))
    _delete_where(session, PortraitTrial, PortraitTrial.participant_id.in_(person))
    self_ids = list(
        session.scalars(
            select(ProfileSelfFactClaim.id).where(
                or_(
                    ProfileSelfFactClaim.speaker_id.in_(person),
                    ProfileSelfFactClaim.target_id.in_(person),
                )
            )
        )
    )
    peer_ids = list(
        session.scalars(
            select(ProfilePeerFactClaim.id).where(
                or_(
                    ProfilePeerFactClaim.speaker_id.in_(person),
                    ProfilePeerFactClaim.target_id.in_(person),
                )
            )
        )
    )
    claim_ids = self_ids + peer_ids
    if claim_ids:
        _delete_where(session, ProfileFactReview, ProfileFactReview.claim_id.in_(claim_ids))
    _delete_where(
        session,
        ProfileSelfFactClaim,
        or_(
            ProfileSelfFactClaim.speaker_id.in_(person),
            ProfileSelfFactClaim.target_id.in_(person),
        ),
    )
    _delete_where(
        session,
        ProfilePeerFactClaim,
        or_(
            ProfilePeerFactClaim.speaker_id.in_(person),
            ProfilePeerFactClaim.target_id.in_(person),
        ),
    )
    _delete_where(
        session,
        ProfileFactReconciliationLink,
        ProfileFactReconciliationLink.target_id.in_(person),
    )
    _delete_where(session, ProfileAliasBinding, ProfileAliasBinding.participant_id.in_(person))
    _delete_where(
        session,
        ProfileCommunityAttribute,
        or_(
            ProfileCommunityAttribute.participant_id.in_(person),
            ProfileCommunityAttribute.about_participant_id.in_(person),
        ),
    )
    consent_ids = list(
        session.scalars(select(PersonConsent.id).where(PersonConsent.participant_id.in_(person)))
    )
    if consent_ids:
        _delete_where(session, TraitResult, TraitResult.consent_id.in_(consent_ids))
        _delete_where(session, PsychQuestionnaire, PsychQuestionnaire.consent_id.in_(consent_ids))
    _delete_where(session, TraitResult, TraitResult.participant_id.in_(person))
    _delete_where(session, PersonConsent, PersonConsent.participant_id.in_(person))
    _delete_where(session, PsychDayObservable, PsychDayObservable.participant_id.in_(person))
    _delete_where(session, PsychDensityParam, PsychDensityParam.participant_id.in_(person))
    _delete_where(session, PsychCapsSignature, PsychCapsSignature.participant_id.in_(person))
    _delete_where(
        session,
        PsychCapsSignature,
        PsychCapsSignature.situation_kind == "partner",
        PsychCapsSignature.situation_key.in_(person),
    )
    _delete_where(session, PsychIpcPerson, PsychIpcPerson.participant_id.in_(person))
    _delete_where(
        session,
        PsychIpcPair,
        or_(PsychIpcPair.participant_id.in_(person), PsychIpcPair.partner_id.in_(person)),
    )
    _delete_where(session, PsychDiscourseHit, PsychDiscourseHit.participant_id.in_(person))
    _delete_where(session, PsychDiscourseCount, PsychDiscourseCount.participant_id.in_(person))
    _delete_where(
        session,
        PsychPairMeasure,
        or_(
            PsychPairMeasure.participant_id.in_(person),
            PsychPairMeasure.partner_id.in_(person),
        ),
    )
    _delete_where(session, PsychLlmActCode, PsychLlmActCode.participant_id.in_(person))
    _delete_where(session, PsychTier2Lens, PsychTier2Lens.participant_id.in_(person))
    _delete_where(session, PsychLoreTag, PsychLoreTag.participant_id.in_(person))
    _delete_where(session, PsychQuestionnaire, PsychQuestionnaire.participant_id.in_(person))
    _delete_where(session, LabClinicalWindow, LabClinicalWindow.participant_id.in_(person))
    _delete_where(session, LabCognitiveIndicator, LabCognitiveIndicator.participant_id.in_(person))
    _delete_where(session, LabSensitivityRow, LabSensitivityRow.participant_id.in_(person))
    corpus_ids = _corpus_ids_for_participants(session, person)
    if corpus_ids:
        _delete_where(
            session,
            LabSensitivityRow,
            LabSensitivityRow.corpus_id.in_(corpus_ids),
            LabSensitivityRow.condition_kind == "interlocutor",
            LabSensitivityRow.condition_key.in_(person),
        )
    _delete_where(session, LabRankEstimate, LabRankEstimate.participant_id.in_(person))
    _delete_where(session, LabCsdWindow, LabCsdWindow.participant_id.in_(person))
    _delete_where(session, LabBtScore, LabBtScore.participant_id.in_(person))
    _delete_where(session, LabArchetypeWeight, LabArchetypeWeight.participant_id.in_(person))
    _delete_where(
        session,
        ProfileMentionResolution,
        or_(
            ProfileMentionResolution.speaker_id.in_(person),
            ProfileMentionResolution.target_participant_id.in_(person),
        ),
    )
    _delete_where(
        session,
        ProfileAliasPosterior,
        or_(
            ProfileAliasPosterior.speaker_id.in_(person),
            ProfileAliasPosterior.candidate_id.in_(person),
        ),
    )
    _delete_where(
        session,
        ProfileAliasDiscovery,
        ProfileAliasDiscovery.proposed_participant_id.in_(person),
    )
    _delete_where(session, ProfileNilCluster, ProfileNilCluster.speaker_id.in_(person))
    labels_by_corpus = _purged_labels_by_corpus(session, person)
    for corpus_id, labels in labels_by_corpus.items():
        if not labels:
            continue
        nil_rows = list(
            session.scalars(
                select(ProfileNilCluster).where(
                    ProfileNilCluster.corpus_id == corpus_id,
                    ProfileNilCluster.speaker_id.is_(None),
                )
            )
        )
        drop_ids = [
            row.id for row in nil_rows if _nfc_fold(row.label_nfc) in labels
        ]
        if drop_ids:
            _delete_where(session, ProfileNilCluster, ProfileNilCluster.id.in_(drop_ids))
    _delete_where(
        session,
        IdentityMergeCandidate,
        or_(
            IdentityMergeCandidate.participant_a_id.in_(person),
            IdentityMergeCandidate.participant_b_id.in_(person),
        ),
    )
    _delete_where(
        session,
        ProfileDisambiguationQueue,
        or_(
            ProfileDisambiguationQueue.speaker_id.in_(person),
            ProfileDisambiguationQueue.decided_target_id.in_(person),
        ),
    )
    _delete_where(session, PsychIdioDayState, PsychIdioDayState.participant_id.in_(person))
    _delete_where(session, PsychIdioEdge, PsychIdioEdge.participant_id.in_(person))
    _delete_where(session, PsychIdioLoop, PsychIdioLoop.participant_id.in_(person))
    _delete_where(session, PsychNarrativeEpisode, PsychNarrativeEpisode.participant_id.in_(person))
    _delete_where(session, PsychCopeAct, PsychCopeAct.participant_id.in_(person))
    _delete_where(session, PsychFrameAct, PsychFrameAct.participant_id.in_(person))
    _delete_where(session, PsychJohariCell, PsychJohariCell.participant_id.in_(person))
    _delete_where(
        session,
        PsychIpcTurn,
        or_(PsychIpcTurn.participant_id.in_(person), PsychIpcTurn.partner_id.in_(person)),
    )
    _delete_where(
        session,
        MultiplexPairEdge,
        or_(MultiplexPairEdge.src_id.in_(person), MultiplexPairEdge.dst_id.in_(person)),
    )
    _delete_where(
        session, MultiplexRoleSignature, MultiplexRoleSignature.participant_id.in_(person)
    )
    _delete_where(
        session,
        CulturePhraseLineage,
        CulturePhraseLineage.origin_participant_id.in_(person),
    )
    _strip_purged_json_refs(session, person)
    packet_ids = list(
        session.scalars(
            select(ClaimChallengePacket.id).where(ClaimChallengePacket.participant_id.in_(person))
        )
    )
    if packet_ids:
        _delete_where(session, ClaimChallengeReview, ClaimChallengeReview.packet_id.in_(packet_ids))
        _delete_where(session, ClaimChallengePacket, ClaimChallengePacket.id.in_(packet_ids))
    _delete_where(session, ChatDictionaryEntry, ChatDictionaryEntry.participant_id.in_(person))
    _delete_where(session, ReactionGlossEntry, ReactionGlossEntry.participant_id.in_(person))


def purge_person(session: Session, external_ids: Collection[str]) -> None:
    """Delete what is derived and names these people. The caller commits."""
    # The commit changes these counters, for all archives in this order. Holding them from now on
    # stops a background write of an answer that was computed earlier (`_l2_insert`).
    session.execute(
        select(CorpusReadEpoch.corpus_id).order_by(CorpusReadEpoch.corpus_id).with_for_update()
    ).all()
    ids = sorted(external_ids)
    reacted = SnapshotMessageReactor.reactor_external_id.in_(ids)
    # Somebody can stand in an archive only through reactions, without a message of their own.
    archives = union(
        select(ParticipantIdentity.corpus_id).where(ParticipantIdentity.external_id.in_(ids)),
        select(CorpusSnapshot.corpus_id)
        .join(SnapshotMessageReactor, SnapshotMessageReactor.snapshot_id == CorpusSnapshot.id)
        .where(reacted),
    )
    session.execute(
        delete(SnapshotReadCache)
        .where(SnapshotReadCache.corpus_id.in_(archives))
        .execution_options(synchronize_session=False)
    )
    own_messages = (
        select(Message.id)
        .join(ParticipantIdentity, ParticipantIdentity.participant_id == Message.sender_id)
        .where(ParticipantIdentity.external_id.in_(ids))
    )
    affected_snapshots = list(
        session.scalars(
            select(SnapshotMessageReactor.snapshot_id)
            .where(or_(reacted, SnapshotMessageReactor.message_id.in_(own_messages)))
            .distinct()
            .order_by(SnapshotMessageReactor.snapshot_id)
        )
    )
    session.execute(
        delete(SnapshotMessageReactor)
        .where(or_(reacted, SnapshotMessageReactor.message_id.in_(own_messages)))
        .execution_options(synchronize_session=False)
    )
    _purge_person_scoped_rows(session, _participant_ids(session, ids))
    from .snapshot_reactors import refresh_reactor_counts

    for snapshot_id in affected_snapshots:
        refresh_reactor_counts(session, snapshot_id)
