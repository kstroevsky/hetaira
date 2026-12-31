#!/usr/bin/env python3
"""Merge two or more overlapping Telegram exports (HTML directories/tarballs or JSON).

Preserves deleted messages from older exports, restores reply targets, orders edits
chronologically regardless of argument order, reconciles sender identities and Deleted
Account transitions, and tracks reaction evolution.

Prints ONLY the privacy-safe aggregate merge manifest to stdout (never raw message texts).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from prometheus_observatory.importers.merger import (
    ExportInput,
    ExportMergeService,
    write_merged_telegram_json,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Deterministically merge overlapping Telegram exports."
    )
    parser.add_argument(
        "exports",
        nargs="+",
        type=Path,
        help="Two or more Telegram export paths (HTML directories, tarballs, or JSON files).",
    )
    parser.add_argument(
        "--out",
        required=True,
        type=Path,
        help="Destination path for portable Telegram-compatible merged JSON export.",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="Optional sidecar JSON path for the auditable MergeManifest.",
    )
    parser.add_argument(
        "--platform",
        choices=["auto", "telegram", "telegram_html"],
        default="auto",
        help="Force parser platform instead of auto-detecting per input.",
    )
    parser.add_argument(
        "--preserve-order",
        action="store_true",
        help="Use CLI argument order instead of chronological auto-ordering.",
    )
    parser.add_argument(
        "--allow-incompatible",
        action="store_true",
        help="Allow merging exports even when conversation IDs/content overlap checks warn.",
    )
    args = parser.parse_args()

    inputs = [
        ExportInput(
            path=path,
            platform=None if args.platform == "auto" else args.platform,
            label=path.name,
        )
        for path in args.exports
    ]
    result = ExportMergeService().merge(
        inputs,
        preserve_input_order=args.preserve_order,
        allow_incompatible=args.allow_incompatible,
    )
    write_merged_telegram_json(result, args.out, manifest_path=args.manifest)
    print(json.dumps(result.manifest.to_dict(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
