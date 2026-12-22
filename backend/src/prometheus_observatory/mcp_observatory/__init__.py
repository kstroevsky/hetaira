"""Adaptive MCP Observatory for Hetaira (0B to 70B+ across 4k-128k+ contexts).

Public package exports are expanded incrementally as slices land.
"""

from .grounding import (
    ParticipantCandidate,
    ParticipantResolution,
    SnapshotWindow,
    TemporalBounds,
    as_utc,
    parse_russian_time_expr,
    resolve_participant_fuzzy,
    resolve_snapshot_window,
)
from .packer import (
    ExcerptCard,
    FactSkeleton,
    NextStepOption,
    PackedDossier,
    estimate_tokens,
    pack_dossier,
    sanitize_archive_excerpt,
)
from .profiles import (
    EpistemicGateDecision,
    ModelProfile,
    ProfileConfig,
    check_epistemic_preflight,
    compile_compact_tool_catalog,
    resolve_profile,
)
from .routed_retrieval import (
    LocalCrossEncoderReranker,
    LocalDenseScorer,
    RoutedHit,
    RoutedRetrievalEngine,
    RoutedRetrievalResult,
    TemporalEvidenceTree,
)
from .session_state import (
    EvidenceHandle,
    MessageAliasBinding,
    ObservatorySessionState,
    ParticipantAliasBinding,
    ThreadAliasBinding,
)
from .verifier import (
    VerificationIssue,
    VerificationReport,
    verify_draft_against_skeleton,
)

__all__ = [
    "EpistemicGateDecision",
    "EvidenceHandle",
    "ExcerptCard",
    "FactSkeleton",
    "LocalCrossEncoderReranker",
    "LocalDenseScorer",
    "MessageAliasBinding",
    "ModelProfile",
    "NextStepOption",
    "ObservatorySessionState",
    "PackedDossier",
    "ParticipantAliasBinding",
    "ParticipantCandidate",
    "ParticipantResolution",
    "ProfileConfig",
    "RoutedHit",
    "RoutedRetrievalEngine",
    "RoutedRetrievalResult",
    "SnapshotWindow",
    "TemporalBounds",
    "TemporalEvidenceTree",
    "ThreadAliasBinding",
    "VerificationIssue",
    "VerificationReport",
    "as_utc",
    "check_epistemic_preflight",
    "compile_compact_tool_catalog",
    "estimate_tokens",
    "pack_dossier",
    "parse_russian_time_expr",
    "resolve_participant_fuzzy",
    "resolve_profile",
    "resolve_snapshot_window",
    "sanitize_archive_excerpt",
    "verify_draft_against_skeleton",
]
