"""CLI entry point: python -m prometheus_observatory.mcp_observatory."""

from __future__ import annotations

import argparse
import json
import sys

from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import create_configured_engine, create_read_only_engine
from .embeddings import (
    DEFAULT_LOCAL_EMBEDDING_MODEL,
    DEFAULT_LOCAL_EMBEDDING_REVISION,
    LocalLoopbackEmbeddingClient,
    PersistentLocalDenseScorer,
    SnapshotEmbeddingIndexService,
)
from .harness import LoopbackOpenAIAdapter, Sub9BHarness
from .profiles import ModelProfile
from .reranker import (
    DEFAULT_LOCAL_RERANKER_MODEL,
    DEFAULT_LOCAL_RERANKER_REVISION,
    LocalLoopbackRerankerClient,
)
from .server import ObservatoryMCPServer, ToolboxFactory
from .tools import ObservatoryToolbox


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m prometheus_observatory.mcp_observatory",
        description="Hetaira Adaptive MCP Observatory (LOCAL_ONLY, read-only stdio JSON-RPC 2.0).",
    )
    parser.add_argument("--database-url", default=None, help="SQLAlchemy database URL.")
    parser.add_argument("--corpus-id", required=True, help="Target corpus UUID.")
    parser.add_argument(
        "--snapshot-id",
        default=None,
        help="Optional immutable snapshot UUID (defaults to latest snapshot in corpus).",
    )
    parser.add_argument(
        "--follow-latest",
        action="store_true",
        help="Move to a newer snapshot of the corpus when one appears. Ignored with --snapshot-id.",
    )
    parser.add_argument(
        "--profile",
        default=ModelProfile.S_TIGHT.value,
        choices=["auto", *(p.value for p in ModelProfile)],
        help="Scale-ladder profile (zero_llm, xs_harness, s_tight, m_balanced, l_deep, auto).",
    )
    parser.add_argument(
        "--context-tokens",
        type=int,
        default=8192,
        help="Client LLM context window in tokens (4096..131072).",
    )
    parser.add_argument(
        "--model-params-b",
        type=float,
        default=None,
        help="Optional model size in billions of parameters when --profile auto.",
    )
    parser.add_argument(
        "--local-llm-url",
        default=None,
        help="Optional loopback OpenAI-compatible URL (http://127.0.0.1:11434/v1) for XS_HARNESS.",
    )
    parser.add_argument(
        "--local-llm-model",
        default="qwen3:4b",
        help="Model name on the local loopback server.",
    )
    parser.add_argument(
        "--reword-answers",
        action="store_true",
        help=(
            "Let the local model put a short draft above the facts of each answer. "
            "The draft can be wrong. Requires --local-llm-url."
        ),
    )
    parser.add_argument(
        "--local-embedding-url",
        default=None,
        help=(
            "Optional loopback embedding URL (e.g. http://127.0.0.1:11434/v1 for local Ollama "
            "bge-m3). Falls back to PROMETHEUS_LOCAL_EMBEDDING_BASE_URL when set."
        ),
    )
    parser.add_argument(
        "--local-embedding-model",
        default=None,
        help=(
            "Local embedding model name (defaults to bge-m3 when --local-embedding-url is passed, "
            "or PROMETHEUS_LOCAL_EMBEDDING_MODEL when configured via environment)."
        ),
    )
    parser.add_argument(
        "--local-embedding-revision",
        default=None,
        help="Optional model revision tag pinned onto persisted snapshot_turn_embeddings.",
    )
    parser.add_argument(
        "--index-embeddings",
        action="store_true",
        help=(
            "Explicitly index contextual turn embeddings for the pinned snapshot into "
            "snapshot_turn_embeddings (pgvector on PostgreSQL 18 / float32 BLOB on SQLite) "
            "and print JSON stats."
        ),
    )
    parser.add_argument(
        "--embedding-batch-size",
        type=int,
        default=32,
        help="Batch size for --index-embeddings (1..256).",
    )
    parser.add_argument(
        "--local-reranker-url",
        default=None,
        help=(
            "Optional loopback cross-encoder reranker URL (e.g. http://127.0.0.1:8081/rerank "
            "for bge-reranker-v2-m3 or RuModernBERT); defaults to "
            "PROMETHEUS_LOCAL_RERANKER_BASE_URL."
        ),
    )
    parser.add_argument(
        "--local-reranker-model",
        default=None,
        help="Local reranker model name (defaults to BAAI/bge-reranker-v2-m3).",
    )
    parser.add_argument(
        "--local-reranker-revision",
        default=None,
        help="Optional model revision tag for the local cross-encoder reranker.",
    )
    parser.add_argument(
        "--ask",
        default=None,
        help="Optional one-shot CLI question (runs deterministic/XS_HARNESS and exits).",
    )
    return parser


def _resolve_embedding_client(args: argparse.Namespace) -> LocalLoopbackEmbeddingClient | None:
    settings = get_settings()
    base_url = args.local_embedding_url or settings.local_embedding_base_url
    if not base_url:
        return None
    if args.local_embedding_model:
        model = args.local_embedding_model
    elif args.local_embedding_url:
        model = DEFAULT_LOCAL_EMBEDDING_MODEL
    else:
        model = settings.local_embedding_model or DEFAULT_LOCAL_EMBEDDING_MODEL
    revision = args.local_embedding_revision
    if not revision:
        revision = (
            settings.local_embedding_revision
            if settings.local_embedding_revision
            and settings.local_embedding_revision != "unversioned"
            else DEFAULT_LOCAL_EMBEDDING_REVISION
        )
    return LocalLoopbackEmbeddingClient(
        base_url=base_url,
        model=model,
        model_revision=revision,
    )


def _resolve_reranker_client(args: argparse.Namespace) -> LocalLoopbackRerankerClient | None:
    settings = get_settings()
    base_url = args.local_reranker_url or settings.local_reranker_base_url
    if not base_url:
        return None
    model = (
        args.local_reranker_model
        or settings.local_reranker_model
        or DEFAULT_LOCAL_RERANKER_MODEL
    )
    revision = (
        args.local_reranker_revision
        or settings.local_reranker_revision
        or DEFAULT_LOCAL_RERANKER_REVISION
    )
    return LocalLoopbackRerankerClient(
        base_url=base_url,
        model=model,
        model_revision=revision,
    )


def toolbox_factory(
    session: Session,
    args: argparse.Namespace,
    *,
    dense_scorer: PersistentLocalDenseScorer | None = None,
    reranker: LocalLoopbackRerankerClient | None = None,
    local_llm: LoopbackOpenAIAdapter | None = None,
) -> ToolboxFactory:
    """Builds a toolbox and its harness with the same settings for any snapshot."""

    def build(snapshot_id: str | None) -> tuple[ObservatoryToolbox, Sub9BHarness]:
        toolbox = ObservatoryToolbox(
            session,
            args.corpus_id,
            snapshot_id=snapshot_id,
            profile=args.profile,
            context_tokens=args.context_tokens,
            model_params_billions=args.model_params_b,
            dense_scorer=dense_scorer,
            reranker=reranker,
        )
        harness = Sub9BHarness(toolbox, local_llm=local_llm, reword_answers=args.reword_answers)
        return toolbox, harness

    return build


def build_server(factory: ToolboxFactory, args: argparse.Namespace) -> ObservatoryMCPServer:
    toolbox, harness = factory(args.snapshot_id)
    follow = factory if args.follow_latest and args.snapshot_id is None else None
    return ObservatoryMCPServer(toolbox, harness=harness, follow_latest=follow)


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    if args.reword_answers and not args.local_llm_url:
        parser.error("--reword-answers requires --local-llm-url")

    db_url = args.database_url or get_settings().database_url
    embed_client = _resolve_embedding_client(args)
    reranker_client = _resolve_reranker_client(args)
    if args.index_embeddings and embed_client is None:
        parser.error(
            "--index-embeddings requires --local-embedding-url or "
            "PROMETHEUS_LOCAL_EMBEDDING_BASE_URL"
        )

    if args.index_embeddings:
        assert embed_client is not None
        # The only path that writes; everything below runs on a read-only connection.
        writable = create_configured_engine(db_url)
        try:
            with Session(writable, expire_on_commit=False) as session:
                stats = SnapshotEmbeddingIndexService(session, embed_client).index_snapshot(
                    args.corpus_id,
                    snapshot_id=args.snapshot_id,
                    batch_size=args.embedding_batch_size,
                )
        finally:
            writable.dispose()
        sys.stdout.write(json.dumps(stats.as_dict(), ensure_ascii=False, indent=2) + "\n")
        if not args.ask:
            return 0

    engine = create_read_only_engine(db_url)
    try:
        with Session(engine, expire_on_commit=False) as session:
            local_llm = None
            if args.local_llm_url:
                local_llm = LoopbackOpenAIAdapter(
                    base_url=args.local_llm_url,
                    model=args.local_llm_model,
                    context_window=args.context_tokens,
                )
            dense_scorer = (
                PersistentLocalDenseScorer(embed_client) if embed_client is not None else None
            )
            factory = toolbox_factory(
                session,
                args,
                dense_scorer=dense_scorer,
                reranker=reranker_client,
                local_llm=local_llm,
            )
            if args.ask:
                _, harness = factory(args.snapshot_id)
                ans = harness.answer_question(args.ask)
                sys.stdout.write(ans.final_text + "\n")
                return 0
            server = build_server(factory, args)
            server.serve_stdio()
            return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
