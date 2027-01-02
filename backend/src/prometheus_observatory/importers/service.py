from __future__ import annotations

import hashlib
import json
import shutil
import statistics
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, BinaryIO

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..excluded_people import excluded_after, list_excluded_ids
from ..export_filter import (
    HTML_OR_WHATSAPP,
    ExportFilterError,
    write_without_people,
)
from ..models import (
    AttachmentRef,
    Conversation,
    ConversationSession,
    Corpus,
    CorpusSnapshot,
    Episode,
    EpisodeMessage,
    ImportRun,
    InteractionEvent,
    Message,
    MessageRevision,
    Participant,
    ParticipantIdentity,
    ResponseRelation,
    SnapshotMessageObservation,
    SnapshotMessageReactor,
    SnapshotMessageRevision,
    SourceArtifact,
    new_id,
)
from ..object_store import ContentAddressedStore, StoredObject
from ..reactions import Reactor, message_reactors
from ..schemas import ImportResult, MergeImportResult, ReactionNamesRead
from ..segmentation import SnapshotSegmentationService
from ..snapshot_facts import populate_snapshot_facts_in_session
from ..snapshot_reactors import copy_reactors, reaction_names, write_reactors
from ..text import text_hash
from .base import ConversationParser, NormalizedMessage
from .merger import (
    GENERIC_EXPORT_TITLES_CF,
    ExportInput,
    ExportMergeService,
    MergedMessageRecord,
    MergeResult,
    _parse_iso,
    detect_export_platform,
    load_merged_telegram_json,
    normalize_reactions,
    reactions_hash,
    write_merged_telegram_json,
)
from .telegram import UNIX_UTC, TelegramParser, TimeBasis, telegram_time_basis
from .telegram_html import TelegramHTMLParser
from .whatsapp import WhatsAppParser

PARSERS: dict[str, ConversationParser] = {
    "telegram": TelegramParser(),
    "telegram_html": TelegramHTMLParser(),
    "whatsapp": WhatsAppParser(),
}


def _norm_dt(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _rev_sig(
    text_h: str, kind: str, edited: datetime | None
) -> tuple[str, bool, datetime | None]:
    return (text_h, kind == "deleted", _norm_dt(edited))


def _exact_rev_sig_match(
    stored_s: tuple[str, bool, datetime | None],
    rec_s: tuple[str, bool, datetime | None],
) -> bool:
    return stored_s[0] == rec_s[0] and stored_s[1] == rec_s[1] and stored_s[2] == rec_s[2]


def _logical_revision_order(revs: list[MessageRevision]) -> list[MessageRevision]:
    """Reconstruct chronological revision order respecting `recovered_before:<rev_num>` anchors."""
    ordered: list[MessageRevision] = []
    for rev in sorted(revs, key=lambda r: r.revision_number):
        if rev.revision_kind.startswith("recovered_before:"):
            raw_anchor = rev.revision_kind.split(":", 1)[1]
            if raw_anchor.isascii() and raw_anchor.isdigit():
                anchor_num = int(raw_anchor)
                pos = next(
                    (i for i, item in enumerate(ordered) if item.revision_number == anchor_num),
                    len(ordered),
                )
                ordered.insert(pos, rev)
                continue
        ordered.append(rev)
    return ordered


def _align_incoming_revisions(
    stored_sigs: list[tuple[str, bool, datetime | None]],
    rec_sigs: list[tuple[str, bool, datetime | None]],
) -> tuple[dict[int, int], list[int]]:
    """Align incoming revisions to logical stored history.

    Precedence:
    1. Ordered subsequence: incoming revisions already exist in order -> append nothing.
    2. Longest suffix-to-prefix continuation: incoming starts at the tail of logical stored
       history (e.g. `[C, A, B]` continuing `[A, B, C]`) -> append strictly the new tail.
    3. Exact-timestamp LCS fallback: recover missing middle edits (`[A, C]` -> `[A, B, C]`)
       or noncontiguous supersets (`[A, B, C, D]` -> `[A, C, E]`).
    """
    m, n = len(stored_sigs), len(rec_sigs)

    # 1. Ordered subsequence check.
    sub_matched: dict[int, int] = {}
    pos = 0
    for i, st_sig in enumerate(stored_sigs):
        if pos < n and _exact_rev_sig_match(st_sig, rec_sigs[pos]):
            sub_matched[pos] = i
            pos += 1
    if pos == n:
        return sub_matched, []

    # 2. Longest suffix-to-prefix chronological continuation check.
    for k in range(min(m, n), 0, -1):
        if all(
            _exact_rev_sig_match(stored_sigs[m - k + offset], rec_sigs[offset])
            for offset in range(k)
        ):
            cont_matched = {offset: m - k + offset for offset in range(k)}
            return cont_matched, list(range(k, n))

    # 3. General LCS fallback for middle recovery and noncontiguous supersets.
    dp = [[0] * (n + 1) for _ in range(m + 1)]
    for i in range(m - 1, -1, -1):
        for j in range(n - 1, -1, -1):
            if _exact_rev_sig_match(stored_sigs[i], rec_sigs[j]):
                dp[i][j] = dp[i + 1][j + 1] + 1
            else:
                dp[i][j] = max(dp[i + 1][j], dp[i][j + 1])
    matched: dict[int, int] = {}
    i, j = 0, 0
    while i < m and j < n:
        if (
            _exact_rev_sig_match(stored_sigs[i], rec_sigs[j])
            and dp[i][j] == dp[i + 1][j + 1] + 1
            and dp[i + 1][j] < dp[i][j]
        ):
            matched[j] = i
            i += 1
            j += 1
        elif dp[i + 1][j] >= dp[i][j + 1]:
            i += 1
        else:
            j += 1
    unmatched = [idx for idx in range(n) if idx not in matched]
    return matched, unmatched


class ImportInterrupted(RuntimeError):
    def __init__(self, run_id: str) -> None:
        super().__init__(f"import interrupted after a durable checkpoint: {run_id}")
        self.run_id = run_id


class TimeBasisConflictError(ValueError):
    """Raised when a Telegram export uses another clock than the messages of its corpus."""

    def __init__(self) -> None:
        super().__init__(
            "В этом корпусе время сообщений записано по-другому. "
            "Импортируйте этот экспорт в новый корпус."
        )


_TELEGRAM_PLATFORMS = ("telegram", "telegram_html")


class ImportResumeConflict(RuntimeError):
    """A person was excluded after this import run began."""


class ImportExcludedPerson(RuntimeError):
    """An excluded id appeared while creating a participant or identity."""


RESUME_AFTER_EXCLUSION = "Начните импорт заново."
EXCLUDED_PERSON_IMPORT = "Этот участник исключён из последующих импортов."


def _upload_suffix(filename: str) -> str:
    lowered = filename.lower()
    for suffix in (".tar.gz", ".tar.bz2", ".tar.xz", ".tgz", ".tar", ".json", ".html", ".txt"):
        if lowered.endswith(suffix):
            return suffix
    return ""


class ImportService:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.settings = get_settings()

    def filter_export(
        self,
        source: Path | BinaryIO,
        platform: str | None,
        *,
        filename: str = "",
        work_dir: Path | None = None,
    ) -> Path:
        """Write the upload to a temporary file and filter it when people are excluded."""
        owns_dir = work_dir is None
        tmp_dir = Path(tempfile.mkdtemp(prefix="hetaira-filter-")) if owns_dir else work_dir
        assert tmp_dir is not None
        suffix = _upload_suffix(filename) or (
            source.suffix.lower() if isinstance(source, Path) else ""
        )
        incoming = tmp_dir / f"upload{suffix}"
        try:
            if isinstance(source, Path):
                if source.is_dir():
                    incoming = tmp_dir / "upload_dir"
                    shutil.copytree(source, incoming)
                else:
                    shutil.copyfile(source, incoming)
            else:
                with incoming.open("wb") as out_fh:
                    shutil.copyfileobj(source, out_fh)
            excluded = list_excluded_ids(self.session)
            if not excluded:
                return incoming
            detected = platform if platform not in {None, "", "auto"} else None
            if detected is None:
                detected = detect_export_platform(incoming)
            if detected in {"telegram_html", "whatsapp"}:
                raise ExportFilterError(HTML_OR_WHATSAPP)
            filtered = tmp_dir / f"filtered{suffix or '.json'}"
            write_without_people(incoming, filtered, excluded)
            incoming.unlink(missing_ok=True)
            return filtered
        except Exception:
            if owns_dir:
                shutil.rmtree(tmp_dir, ignore_errors=True)
            raise

    def store_export(
        self,
        source: Path | BinaryIO,
        platform: str | None,
        store: ContentAddressedStore,
        *,
        filename: str = "",
    ) -> StoredObject:
        """Filter the upload when needed and put only the stored file into the object store."""
        tmp_dir = Path(tempfile.mkdtemp(prefix="hetaira-store-"))
        try:
            filtered = self.filter_export(
                source, platform, filename=filename, work_dir=tmp_dir
            )
            if filtered.is_dir():
                return store.put_directory(filtered)
            with filtered.open("rb") as handle:
                return store.put_stream(handle)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def import_object(
        self,
        corpus: Corpus,
        stored: StoredObject,
        original_name: str,
        media_type: str,
        platform: str,
        *,
        interrupt_after: int | None = None,
    ) -> ImportResult:
        parser = PARSERS[platform]
        parsed_metadata = parser.metadata(stored.path)
        source_namespace = parsed_metadata.source_namespace
        parent = self._latest_snapshot(corpus.id)
        import_run = ImportRun(
            corpus_id=corpus.id,
            source_hash=stored.sha256,
            platform=platform,
            source_namespace=source_namespace,
            original_name=original_name,
            media_type=media_type,
            object_path=str(stored.path),
            size_bytes=stored.size_bytes,
            parent_snapshot_id=parent.id if parent else None,
            status="running",
            warnings=parsed_metadata.warnings,
            checkpoint={"processed_messages": 0},
        )
        self.session.add(import_run)
        self.session.commit()
        try:
            return self._execute(import_run, interrupt_after=interrupt_after)
        except TimeBasisConflictError:
            self._drop_refused_run(import_run.id, stored)
            raise

    def _check_time_basis(self, corpus_id: str, basis: TimeBasis) -> None:
        assumption = Message.source_timezone_assumption
        other_clock = (
            or_(assumption.is_(None), assumption != UNIX_UTC)
            if basis == "exact"
            else assumption == UNIX_UTC
        )
        conflict = self.session.scalar(
            select(Message.id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                Conversation.corpus_id == corpus_id,
                Conversation.platform.in_(_TELEGRAM_PLATFORMS),
                other_clock,
            )
            .limit(1)
        )
        if conflict is not None:
            raise TimeBasisConflictError

    def _drop_refused_run(self, run_id: str, stored: StoredObject) -> None:
        self.session.rollback()
        run = self.session.get(ImportRun, run_id)
        if run is not None and not run.processed_messages:
            self.session.delete(run)
            self.session.commit()
        self.discard_unused_object(stored)

    def discard_unused_object(self, stored: StoredObject) -> None:
        """Delete a stored export that no import run or source artifact refers to."""
        path = str(stored.path)
        used = self.session.scalar(
            select(ImportRun.id)
            .where(or_(ImportRun.source_hash == stored.sha256, ImportRun.object_path == path))
            .limit(1)
        ) or self.session.scalar(
            select(SourceArtifact.id)
            .where(
                or_(SourceArtifact.sha256 == stored.sha256, SourceArtifact.object_path == path)
            )
            .limit(1)
        )
        if used is None:
            stored.path.unlink(missing_ok=True)

    def resume_import(
        self, import_run_id: str, *, interrupt_after: int | None = None
    ) -> ImportResult:
        import_run = self.session.get(ImportRun, import_run_id)
        if import_run is None:
            raise LookupError("import run not found")
        if import_run.status == "completed":
            if not import_run.snapshot_id:
                raise RuntimeError("completed import is missing its snapshot")
            return self._result(import_run)
        if import_run.status not in {"running", "interrupted", "failed"}:
            raise ValueError(f"import run cannot resume from status {import_run.status}")
        if excluded_after(self.session, import_run.created_at):
            raise ImportResumeConflict(RESUME_AFTER_EXCLUSION)
        artifact_path = Path(import_run.object_path)
        if not artifact_path.is_file():
            raise FileNotFoundError("content-addressed source artifact is missing")
        import_run.status = "running"
        import_run.error = None
        import_run.completed_at = None
        self.session.commit()
        checkpoint = import_run.checkpoint or {}
        if checkpoint.get("import_mode") == "merged_export" or "merge_manifest" in checkpoint:
            merge_result = load_merged_telegram_json(artifact_path)
            return self._execute_merged(
                import_run, merge_result, interrupt_after=interrupt_after
            )
        return self._execute(import_run, interrupt_after=interrupt_after)

    def _execute(self, import_run: ImportRun, *, interrupt_after: int | None) -> ImportResult:
        corpus = self.session.get(Corpus, import_run.corpus_id)
        if corpus is None:
            raise LookupError("import corpus not found")
        parser = PARSERS[import_run.platform]
        stored_path = Path(import_run.object_path)
        parsed_metadata = parser.metadata(stored_path)
        external_conversation_id = parsed_metadata.external_id
        try:
            if import_run.platform in _TELEGRAM_PLATFORMS:
                basis: TimeBasis = (
                    parser.time_basis(stored_path)
                    if isinstance(parser, TelegramHTMLParser)
                    else telegram_time_basis(stored_path)
                )
                self._check_time_basis(corpus.id, basis)
            conversation = self._conversation(
                corpus,
                import_run.platform,
                import_run.source_namespace,
                external_conversation_id,
                parsed_metadata.title,
            )
            import_run.conversation_id = conversation.id
            self.session.commit()
            participant_cache: dict[str, Participant] = {}
            participant_sequence = [
                self.session.scalar(
                    select(func.count())
                    .select_from(Participant)
                    .where(Participant.corpus_id == corpus.id)
                )
                or 0
            ]
            processed = import_run.processed_messages
            batch: list[NormalizedMessage] = []
            last_ordinal = processed
            # Capture lightweight per-message observation metadata for ALL ordinals (resume-safe).
            observed_meta: dict[
                str, tuple[list[dict[str, Any]], str | None, str, dict[str, Any]]
            ] = {}
            observed_head_sigs: dict[str, tuple[str, bool, datetime | None]] = {}
            observed_reactors: dict[str, list[Reactor]] = {}
            obs_min_sent: datetime | None = None
            obs_max_sent: datetime | None = None
            for ordinal, item in enumerate(parser.iter_messages(stored_path), start=1):
                observed_meta[item.external_id] = (
                    normalize_reactions(item.metadata.get("reactions")),
                    item.metadata.get("source_sender_name") or item.sender_name,
                    "observed",
                    {},
                )
                if named := message_reactors(item):
                    observed_reactors[item.external_id] = named
                observed_head_sigs[item.external_id] = _rev_sig(
                    text_hash(item.text),
                    "deleted" if item.tombstone else "original",
                    item.edited_at,
                )
                sent_utc = _norm_dt(item.sent_at)
                if sent_utc is not None:
                    obs_min_sent = (
                        sent_utc if obs_min_sent is None else min(obs_min_sent, sent_utc)
                    )
                    obs_max_sent = (
                        sent_utc if obs_max_sent is None else max(obs_max_sent, sent_utc)
                    )
                if ordinal <= processed:
                    continue
                last_ordinal = ordinal
                batch.append(item)
                checkpoint_due = len(batch) >= self.settings.import_batch_size
                interrupt_due = interrupt_after is not None and ordinal >= interrupt_after
                if checkpoint_due or interrupt_due:
                    self._commit_batch(
                        import_run,
                        corpus,
                        conversation,
                        participant_cache,
                        participant_sequence,
                        batch,
                        ordinal,
                    )
                    batch = []
                    if interrupt_due:
                        import_run.status = "interrupted"
                        import_run.error = "test/user interruption after durable checkpoint"
                        self.session.commit()
                        raise ImportInterrupted(import_run.id)
            if batch:
                self._commit_batch(
                    import_run,
                    corpus,
                    conversation,
                    participant_cache,
                    participant_sequence,
                    batch,
                    last_ordinal,
                )
            self._backfill_missing_explicit_replies(conversation)
            legacy_extended = self._segment_streaming(conversation)
            obs_num_ids = [
                int(eid) for eid in observed_meta if eid and eid.isascii() and eid.isdigit()
            ]
            single_windows: list[tuple[int | None, int | None, datetime, datetime]] = []
            if obs_min_sent is not None and obs_max_sent is not None:
                single_windows.append(
                    (
                        min(obs_num_ids) if obs_num_ids else None,
                        max(obs_num_ids) if obs_num_ids else None,
                        obs_min_sent,
                        obs_max_sent,
                    )
                )
            snapshot = self._finalize_snapshot(
                import_run,
                corpus,
                conversation,
                observed_meta=observed_meta,
                observed_head_sigs=observed_head_sigs,
                observed_reactors=observed_reactors,
                incoming_coverage_windows=single_windows,
            )
            if not legacy_extended:
                import_run.warnings = [
                    *import_run.warnings,
                    "legacy_segmentation_not_extended_due_to_backfill",
                ]
            SnapshotSegmentationService(self.session).build(
                snapshot.id, gap_hours=self.settings.default_session_gap_hours
            )
            self.session.commit()
            self._refresh_postgres_planner_stats(import_run.processed_messages)
            return self._result(import_run)
        except ImportInterrupted:
            raise
        except Exception as error:
            self.session.rollback()
            persisted = self.session.get(ImportRun, import_run.id)
            if persisted is not None:
                persisted.status = "failed"
                persisted.error = str(error)
                persisted.completed_at = datetime.now(UTC)
                self.session.commit()
            raise

    def _commit_batch(
        self,
        import_run: ImportRun,
        corpus: Corpus,
        conversation: Conversation,
        participant_cache: dict[str, Participant],
        participant_sequence: list[int],
        items: list[NormalizedMessage],
        processed_ordinal: int,
    ) -> None:
        external_ids = [item.external_id for item in items]
        message_cache = {
            message.external_id: message
            for message in self.session.scalars(
                select(Message).where(
                    Message.conversation_id == conversation.id,
                    Message.external_id.in_(external_ids),
                )
            )
        }
        latest_revision: dict[str, MessageRevision] = {}
        if message_cache:
            revisions = self.session.scalars(
                select(MessageRevision)
                .where(
                    MessageRevision.message_id.in_(
                        [message.id for message in message_cache.values()]
                    )
                )
                .order_by(
                    MessageRevision.message_id,
                    MessageRevision.revision_number.desc(),
                )
            )
            for revision in revisions:
                latest_revision.setdefault(revision.message_id, revision)
        batch_messages: list[Message] = []
        resolved_participants: list[Participant | None] = []
        with self.session.no_autoflush:
            for item in items:
                participant, participant_created = self._participant(
                    corpus,
                    import_run.platform,
                    import_run.source_namespace,
                    item.sender_external_id,
                    item.sender_name,
                    participant_cache,
                    participant_sequence,
                )
                import_run.imported_participants += int(participant_created)
                resolved_participants.append(participant)
        self.session.flush()
        new_sources: list[tuple[Message, Participant | None, NormalizedMessage]] = []
        for item, participant in zip(items, resolved_participants, strict=True):
            message = message_cache.get(item.external_id)
            if message is None:
                message = self._new_message(conversation, participant, item)
                message_cache[item.external_id] = message
                self.session.add(message)
                new_sources.append((message, participant, item))
                import_run.imported_messages += 1
            else:
                import_run.reused_messages += 1
            revision, appended = self._revision(
                corpus, message, item, latest_revision.get(message.id)
            )
            latest_revision[message.id] = revision
            import_run.appended_revisions += int(appended)
            batch_messages.append(message)
        self.session.flush()
        for message, participant, item in new_sources:
            self._source_children(conversation, message, participant, item)
        self.session.flush()
        self._responses_batch(conversation, batch_messages)
        import_run.processed_messages = processed_ordinal
        import_run.checkpoint = {
            "processed_messages": processed_ordinal,
            "last_external_id": items[-1].external_id,
            "source_hash": import_run.source_hash,
        }
        self.session.commit()

    def _conversation(
        self,
        corpus: Corpus,
        platform: str,
        source_namespace: str,
        external_id: str,
        title: str,
    ) -> Conversation:
        conversation = self.session.scalar(
            select(Conversation).where(
                Conversation.corpus_id == corpus.id,
                Conversation.platform == platform,
                Conversation.source_namespace == source_namespace,
                Conversation.external_id == external_id,
            )
        )
        if conversation is not None:
            return conversation
        conversation = Conversation(
            id=new_id(),
            corpus_id=corpus.id,
            platform=platform,
            source_namespace=source_namespace,
            external_id=external_id,
            title=title,
        )
        self.session.add(conversation)
        self.session.flush()
        return conversation

    def _participant(
        self,
        corpus: Corpus,
        platform: str,
        source_namespace: str,
        external_id: str | None,
        display_name: str,
        cache: dict[str, Participant],
        participant_sequence: list[int],
    ) -> tuple[Participant | None, bool]:
        if external_id is None:
            return None, False
        if external_id in list_excluded_ids(self.session):
            raise ImportExcludedPerson(EXCLUDED_PERSON_IMPORT)
        identity_key = external_id or display_name
        placeholder_names_cf = {
            "deleted account",
            "удаленный аккаунт",
            "удалённый аккаунт",
            "системное сообщение",
            "неизвестный отправитель",
            "unknown sender",
            "",
        }
        cleaned_name = (display_name or "").strip()
        is_placeholder = cleaned_name.casefold() in placeholder_names_cf
        distinct_placeholder = (
            f"Удалённый аккаунт · {hashlib.sha256(identity_key.encode('utf-8')).hexdigest()[:4]}"
        )
        effective_display_name = distinct_placeholder if is_placeholder else cleaned_name

        if identity_key in cache:
            cached = cache[identity_key]
            if not is_placeholder and cached.display_name.startswith("Удалённый аккаунт · "):
                cached.display_name = effective_display_name
            return cached, False
        identity = self.session.scalar(
            select(ParticipantIdentity).where(
                ParticipantIdentity.corpus_id == corpus.id,
                ParticipantIdentity.platform == platform,
                ParticipantIdentity.source_namespace == source_namespace,
                ParticipantIdentity.external_id == identity_key,
            )
        )
        if identity is not None:
            participant = self.session.get(Participant, identity.participant_id)
            if participant is None:
                raise RuntimeError("participant identity points to a missing participant")
            if not is_placeholder and participant.display_name.startswith("Удалённый аккаунт · "):
                participant.display_name = effective_display_name
                identity.display_name = effective_display_name
            cache[identity_key] = participant
            return participant, False
        participant_sequence[0] += 1
        participant = Participant(
            id=new_id(),
            corpus_id=corpus.id,
            display_name=effective_display_name,
            pseudonym=f"Участник {participant_sequence[0]}",
        )
        self.session.add(participant)
        self.session.add(
            ParticipantIdentity(
                id=new_id(),
                participant_id=participant.id,
                corpus_id=corpus.id,
                platform=platform,
                source_namespace=source_namespace,
                external_id=identity_key,
                display_name=effective_display_name,
            )
        )
        cache[identity_key] = participant
        return participant, True

    def _new_message(
        self, conversation: Conversation, participant: Participant | None, item: NormalizedMessage
    ) -> Message:
        return Message(
            id=new_id(),
            conversation_id=conversation.id,
            external_id=item.external_id,
            sender_id=participant.id if participant else None,
            sent_at=item.sent_at,
            source_local_timestamp=item.source_local_timestamp,
            source_timezone_assumption=item.source_timezone_assumption,
            resolved_timestamp=item.sent_at,
            resolution_confidence=item.resolution_confidence,
            reply_to_external_id=item.reply_to_external_id,
            message_type=item.message_type,
            source_tombstone=item.tombstone,
            raw_metadata={
                **item.metadata,
                "source_sender_name": item.metadata.get("source_sender_name", item.sender_name),
                "sender_external_id": item.sender_external_id,
            },
        )

    def _revision(
        self,
        corpus: Corpus,
        message: Message,
        item: NormalizedMessage,
        latest: MessageRevision | None,
    ) -> tuple[MessageRevision, bool]:
        digest = text_hash(item.text)
        if latest is not None and latest.text_hash == digest:
            return latest, False
        revision = MessageRevision(
            id=new_id(),
            message_id=message.id,
            revision_number=(latest.revision_number + 1) if latest else 1,
            text=item.text,
            text_hash=digest,
            language=corpus.language,
            edited_at=item.edited_at,
            revision_kind="deleted" if item.tombstone else "edit" if latest else "original",
        )
        self.session.add(revision)
        return revision, True

    def _source_children(
        self,
        conversation: Conversation,
        message: Message,
        participant: Participant | None,
        item: NormalizedMessage,
    ) -> None:
        self.session.add(
            InteractionEvent(
                id=new_id(),
                conversation_id=conversation.id,
                message_id=message.id,
                actor_id=participant.id if participant else None,
                event_type="SEND",
                occurred_at=item.sent_at,
                payload={"external_id": item.external_id},
            )
        )
        self.session.add_all(
            AttachmentRef(
                id=new_id(),
                message_id=message.id,
                path=attachment.path,
                media_type=attachment.media_type,
                caption=attachment.caption,
                source_metadata=attachment.metadata,
            )
            for attachment in item.attachments
        )

    def _responses_batch(
        self,
        conversation: Conversation,
        batch_messages: list[Message],
        *,
        reply_overrides: dict[str, str] | None = None,
    ) -> None:
        overrides = reply_overrides or {}
        source_pairs = [
            (message, message.reply_to_external_id or overrides.get(message.id))
            for message in batch_messages
        ]
        sources = [(msg, target_ext) for msg, target_ext in source_pairs if target_ext]
        if not sources:
            return
        target_ids = {target_ext for _, target_ext in sources}
        targets = {
            message.external_id: message
            for message in self.session.scalars(
                select(Message).where(
                    Message.conversation_id == conversation.id,
                    Message.external_id.in_(target_ids),
                )
            )
        }
        existing_sources = set(
            self.session.scalars(
                select(ResponseRelation.source_message_id).where(
                    ResponseRelation.source_message_id.in_([msg.id for msg, _ in sources]),
                    ResponseRelation.explicit.is_(True),
                    ResponseRelation.relation_type == "REPLIES_TO",
                )
            )
        )
        self.session.add_all(
            ResponseRelation(
                id=new_id(),
                source_message_id=source.id,
                target_message_id=targets[target_ext].id,
                relation_type="REPLIES_TO",
                confidence=1.0,
                explicit=True,
            )
            for source, target_ext in sources
            if source.id not in existing_sources and target_ext in targets
        )

    def _segment_streaming(self, conversation: Conversation) -> bool:
        boundary = timedelta(hours=self.settings.default_session_gap_hours)
        current_session: ConversationSession | None = None
        current_episode: Episode | None = None
        previous_at: datetime | None = None
        ordinal = 0
        group_index = (
            self.session.scalar(
                select(func.count())
                .select_from(ConversationSession)
                .where(ConversationSession.conversation_id == conversation.id)
            )
            or 0
        )
        last_segmented = self.session.execute(
            select(Message, ConversationSession, Episode, EpisodeMessage.ordinal)
            .join(EpisodeMessage, EpisodeMessage.message_id == Message.id)
            .join(Episode, Episode.id == EpisodeMessage.episode_id)
            .join(ConversationSession, ConversationSession.id == Episode.session_id)
            .where(Message.conversation_id == conversation.id)
            .order_by(Message.sent_at.desc(), EpisodeMessage.ordinal.desc())
            .limit(1)
        ).one_or_none()
        if last_segmented:
            last_message, current_session, current_episode, last_ordinal = last_segmented
            previous_at = self._aware(last_message.sent_at)
            ordinal = last_ordinal + 1
        statement = (
            select(Message)
            .where(
                Message.conversation_id == conversation.id,
                Message.id.not_in(select(EpisodeMessage.message_id)),
            )
            .order_by(Message.sent_at, Message.id)
            .execution_options(yield_per=self.settings.import_batch_size)
        )
        for message in self.session.scalars(statement):
            sent_at = self._aware(message.sent_at)
            if previous_at is not None and sent_at < previous_at:
                return False
            if previous_at is None or sent_at - previous_at > boundary:
                group_index += 1
                ordinal = 0
                current_session = ConversationSession(
                    id=new_id(),
                    conversation_id=conversation.id,
                    segmentation_version=f"gap-{self.settings.default_session_gap_hours}h-v1",
                    start_at=message.sent_at,
                    end_at=message.sent_at,
                    gap_hours=self.settings.default_session_gap_hours,
                )
                current_episode = Episode(
                    id=new_id(),
                    session_id=current_session.id,
                    title=f"Эпизод {group_index}",
                    status="provisional",
                    confidence=1.0,
                )
                self.session.add_all([current_session, current_episode])
            if current_session is None or current_episode is None:
                raise RuntimeError("segmentation state was not initialized")
            current_session.end_at = message.sent_at
            self.session.add(
                EpisodeMessage(
                    id=new_id(),
                    episode_id=current_episode.id,
                    message_id=message.id,
                    ordinal=ordinal,
                )
            )
            ordinal += 1
            previous_at = sent_at
            if ordinal % self.settings.import_batch_size == 0:
                self.session.flush()
        return True

    def import_merged_exports(
        self,
        corpus: Corpus,
        exports: list[ExportInput],
        *,
        store: ContentAddressedStore,
        original_name: str = "merged_telegram_export.json",
        preserve_input_order: bool = False,
        allow_incompatible: bool = False,
        include_filesystem_paths: bool = True,
        interrupt_after: int | None = None,
    ) -> MergeImportResult:
        """Deterministically merge N exports and ingest full revision/deletion/reaction history."""
        merge_result = ExportMergeService().merge(
            exports,
            preserve_input_order=preserve_input_order,
            allow_incompatible=allow_incompatible,
            include_filesystem_paths=include_filesystem_paths,
        )
        manifest_dict = merge_result.manifest.to_dict()

        with tempfile.TemporaryDirectory() as tmp_dir:
            merged_json_path = Path(tmp_dir) / "merged.json"
            write_merged_telegram_json(merge_result, merged_json_path)
            with merged_json_path.open("rb") as fh:
                stored = store.put_stream(fh)

        parent = self._latest_snapshot(corpus.id)
        import_run = ImportRun(
            corpus_id=corpus.id,
            source_hash=stored.sha256,
            platform=merge_result.manifest.primary_platform,
            source_namespace=merge_result.manifest.source_namespace,
            original_name=original_name,
            media_type="application/json",
            object_path=str(stored.path),
            size_bytes=stored.size_bytes,
            parent_snapshot_id=parent.id if parent else None,
            status="running",
            warnings=list(merge_result.manifest.warnings),
            checkpoint={
                "processed_messages": 0,
                "import_mode": "merged_export",
                "merge_manifest": manifest_dict,
            },
        )
        self.session.add(import_run)
        self.session.commit()
        try:
            return self._execute_merged(
                import_run, merge_result, interrupt_after=interrupt_after
            )
        except TimeBasisConflictError:
            self._drop_refused_run(import_run.id, stored)
            raise

    def _conversation_matches_merge(
        self,
        existing: Conversation,
        incoming_by_ext: dict[str, MergedMessageRecord],
    ) -> bool:
        """Verify content compatibility before reusing a synthetic/default-title conversation."""
        sample_eids = list(incoming_by_ext.keys())[:250]
        if not sample_eids:
            return True
        existing_any = self.session.scalar(
            select(Message.id).where(Message.conversation_id == existing.id).limit(1)
        )
        if existing_any is None:
            return True

        latest_num = (
            select(
                MessageRevision.message_id.label("message_id"),
                func.max(MessageRevision.revision_number).label("revision_number"),
            )
            .group_by(MessageRevision.message_id)
            .subquery()
        )
        rows = list(
            self.session.execute(
                select(
                    Message.external_id,
                    Message.sent_at,
                    Message.raw_metadata,
                    MessageRevision.text,
                    MessageRevision.text_hash,
                )
                .join(latest_num, latest_num.c.message_id == Message.id)
                .join(
                    MessageRevision,
                    (MessageRevision.message_id == latest_num.c.message_id)
                    & (MessageRevision.revision_number == latest_num.c.revision_number),
                )
                .where(
                    Message.conversation_id == existing.id,
                    Message.external_id.in_(sample_eids),
                )
            )
        )
        generic_title = existing.title.strip().casefold() in GENERIC_EXPORT_TITLES_CF
        if not rows:
            return not generic_title

        # Require a single consistent timezone offset across overlapping messages (not arbitrary
        # per-message integer-hour offsets) and genuine text corroboration on generic titles.
        signed_deltas: list[float] = []
        for ext_id, stored_sent_at, _raw_meta, _stored_text, _stored_th in rows:
            s_dt = _norm_dt(stored_sent_at)
            r_dt = _norm_dt(incoming_by_ext[ext_id].sent_at)
            if s_dt is not None and r_dt is not None:
                signed_deltas.append((r_dt - s_dt).total_seconds())
        if not signed_deltas:
            return False
        median_delta = float(statistics.median(signed_deltas))
        expected_offset = round(median_delta / 900.0) * 900.0
        if abs(expected_offset) > 86400 or abs(median_delta - expected_offset) > 60.0:
            return False

        tz_matches = 0
        non_empty = 0
        text_matches = 0
        consistent_matches = 0
        for ext_id, stored_sent_at, raw_meta, stored_text, stored_th in rows:
            rec = incoming_by_ext[ext_id]
            s_dt = _norm_dt(stored_sent_at)
            r_dt = _norm_dt(rec.sent_at)
            if s_dt is None or r_dt is None:
                continue
            tz_consistent = abs(((r_dt - s_dt).total_seconds()) - expected_offset) <= 60.0
            if tz_consistent:
                tz_matches += 1
            stored_sender_id = (raw_meta or {}).get("sender_external_id")
            stored_sender_name = str((raw_meta or {}).get("source_sender_name") or "").strip()
            conflicting_ids = bool(
                stored_sender_id
                and rec.sender_external_id
                and str(stored_sender_id) != str(rec.sender_external_id)
            )
            if (stored_text or "").strip() or rec.latest_text.strip():
                non_empty += 1
                rec_hashes = {rev.text_hash for rev in rec.revisions}
                if tz_consistent and not conflicting_ids and stored_th in rec_hashes:
                    text_matches += 1
                    consistent_matches += 1
                elif (
                    not generic_title
                    and tz_consistent
                    and not conflicting_ids
                    and stored_sender_id is not None
                    and stored_sender_id == rec.sender_external_id
                    and stored_sender_name.casefold() == rec.sender_name.strip().casefold()
                ):
                    consistent_matches += 1
        if (tz_matches / len(rows)) < 0.8:
            return False
        if non_empty > 0:
            if generic_title:
                if (text_matches / non_empty) < 0.8:
                    return False
            elif (consistent_matches / non_empty) < 0.5:
                return False
        return True

    def _resolve_merged_conversation(
        self, corpus: Corpus, merge_result: MergeResult
    ) -> Conversation:
        """Reuse a compatible existing conversation while isolating unrelated default-title HTML."""
        manifest = merge_result.manifest
        incoming_by_ext = {rec.external_id: rec for rec in merge_result.messages}
        candidates: list[tuple[str, str]] = [
            (manifest.primary_platform, manifest.conversation_external_id)
        ]
        for exp in reversed(manifest.exports):
            pair = (exp.platform, exp.external_conversation_id)
            if pair not in candidates:
                candidates.append(pair)

        exact_primary_occupied = False
        for platform, external_id in candidates:
            is_synthetic = (
                platform == "telegram_html"
                or external_id.startswith("telegram-html:")
                or manifest.conversation_title.strip().casefold() in GENERIC_EXPORT_TITLES_CF
            )
            existing_rows = list(
                self.session.scalars(
                    select(Conversation)
                    .where(
                        Conversation.corpus_id == corpus.id,
                        Conversation.platform == platform,
                        (
                            (Conversation.external_id == external_id)
                            | Conversation.external_id.like(f"{external_id}:%")
                        ),
                    )
                    .order_by(Conversation.created_at.asc())
                )
            )
            for existing in existing_rows:
                if (
                    platform == manifest.primary_platform
                    and existing.external_id == manifest.conversation_external_id
                ):
                    exact_primary_occupied = True
                if not is_synthetic or self._conversation_matches_merge(
                    existing, incoming_by_ext
                ):
                    if (
                        manifest.conversation_title
                        and existing.title != manifest.conversation_title
                    ):
                        existing.title = manifest.conversation_title
                        self.session.flush()
                    return existing

        target_external_id = manifest.conversation_external_id
        if exact_primary_occupied and merge_result.messages:
            first = merge_result.messages[0]
            seed = f"{first.external_id}|{_norm_dt(first.sent_at)}|{first.revisions[0].text_hash}"
            fp = hashlib.sha256(seed.encode()).hexdigest()[:12]
            target_external_id = f"{manifest.conversation_external_id}:{fp}"

        return self._conversation(
            corpus,
            manifest.primary_platform,
            manifest.source_namespace,
            target_external_id,
            manifest.conversation_title,
        )

    def _execute_merged(
        self,
        import_run: ImportRun,
        merge_result: MergeResult,
        *,
        interrupt_after: int | None = None,
    ) -> MergeImportResult:
        corpus = self.session.get(Corpus, import_run.corpus_id)
        if corpus is None:
            raise LookupError("import corpus not found")
        manifest_dict = merge_result.manifest.to_dict()
        try:
            exact = bool(merge_result.messages) and all(
                rec.source_timezone_assumption == UNIX_UTC for rec in merge_result.messages
            )
            self._check_time_basis(corpus.id, "exact" if exact else "local")
            conversation = self._resolve_merged_conversation(corpus, merge_result)
            import_run.conversation_id = conversation.id
            self.session.commit()

            participant_cache: dict[str, Participant] = {}
            participant_sequence = [
                self.session.scalar(
                    select(func.count())
                    .select_from(Participant)
                    .where(Participant.corpus_id == corpus.id)
                )
                or 0
            ]
            processed = import_run.processed_messages
            observed_meta: dict[
                str, tuple[list[dict[str, Any]], str | None, str, dict[str, Any]]
            ] = {}
            observed_head_sigs: dict[str, tuple[str, bool, datetime | None]] = {}
            observed_reactors: dict[str, list[Reactor]] = {}
            obs_min_sent: datetime | None = None
            obs_max_sent: datetime | None = None
            reply_overrides: dict[str, str] = {}
            batch: list[MergedMessageRecord] = []
            last_ordinal = processed
            for ordinal, rec in enumerate(merge_result.messages, start=1):
                observed_meta[rec.external_id] = (
                    rec.reactions,
                    rec.sender_name,
                    rec.presence_status,
                    rec.merge_provenance(),
                )
                if rec.reactors:
                    observed_reactors[rec.external_id] = rec.reactors
                head_rev = rec.revisions[-1]
                observed_head_sigs[rec.external_id] = _rev_sig(
                    head_rev.text_hash, head_rev.revision_kind, head_rev.edited_at
                )
                sent_utc = _norm_dt(rec.sent_at)
                if sent_utc is not None:
                    obs_min_sent = (
                        sent_utc if obs_min_sent is None else min(obs_min_sent, sent_utc)
                    )
                    obs_max_sent = (
                        sent_utc if obs_max_sent is None else max(obs_max_sent, sent_utc)
                    )
                if rec.reply_to_external_id is not None:
                    reply_overrides[rec.external_id] = rec.reply_to_external_id
                if ordinal <= processed:
                    continue
                last_ordinal = ordinal
                batch.append(rec)
                hit_interrupt = interrupt_after is not None and ordinal >= interrupt_after
                if len(batch) >= self.settings.import_batch_size or hit_interrupt:
                    self._commit_merged_batch(
                        import_run,
                        corpus,
                        conversation,
                        participant_cache,
                        participant_sequence,
                        batch,
                        ordinal,
                    )
                    batch = []
                    if hit_interrupt:
                        import_run.status = "interrupted"
                        self.session.commit()
                        raise ImportInterrupted(import_run.id)
            if batch:
                self._commit_merged_batch(
                    import_run,
                    corpus,
                    conversation,
                    participant_cache,
                    participant_sequence,
                    batch,
                    last_ordinal,
                )

            self._backfill_missing_explicit_replies(
                conversation, reply_overrides_by_external_id=reply_overrides
            )
            legacy_extended = self._segment_streaming(conversation)
            per_export_windows: list[tuple[int | None, int | None, datetime, datetime]] = []
            for exp_sum in merge_result.manifest.exports:
                min_dt = _parse_iso(exp_sum.min_sent_at)
                max_dt = _parse_iso(exp_sum.max_sent_at)
                if min_dt is not None and max_dt is not None:
                    per_export_windows.append(
                        (exp_sum.min_numeric_id, exp_sum.max_numeric_id, min_dt, max_dt)
                    )
            snapshot = self._finalize_snapshot(
                import_run,
                corpus,
                conversation,
                observed_meta=observed_meta,
                observed_head_sigs=observed_head_sigs,
                observed_reactors=observed_reactors,
                incoming_coverage_windows=per_export_windows,
            )
            if not legacy_extended:
                import_run.warnings = [
                    *import_run.warnings,
                    "legacy_segmentation_not_extended_due_to_backfill",
                ]
            import_run.checkpoint = {
                **import_run.checkpoint,
                "import_mode": "merged_export",
                "merge_manifest": manifest_dict,
            }
            SnapshotSegmentationService(self.session).build(
                snapshot.id, gap_hours=self.settings.default_session_gap_hours
            )
            self.session.commit()
            self._refresh_postgres_planner_stats(import_run.processed_messages)
            base_res = self._result(import_run)
            return MergeImportResult(
                **base_res.model_dump(),
                merge_manifest=manifest_dict,
            )
        except ImportInterrupted:
            raise
        except Exception as error:
            self.session.rollback()
            persisted = self.session.get(ImportRun, import_run.id)
            if persisted is not None:
                persisted.status = "failed"
                persisted.error = str(error)
                persisted.completed_at = datetime.now(UTC)
                self.session.commit()
            raise

    def _commit_merged_batch(
        self,
        import_run: ImportRun,
        corpus: Corpus,
        conversation: Conversation,
        participant_cache: dict[str, Participant],
        participant_sequence: list[int],
        records: list[MergedMessageRecord],
        processed_ordinal: int,
    ) -> None:
        external_ids = [rec.external_id for rec in records]
        message_cache = {
            message.external_id: message
            for message in self.session.scalars(
                select(Message).where(
                    Message.conversation_id == conversation.id,
                    Message.external_id.in_(external_ids),
                )
            )
        }
        existing_revisions: dict[str, list[MessageRevision]] = {}
        if message_cache:
            revisions = self.session.scalars(
                select(MessageRevision)
                .where(
                    MessageRevision.message_id.in_(
                        [message.id for message in message_cache.values()]
                    )
                )
                .order_by(
                    MessageRevision.message_id,
                    MessageRevision.revision_number.asc(),
                )
            )
            for revision in revisions:
                existing_revisions.setdefault(revision.message_id, []).append(revision)

        existing_attachment_paths: dict[str, set[str]] = {}
        if message_cache:
            for att_msg_id, att_path in self.session.execute(
                select(AttachmentRef.message_id, AttachmentRef.path).where(
                    AttachmentRef.message_id.in_([m.id for m in message_cache.values()])
                )
            ):
                existing_attachment_paths.setdefault(att_msg_id, set()).add(att_path)

        resolved_participants: list[Participant | None] = []
        with self.session.no_autoflush:
            for rec in records:
                participant, created = self._participant(
                    corpus,
                    conversation.platform,
                    conversation.source_namespace,
                    rec.sender_external_id,
                    rec.sender_name,
                    participant_cache,
                    participant_sequence,
                )
                import_run.imported_participants += int(created)
                resolved_participants.append(participant)
        self.session.flush()

        batch_messages: list[Message] = []
        new_sources: list[tuple[Message, Participant | None, MergedMessageRecord]] = []
        reused_new_attachments: list[AttachmentRef] = []
        batch_reply_overrides: dict[str, str] = {}
        for rec, participant in zip(records, resolved_participants, strict=True):
            message = message_cache.get(rec.external_id)
            if message is None:
                message = Message(
                    id=new_id(),
                    conversation_id=conversation.id,
                    external_id=rec.external_id,
                    sender_id=participant.id if participant else None,
                    sent_at=rec.sent_at,
                    source_local_timestamp=rec.source_local_timestamp,
                    source_timezone_assumption=rec.source_timezone_assumption,
                    resolved_timestamp=rec.sent_at,
                    resolution_confidence=rec.resolution_confidence,
                    reply_to_external_id=rec.reply_to_external_id,
                    message_type=rec.message_type,
                    source_tombstone=rec.tombstone,
                    raw_metadata={
                        **rec.source_metadata,
                        "source_sender_name": rec.sender_name,
                        "sender_external_id": rec.sender_external_id,
                        "hetaira_merge": rec.merge_provenance(),
                        **(
                            {"forwarded_from": rec.forwarded_from}
                            if rec.forwarded_from
                            and not rec.source_metadata.get("forwarded_from")
                            else {}
                        ),
                    },
                )
                message_cache[rec.external_id] = message
                self.session.add(message)
                new_sources.append((message, participant, rec))
                import_run.imported_messages += 1
            else:
                import_run.reused_messages += 1
                # Message rows are immutable; materialize newly recovered replies and attachments
                # via additive ResponseRelation and AttachmentRef rows without mutating Message.
                if message.reply_to_external_id is None and rec.reply_to_external_id is not None:
                    batch_reply_overrides[message.id] = rec.reply_to_external_id
                known_paths = existing_attachment_paths.setdefault(message.id, set())
                for att in rec.attachments:
                    if att.path not in known_paths:
                        known_paths.add(att.path)
                        reused_new_attachments.append(
                            AttachmentRef(
                                id=new_id(),
                                message_id=message.id,
                                path=att.path,
                                media_type=att.media_type,
                                caption=att.caption,
                                source_metadata=att.metadata,
                            )
                        )

            # Align incoming revisions against the reconstructed logical chronological order of
            # stored revisions via exact-timestamp LCS, anchoring any recovered middle revisions
            # with `recovered_before:<rev_num>` so both three-stage recovery ([A,C]->[A,B,C]->
            # [A,B,C,D]) and post-recovery reverts ([A,C]->[A,B,C]->[C,A]) work with tied or
            # missing edit timestamps.
            stored_revs = existing_revisions.setdefault(message.id, [])
            current = stored_revs[-1] if stored_revs else None
            to_append: list[tuple[Any, str]] = [(r, r.revision_kind) for r in rec.revisions]
            if stored_revs:
                logical_stored = _logical_revision_order(stored_revs)
                stored_sigs = [
                    _rev_sig(r.text_hash, r.revision_kind, r.edited_at) for r in logical_stored
                ]
                rec_sigs = [
                    _rev_sig(r.text_hash, r.revision_kind, r.edited_at) for r in rec.revisions
                ]
                matched_map, unmatched_idxs = _align_incoming_revisions(stored_sigs, rec_sigs)
                sorted_matched_rec = sorted(matched_map)
                to_append = []
                for idx in unmatched_idxs:
                    rev_item = rec.revisions[idx]
                    next_matched_rec = next((m for m in sorted_matched_rec if m > idx), None)
                    if rev_item.revision_kind == "deleted":
                        kind_override = "deleted"
                    elif next_matched_rec is not None:
                        anchor = logical_stored[matched_map[next_matched_rec]]
                        tag = f"recovered_before:{anchor.revision_number}"
                        kind_override = tag if len(tag) <= 24 else "edit"
                    else:
                        kind_override = "edit"
                    to_append.append((rev_item, kind_override))
            for rev, kind_override in to_append:
                next_num = (current.revision_number + 1) if current is not None else 1
                rev_kind = rev.revision_kind if current is None else kind_override
                new_rev = MessageRevision(
                    id=new_id(),
                    message_id=message.id,
                    revision_number=next_num,
                    text=rev.text,
                    text_hash=rev.text_hash,
                    language=corpus.language,
                    edited_at=rev.edited_at,
                    revision_kind=rev_kind,
                )
                self.session.add(new_rev)
                stored_revs.append(new_rev)
                current = new_rev
                import_run.appended_revisions += 1
            batch_messages.append(message)

        self.session.flush()
        for message, participant, rec in new_sources:
            self.session.add(
                InteractionEvent(
                    id=new_id(),
                    conversation_id=conversation.id,
                    message_id=message.id,
                    actor_id=participant.id if participant else None,
                    event_type="SEND",
                    occurred_at=rec.sent_at,
                    payload={
                        "external_id": rec.external_id,
                        "merge_status": rec.merge_status,
                    },
                )
            )
            self.session.add_all(
                AttachmentRef(
                    id=new_id(),
                    message_id=message.id,
                    path=att.path,
                    media_type=att.media_type,
                    caption=att.caption,
                    source_metadata=att.metadata,
                )
                for att in rec.attachments
            )
        if reused_new_attachments:
            self.session.add_all(reused_new_attachments)
        self.session.flush()
        self._responses_batch(
            conversation, batch_messages, reply_overrides=batch_reply_overrides
        )
        import_run.processed_messages = processed_ordinal
        import_run.checkpoint = {
            **import_run.checkpoint,
            "processed_messages": processed_ordinal,
            "last_external_id": records[-1].external_id,
            "source_hash": import_run.source_hash,
        }
        self.session.commit()

    def _backfill_missing_explicit_replies(
        self,
        conversation: Conversation,
        *,
        reply_overrides_by_external_id: dict[str, str] | None = None,
    ) -> None:
        """Resolve explicit reply edges for messages whose targets arrived in another batch."""
        existing_subq = (
            select(ResponseRelation.source_message_id)
            .where(
                ResponseRelation.explicit.is_(True),
                ResponseRelation.relation_type == "REPLIES_TO",
            )
            .subquery()
        )
        overrides = reply_overrides_by_external_id or {}
        if overrides:
            unresolved = list(
                self.session.scalars(
                    select(Message).where(
                        Message.conversation_id == conversation.id,
                        (
                            Message.reply_to_external_id.is_not(None)
                            | Message.external_id.in_(list(overrides.keys()))
                        ),
                        Message.id.not_in(select(existing_subq.c.source_message_id)),
                    )
                )
            )
        else:
            unresolved = list(
                self.session.scalars(
                    select(Message).where(
                        Message.conversation_id == conversation.id,
                        Message.reply_to_external_id.is_not(None),
                        Message.id.not_in(select(existing_subq.c.source_message_id)),
                    )
                )
            )
        if not unresolved:
            return
        step = self.settings.import_batch_size
        for start in range(0, len(unresolved), step):
            chunk = unresolved[start : start + step]
            target_ext_ids = {
                target_ext
                for m in chunk
                if (target_ext := (m.reply_to_external_id or overrides.get(m.external_id)))
            }
            targets = {
                msg.external_id: msg.id
                for msg in self.session.scalars(
                    select(Message).where(
                        Message.conversation_id == conversation.id,
                        Message.external_id.in_(target_ext_ids),
                    )
                )
            }
            self.session.add_all(
                ResponseRelation(
                    id=new_id(),
                    source_message_id=src.id,
                    target_message_id=targets[target_ext],
                    relation_type="REPLIES_TO",
                    confidence=1.0,
                    explicit=True,
                )
                for src in chunk
                if (target_ext := (src.reply_to_external_id or overrides.get(src.external_id)))
                and target_ext in targets
            )
            self.session.flush()

    def _finalize_snapshot(
        self,
        import_run: ImportRun,
        corpus: Corpus,
        conversation: Conversation,
        *,
        observed_meta: dict[
            str, tuple[list[dict[str, Any]], str | None, str, dict[str, Any]]
        ]
        | None = None,
        observed_head_sigs: dict[str, tuple[str, bool, datetime | None]] | None = None,
        observed_reactors: dict[str, list[Reactor]] | None = None,
        incoming_coverage_windows: list[tuple[int | None, int | None, datetime, datetime]]
        | None = None,
    ) -> CorpusSnapshot:
        snapshot = CorpusSnapshot(
            id=new_id(),
            corpus_id=corpus.id,
            source_hash=import_run.source_hash,
            parent_snapshot_id=import_run.parent_snapshot_id,
            manifest_hash="pending",
            message_count=0,
            label=f"{import_run.platform}:{import_run.original_name}",
        )
        self.session.add(snapshot)
        self.session.flush()
        parent = (
            self.session.get(CorpusSnapshot, import_run.parent_snapshot_id)
            if import_run.parent_snapshot_id
            else None
        )
        parent_obs_by_msg: dict[str, SnapshotMessageObservation] = {}
        reactors_by_message: dict[str, list[Reactor]] = {}
        # Messages that this import does not hold keep the names of the parent snapshot.
        kept_from_parent: dict[str, str] = {}
        if parent is not None:
            for obs in self.session.scalars(
                select(SnapshotMessageObservation)
                .where(SnapshotMessageObservation.snapshot_id == parent.id)
                .execution_options(yield_per=self.settings.import_batch_size)
            ):
                parent_obs_by_msg[obs.message_id] = obs
            kept_from_parent = {
                message_id: message_id
                for message_id in self.session.scalars(
                    select(SnapshotMessageReactor.message_id)
                    .where(SnapshotMessageReactor.snapshot_id == parent.id)
                    .distinct()
                )
            }

            statement = (
                select(
                    SnapshotMessageRevision.message_id,
                    SnapshotMessageRevision.revision_id,
                )
                .join(Message, Message.id == SnapshotMessageRevision.message_id)
                .where(
                    SnapshotMessageRevision.snapshot_id == parent.id,
                    Message.conversation_id != conversation.id,
                )
                .order_by(SnapshotMessageRevision.message_id)
                .execution_options(yield_per=self.settings.import_batch_size)
            )
            carried_rows = list(self.session.execute(statement))
            self._copy_memberships(snapshot.id, carried_rows)
            self._copy_carried_observations(snapshot.id, carried_rows, parent_obs_by_msg)

        latest_number = (
            select(
                MessageRevision.message_id.label("message_id"),
                func.max(MessageRevision.revision_number).label("revision_number"),
            )
            .group_by(MessageRevision.message_id)
            .subquery()
        )
        current_statement = (
            select(
                Message.id,
                MessageRevision.id,
                MessageRevision.revision_number,
                MessageRevision.text_hash,
                MessageRevision.revision_kind,
                MessageRevision.edited_at,
                Message.external_id,
                Message.sent_at,
                Message.raw_metadata,
            )
            .join(latest_number, latest_number.c.message_id == Message.id)
            .join(
                MessageRevision,
                (MessageRevision.message_id == latest_number.c.message_id)
                & (MessageRevision.revision_number == latest_number.c.revision_number),
            )
            .where(Message.conversation_id == conversation.id)
            .order_by(Message.id)
            .execution_options(yield_per=self.settings.import_batch_size)
        )
        parent_same_conv_rev: dict[str, tuple[str, int]] = {}
        if parent is not None:
            for p_msg_id, p_rev_id, p_rev_num in self.session.execute(
                select(
                    SnapshotMessageRevision.message_id,
                    SnapshotMessageRevision.revision_id,
                    MessageRevision.revision_number,
                )
                .join(Message, Message.id == SnapshotMessageRevision.message_id)
                .join(
                    MessageRevision,
                    MessageRevision.id == SnapshotMessageRevision.revision_id,
                )
                .where(
                    SnapshotMessageRevision.snapshot_id == parent.id,
                    Message.conversation_id == conversation.id,
                )
            ):
                parent_same_conv_rev[p_msg_id] = (p_rev_id, p_rev_num)

        obs_lookup = observed_meta or {}
        head_sigs = observed_head_sigs or {}
        coverage_windows = incoming_coverage_windows or []

        pending = 0
        for (
            message_id,
            latest_rev_id,
            latest_rev_num,
            latest_th,
            latest_kind,
            latest_edited_at,
            external_id,
            sent_at,
            raw_metadata,
        ) in self.session.execute(current_statement):
            incoming = obs_lookup.get(external_id)
            parent_info = parent_same_conv_rev.get(message_id)
            if observed_meta is not None and incoming is None and parent_info is None:
                # Exclude orphan messages written by an earlier interrupted/failed import that
                # never produced a completed snapshot.
                continue

            if incoming is None:
                # Carry forward completed parent's exact revision (immune to interrupted writes).
                chosen_rev_id = parent_info[0] if parent_info is not None else latest_rev_id
            else:
                parent_rev_num = parent_info[1] if parent_info is not None else 0
                expected_sig = head_sigs.get(external_id)
                latest_sig = _rev_sig(latest_th, latest_kind, latest_edited_at)
                if (
                    expected_sig is None
                    or latest_rev_num <= parent_rev_num
                    or _exact_rev_sig_match(latest_sig, expected_sig)
                ):
                    chosen_rev_id = latest_rev_id
                else:
                    # Global latest revision either came from an interrupted import or was a
                    # recovered intermediate revision ([A,C] -> [A,B,C]); select exact match to
                    # this run's head (preferring highest committed parent revision, else lowest
                    # matching revision so interrupted later reverts are never chosen).
                    cand_revs = list(
                        self.session.scalars(
                            select(MessageRevision)
                            .where(MessageRevision.message_id == message_id)
                            .order_by(MessageRevision.revision_number.asc())
                        )
                    )
                    exact_matches = [
                        r
                        for r in cand_revs
                        if _exact_rev_sig_match(
                            _rev_sig(r.text_hash, r.revision_kind, r.edited_at),
                            expected_sig,
                        )
                    ]
                    in_parent_exact = [
                        r for r in exact_matches if r.revision_number <= parent_rev_num
                    ]
                    if in_parent_exact:
                        chosen_rev_id = in_parent_exact[-1].id
                    elif exact_matches:
                        chosen_rev_id = exact_matches[0].id
                    else:
                        in_parent_any = [
                            r for r in cand_revs if r.revision_number <= parent_rev_num
                        ]
                        chosen_rev_id = (
                            in_parent_any[-1].id if in_parent_any else latest_rev_id
                        )

            self.session.add(
                SnapshotMessageRevision(
                    id=new_id(),
                    snapshot_id=snapshot.id,
                    message_id=message_id,
                    revision_id=chosen_rev_id,
                )
            )
            if incoming is not None:
                rx_list, sender_name, presence_status, merge_prov = incoming
                kept_from_parent.pop(message_id, None)
                if named := (observed_reactors or {}).get(external_id):
                    reactors_by_message[message_id] = named
            else:
                prev_obs = parent_obs_by_msg.get(message_id)
                if prev_obs is not None:
                    rx_list = list(prev_obs.reactions or [])
                    sender_name = prev_obs.observed_sender_name
                else:
                    rx_list = normalize_reactions((raw_metadata or {}).get("reactions"))
                    sender_name = (raw_metadata or {}).get("source_sender_name")
                # Coverage-aware classification checked per incoming export window (so disjoint
                # exports [1,2] and [5,6] never falsely bridge the uncovered gap [3,4]).
                num_id = (
                    int(external_id)
                    if external_id and external_id.isascii() and external_id.isdigit()
                    else None
                )
                msg_sent_utc = _norm_dt(sent_at)
                if coverage_windows:
                    in_incoming_coverage = any(
                        (
                            num_id is not None
                            and w_min_num is not None
                            and w_max_num is not None
                            and w_min_num <= num_id <= w_max_num
                        )
                        or (
                            (num_id is None or w_min_num is None or w_max_num is None)
                            and msg_sent_utc is not None
                            and w_min_ts <= msg_sent_utc <= w_max_ts
                        )
                        for w_min_num, w_max_num, w_min_ts, w_max_ts in coverage_windows
                    )
                else:
                    in_incoming_coverage = True
                presence_status = (
                    "recovered_deleted" if in_incoming_coverage else "outside_later_coverage"
                )
                merge_prov = {"absent_from_import_run_id": import_run.id}

            self.session.add(
                SnapshotMessageObservation(
                    id=new_id(),
                    snapshot_id=snapshot.id,
                    message_id=message_id,
                    revision_id=chosen_rev_id,
                    presence_status=presence_status,
                    reactions=rx_list,
                    reactions_hash=reactions_hash(rx_list),
                    observed_sender_name=(
                        str(sender_name)[:240] if sender_name is not None else None
                    ),
                    merge_provenance=merge_prov,
                )
            )
            pending += 1
            if pending >= self.settings.import_batch_size:
                self.session.flush()
                pending = 0
        self.session.flush()
        digest = hashlib.sha256()
        count = 0
        manifest_rows = self.session.execute(
            select(
                SnapshotMessageRevision.message_id,
                SnapshotMessageRevision.revision_id,
            )
            .where(SnapshotMessageRevision.snapshot_id == snapshot.id)
            .order_by(SnapshotMessageRevision.message_id)
            .execution_options(yield_per=self.settings.import_batch_size)
        )
        for message_id, revision_id in manifest_rows:
            digest.update(json.dumps([message_id, revision_id], separators=(",", ":")).encode())
            count += 1
        snapshot.manifest_hash = digest.hexdigest()
        snapshot.message_count = count
        populate_snapshot_facts_in_session(self.session, import_run.corpus_id, snapshot.id)
        write_reactors(
            self.session,
            snapshot,
            reactors_by_message,
            platform=import_run.platform,
            source_namespace=import_run.source_namespace,
        )
        if parent is not None:
            copy_reactors(self.session, parent.id, snapshot.id, kept_from_parent)
        artifact = SourceArtifact(
            id=new_id(),
            snapshot_id=snapshot.id,
            sha256=import_run.source_hash,
            original_name=import_run.original_name,
            media_type=import_run.media_type,
            size_bytes=import_run.size_bytes,
            object_path=import_run.object_path,
        )
        self.session.add(artifact)
        import_run.snapshot_id = snapshot.id
        import_run.status = "completed"
        import_run.completed_at = datetime.now(UTC)
        import_run.error = None
        import_run.checkpoint = {
            **import_run.checkpoint,
            "snapshot_id": snapshot.id,
            "manifest_hash": snapshot.manifest_hash,
        }
        return snapshot

    def _copy_memberships(self, snapshot_id: str, rows) -> None:
        pending = 0
        for message_id, revision_id in rows:
            self.session.add(
                SnapshotMessageRevision(
                    id=new_id(),
                    snapshot_id=snapshot_id,
                    message_id=message_id,
                    revision_id=revision_id,
                )
            )
            pending += 1
            if pending >= self.settings.import_batch_size:
                self.session.flush()
                pending = 0

    def _copy_carried_observations(
        self,
        snapshot_id: str,
        rows: list[tuple[str, str]],
        parent_obs_by_msg: dict[str, SnapshotMessageObservation],
    ) -> None:
        pending = 0
        for message_id, revision_id in rows:
            prev = parent_obs_by_msg.get(message_id)
            rx = list(prev.reactions or []) if prev is not None else []
            self.session.add(
                SnapshotMessageObservation(
                    id=new_id(),
                    snapshot_id=snapshot_id,
                    message_id=message_id,
                    revision_id=revision_id,
                    presence_status="carried_from_parent",
                    reactions=rx,
                    reactions_hash=reactions_hash(rx),
                    observed_sender_name=prev.observed_sender_name if prev is not None else None,
                    merge_provenance=dict(prev.merge_provenance or {}) if prev is not None else {},
                )
            )
            pending += 1
            if pending >= self.settings.import_batch_size:
                self.session.flush()
                pending = 0

    def _refresh_postgres_planner_stats(self, imported_messages: int) -> None:
        """Run lightweight ANALYZE on PostgreSQL after bulk imports (>= 500 messages)
        so initial queries avoid 0-row reltuples nested-loop plans.
        """
        if imported_messages < 500:
            return
        bind = self.session.get_bind()
        if bind is None or bind.dialect.name != "postgresql":
            return
        try:
            self.session.execute(
                text(
                    "ANALYZE messages, message_revisions, snapshot_message_revisions, "
                    "snapshot_message_facts, snapshot_message_reactors, response_relations, "
                    "participants"
                )
            )
            self.session.commit()
        except Exception:
            self.session.rollback()

    def _result(self, import_run: ImportRun) -> ImportResult:
        if not import_run.snapshot_id:
            raise RuntimeError("import has not produced a snapshot")
        artifact = self.session.scalar(
            select(SourceArtifact).where(SourceArtifact.snapshot_id == import_run.snapshot_id)
        )
        if artifact is None:
            raise RuntimeError("import snapshot is missing its source artifact")
        return ImportResult(
            import_run_id=import_run.id,
            corpus_id=import_run.corpus_id,
            snapshot_id=import_run.snapshot_id,
            artifact_id=artifact.id,
            source_hash=import_run.source_hash,
            imported_messages=import_run.processed_messages,
            imported_participants=import_run.imported_participants,
            warnings=import_run.warnings,
            reactions=ReactionNamesRead(
                **reaction_names(self.session, import_run.snapshot_id)
            ),
        )

    def _latest_snapshot(self, corpus_id: str) -> CorpusSnapshot | None:
        return self.session.scalar(
            select(CorpusSnapshot)
            .where(CorpusSnapshot.corpus_id == corpus_id)
            .order_by(CorpusSnapshot.created_at.desc(), CorpusSnapshot.id.desc())
        )

    @staticmethod
    def _aware(value: datetime) -> datetime:
        return value if value.tzinfo else value.replace(tzinfo=UTC)
