"""Run the assistant replay on one snapshot. Prints numbers only.

    python scripts/run_assistant_replay.py --database-url <url> --corpus-id <id>
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path[:0] = [str(_BACKEND / "src")]

from prometheus_observatory.assistant_replay import (
    DEFAULT_OUT,
    ReplayInvalid,
    ReplayNotFound,
    dumps_replay,
    run_replay,
)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python scripts/run_assistant_replay.py",
        description="Replay shared chat rules on one snapshot. Writes numbers only.",
    )
    parser.add_argument("--database-url", required=True, help="SQLAlchemy database URL.")
    parser.add_argument("--corpus-id", required=True, help="Target corpus UUID.")
    parser.add_argument(
        "--snapshot-id",
        default=None,
        help="Optional immutable snapshot UUID (defaults to the latest snapshot).",
    )
    parser.add_argument(
        "--ignore-participant",
        action="append",
        default=[],
        dest="ignored",
        help="Participant id to leave out of person-level checks. Repeatable.",
    )
    parser.add_argument(
        "--out",
        default=str(DEFAULT_OUT),
        help="Result path (default: backend/data/assistant_replay.json).",
    )
    parser.add_argument(
        "--record-consent",
        choices=("G-DATA",),
        default=None,
        help="Record the owner's G-DATA yes and its date in the replay report.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    try:
        payload = run_replay(
            args.database_url,
            args.corpus_id,
            snapshot_id=args.snapshot_id,
            ignored=args.ignored,
            out=Path(args.out),
            record_consent=args.record_consent,
        )
    except ReplayNotFound:
        print("missing", file=sys.stderr)
        return 2
    except ReplayInvalid:
        print("invalid", file=sys.stderr)
        return 2
    sys.stdout.write(dumps_replay(payload))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
