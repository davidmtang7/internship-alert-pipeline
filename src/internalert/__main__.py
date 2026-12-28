"""Command-line entry point for internalert."""

import argparse
import sys

from internalert.pipeline import SOURCE_NAMES, Pipeline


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

    pipeline = Pipeline(dry_run=args.dry_run)
    if args.source:
        pipeline.sources = [item for item in pipeline.sources if item.name == args.source]
    listings = pipeline.run()
    for listing in listings:
        print(f"[{listing.region}] {listing.company} | {listing.title} | {listing.url}")
    print(f"{len(listings)} new listings passed the rules; fetched {pipeline.source_counts}")
    for error in pipeline.errors:
        print(f"ERROR {error['source']}: {error['message']}", file=sys.stderr)
    return 1 if pipeline.errors and not pipeline.source_counts else 0


if __name__ == "__main__":
    sys.exit(main())
