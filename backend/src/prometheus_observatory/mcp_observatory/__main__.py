"""CLI entry point: python -m prometheus_observatory.mcp_observatory."""

from __future__ import annotations

import argparse
import sys

from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import create_configured_engine
from .harness import LoopbackOpenAIAdapter, Sub9BHarness
from .profiles import ModelProfile
from .server import ObservatoryMCPServer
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
        "--ask",
        default=None,
        help="Optional one-shot CLI question (runs deterministic/XS_HARNESS and exits).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    db_url = args.database_url or get_settings().database_url
    engine = create_configured_engine(db_url)
    try:
        with Session(engine, expire_on_commit=False) as session:
            local_llm = None
            if args.local_llm_url:
                local_llm = LoopbackOpenAIAdapter(
                    base_url=args.local_llm_url,
                    model=args.local_llm_model,
                    context_window=args.context_tokens,
                )
            toolbox = ObservatoryToolbox(
                session,
                args.corpus_id,
                snapshot_id=args.snapshot_id,
                profile=args.profile,
                context_tokens=args.context_tokens,
                model_params_billions=args.model_params_b,
            )
            harness = Sub9BHarness(toolbox, local_llm=local_llm)
            if args.ask:
                ans = harness.answer_question(args.ask)
                sys.stdout.write(ans.final_text + "\n")
                return 0
            server = ObservatoryMCPServer(toolbox, harness=harness)
            server.serve_stdio()
            return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
