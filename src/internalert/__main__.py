"""Command-line entry point for internalert."""

import argparse


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m internalert")
    sub = parser.add_subparsers(dest="command")

    run = sub.add_parser("run", help="run the daily pipeline")
    run.add_argument("--dry-run", action="store_true", help="print output without writes or email")
    run.add_argument("--source", help="run only one source")

    sub.add_parser("rescore", help="re-score recent listings")
    sub.add_parser("stats", help="show database statistics")
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    if args.command is None:
        parser.print_help()


if __name__ == "__main__":
    main()
