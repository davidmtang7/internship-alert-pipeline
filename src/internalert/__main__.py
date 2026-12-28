"""Command-line entry point for internalert."""

import argparse
import sys

from internalert.config import load_env
from internalert.pipeline import SOURCE_NAMES, ConfigError, Pipeline
from internalert.scoring import ScoringUnavailable


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m internalert")
    sub = parser.add_subparsers(dest="command")

    run = sub.add_parser("run", help="run the daily pipeline")
    run.add_argument("--dry-run", action="store_true", help="print output without writes or email")
    run.add_argument("--source", choices=SOURCE_NAMES, help="run only one source")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0

    load_env(".env")
    try:
        pipeline = Pipeline(dry_run=args.dry_run)
        if args.source:
            pipeline.sources = [item for item in pipeline.sources if item.name == args.source]
        digest = pipeline.run()
    except (ConfigError, ScoringUnavailable) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    for name in ("home", "elsewhere", "unverified", "unscored"):
        items = getattr(digest, name)
        print(f"\n== {name} ({len(items)})")
        for item in items:
            listing, score = item.listing, item.score
            fit = f"fit {score.fit}/10, {score.eligibility_note}" if score else "no score"
            print(f"[{listing.region}] {listing.company} | {listing.title} | {fit}")
    for error in pipeline.report.errors:
        print(f"ERROR {error['source']}: {error['message']}", file=sys.stderr)
    return 1 if pipeline.report.errors and not pipeline.report.source_counts else 0


if __name__ == "__main__":
    sys.exit(main())
