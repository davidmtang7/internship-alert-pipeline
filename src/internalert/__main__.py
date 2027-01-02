"""Command-line entry point for internalert."""

import argparse
import sys

from internalert.config import load_env
from internalert.mailer import MailError
from internalert.pipeline import SOURCE_NAMES, ConfigError, Pipeline
from internalert.scoring import ScoringUnavailable


def positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m internalert")
    sub = parser.add_subparsers(dest="command")

    run = sub.add_parser("run", help="run the daily pipeline")
    run.add_argument("--dry-run", action="store_true", help="print output without writes or email")
    run.add_argument("--source", choices=SOURCE_NAMES, help="run only one source")
    run.add_argument(
        "--max-calls", type=positive_int, help="AI call cap for this run only (default: profile.yaml)"
    )
    run.add_argument(
        "--once-per-day", action="store_true", help="do nothing if a run already succeeded today"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0

    load_env(".env")
    try:
        pipeline = Pipeline(dry_run=args.dry_run, max_calls=args.max_calls)
        if args.source:
            pipeline.sources = [item for item in pipeline.sources if item.name == args.source]
        if args.once_per_day and pipeline.already_ran_today():
            print("Already ran today; nothing to do")
            return 0
        digest = pipeline.run()
    except (ConfigError, ScoringUnavailable, MailError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.dry_run:
        print(f"DRY RUN: no email sent, no state saved\nSubject: {digest.subject}\n")
        print(pipeline.render_text(digest))
    else:
        # Counts only: workflow logs should not list personal matches.
        print(f"Emailed {pipeline.report.emailed_count} listings; {digest.queued} queued")
    for error in pipeline.report.errors:
        print(f"ERROR {error['source']}: {error['message']}", file=sys.stderr)
    # Fail the workflow, so GitHub notifies, when no source could be read.
    return 1 if pipeline.report.errors and not pipeline.report.source_counts else 0


if __name__ == "__main__":
    sys.exit(main())
