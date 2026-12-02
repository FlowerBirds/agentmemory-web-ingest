"""Command-line entry point.

The argument structure is fixed by the design; the command implementations are
built module by module. Each command that is not yet implemented exits with a
clear message rather than silently doing nothing.
"""

from __future__ import annotations

import argparse
import sys

from agentmemory_web_ingest import __version__


def _not_implemented(name: str) -> int:
    print(f"`{name}` is not implemented yet.", file=sys.stderr)
    return 2


def _cmd_run(args: argparse.Namespace) -> int:
    return _not_implemented("run")


def _cmd_ingest(args: argparse.Namespace) -> int:
    return _not_implemented("ingest")


def _cmd_web(args: argparse.Namespace) -> int:
    return _not_implemented("web")


def _cmd_feeds(args: argparse.Namespace) -> int:
    return _not_implemented("feeds")


def _cmd_status(args: argparse.Namespace) -> int:
    return _not_implemented("status")


def _cmd_config(args: argparse.Namespace) -> int:
    return _not_implemented("config")


def _cmd_healthcheck(args: argparse.Namespace) -> int:
    return _not_implemented("healthcheck")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agentmemory-web-ingest",
        description="Crawl articles, distil them with an LLM, write them into agentmemory.",
    )
    parser.add_argument("--version", action="version", version=__version__)

    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="Start the scheduler loop")
    run.add_argument(
        "--with-web",
        action="store_true",
        help="Also start the web page in the same process",
    )
    run.set_defaults(func=_cmd_run)

    ingest = sub.add_parser("ingest", help="Ingest a single URL now")
    ingest.add_argument("url", help="The article URL to ingest")
    ingest.set_defaults(func=_cmd_ingest)

    web = sub.add_parser("web", help="Start the web page")
    web.set_defaults(func=_cmd_web)

    feeds = sub.add_parser("feeds", help="Manage the subscription list")
    feeds_sub = feeds.add_subparsers(dest="feeds_command", required=True)

    feeds_list = feeds_sub.add_parser("list", help="List the subscriptions")
    feeds_list.set_defaults(func=_cmd_feeds)

    feeds_add = feeds_sub.add_parser("add", help="Add a subscription")
    feeds_add.add_argument("url", help="The feed URL to subscribe to")
    feeds_add.set_defaults(func=_cmd_feeds)

    feeds_remove = feeds_sub.add_parser("remove", help="Remove a subscription")
    feeds_remove.add_argument("url", help="The feed URL to unsubscribe from")
    feeds_remove.set_defaults(func=_cmd_feeds)

    status = sub.add_parser("status", help="Print the store's contents")
    status.set_defaults(func=_cmd_status)

    config = sub.add_parser("config", help="Print the resolved configuration")
    config.set_defaults(func=_cmd_config)

    healthcheck = sub.add_parser(
        "healthcheck",
        help="Check that agentmemory is reachable; exit non-zero if not",
    )
    healthcheck.set_defaults(func=_cmd_healthcheck)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
