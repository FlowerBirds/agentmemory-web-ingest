"""Command-line entry point."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from typing import Any

from agentmemory_web_ingest import __version__
from agentmemory_web_ingest.config import ConfigError, Settings, load_settings

REDACTED = "<redacted>"


def _settings() -> Settings:
    return load_settings()


def _configure_logging(settings: Settings) -> None:
    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def _store(settings: Settings):
    from agentmemory_web_ingest.store import Store

    return Store(settings.state_db)


def _pipeline(settings: Settings):
    from agentmemory_web_ingest.pipeline import PipelineImpl

    return PipelineImpl(settings)


def _origin(settings: Settings, env_name: str) -> str:
    """Where the value came from: environment, file: <path>, or default."""
    return settings.origins.get(env_name, "default")


def _cmd_run(args: argparse.Namespace) -> int:
    from agentmemory_web_ingest.scheduler import Scheduler

    settings = _settings()
    _configure_logging(settings)

    with _store(settings) as store:
        scheduler = Scheduler(settings, store, _pipeline(settings), feeds=settings.feeds)
        scheduler.import_configured_feeds()

        if args.with_web:
            from agentmemory_web_ingest.webapp import WebApp

            web = WebApp(
                token=settings.web_token or "",
                host=settings.web_host,
                port=settings.web_port,
                pipeline=_pipeline(settings),
                store=store,
            )
            web.start_background()
            print(f"web page listening on {settings.web_host}:{web.port}")

        scheduler.run_forever()
    return 0


def _cmd_ingest(args: argparse.Namespace) -> int:
    settings = _settings()
    _configure_logging(settings)

    report = _pipeline(settings).ingest(args.url)
    print(json.dumps(_report_to_dict(report), ensure_ascii=False, indent=2))
    return 0 if report.status == "ok" else 1


def _cmd_web(args: argparse.Namespace) -> int:
    from agentmemory_web_ingest.webapp import WebApp

    settings = _settings()
    _configure_logging(settings)

    token = settings.web_token
    if not token:
        print(
            "WEB_INGEST_WEB_TOKEN is required (or WEB_INGEST_WEB_TOKEN_FILE)",
            file=sys.stderr,
        )
        return 2

    with _store(settings) as store:
        web = WebApp(
            token=token,
            host=settings.web_host,
            port=settings.web_port,
            pipeline=_pipeline(settings),
            store=store,
        )
        print(f"web page listening on {settings.web_host}:{settings.web_port}")
        web.serve_forever()
    return 0


def _cmd_feeds(args: argparse.Namespace) -> int:
    settings = _settings()
    _configure_logging(settings)

    with _store(settings) as store:
        if args.feeds_command == "list":
            for feed in store.list_all_feeds():
                print(f"{feed['url']}\t{feed['title'] or ''}\t{feed['source']}")
            return 0

        if args.feeds_command == "add":
            store.add_feed(args.url, source="web")
            print(f"added {args.url}")
            return 0

        if args.feeds_command == "remove":
            store.remove_feed(args.url)
            print(f"removed {args.url}")
            return 0

    return 2


def _cmd_status(args: argparse.Namespace) -> int:
    settings = _settings()
    _configure_logging(settings)

    with _store(settings) as store:
        counts = store.article_counts()
        feeds = store.list_all_feeds()
        print(f"subscriptions: {len(feeds)}")
        print(f"articles: {counts['total']} ({counts['ok']} ok, {counts['failed']} failed)")
    return 0


def _describe(settings: Settings) -> list[tuple[str, str, str]]:
    """The settings, their values and where each came from."""

    def origin(name: str) -> str:
        return _origin(settings, name)

    return [
        ("AGENTMEMORY_URL", settings.agentmemory_url, origin("AGENTMEMORY_URL")),
        ("AGENTMEMORY_SECRET", REDACTED, origin("AGENTMEMORY_SECRET")),
        (
            "AGENTMEMORY_PROJECT",
            settings.agentmemory_project,
            origin("AGENTMEMORY_PROJECT"),
        ),
        ("LLM_BASE_URL", settings.llm_base_url, origin("LLM_BASE_URL")),
        ("LLM_API_KEY", REDACTED, origin("LLM_API_KEY")),
        ("LLM_MODEL", settings.llm_model, origin("LLM_MODEL")),
        ("LLM_TIMEOUT", str(settings.llm_timeout), origin("LLM_TIMEOUT")),
        (
            "LLM_REASONING_SPLIT",
            "true" if settings.llm_reasoning_split else "false",
            origin("LLM_REASONING_SPLIT"),
        ),
        (
            "WEB_INGEST_FEEDS",
            ", ".join(settings.feeds) or "-",
            origin("WEB_INGEST_FEEDS"),
        ),
        (
            "WEB_INGEST_DEDUP_THRESHOLD",
            str(settings.dedup_threshold),
            origin("WEB_INGEST_DEDUP_THRESHOLD"),
        ),
        (
            "WEB_INGEST_MIN_POINTS",
            str(settings.min_points),
            origin("WEB_INGEST_MIN_POINTS"),
        ),
        (
            "WEB_INGEST_MAX_POINTS",
            str(settings.max_points),
            origin("WEB_INGEST_MAX_POINTS"),
        ),
        (
            "WEB_INGEST_DISTILL_MODE",
            settings.distill_mode,
            origin("WEB_INGEST_DISTILL_MODE"),
        ),
        (
            "WEB_INGEST_CHUNK_CHARS",
            str(settings.chunk_chars),
            origin("WEB_INGEST_CHUNK_CHARS"),
        ),
        ("WEB_INGEST_STATE_DIR", settings.state_dir, origin("WEB_INGEST_STATE_DIR")),
        ("WEB_INGEST_STATE_DB", settings.state_db, origin("WEB_INGEST_STATE_DB")),
        ("WEB_INGEST_WEB_HOST", settings.web_host, origin("WEB_INGEST_WEB_HOST")),
        ("WEB_INGEST_WEB_PORT", str(settings.web_port), origin("WEB_INGEST_WEB_PORT")),
        (
            "WEB_INGEST_WEB_TOKEN",
            REDACTED if settings.web_token else "-",
            origin("WEB_INGEST_WEB_TOKEN"),
        ),
        ("LOG_LEVEL", settings.log_level, origin("LOG_LEVEL")),
    ]


def _cmd_config(args: argparse.Namespace) -> int:
    settings = _settings()

    print(f"{'setting':<32} {'value':<40} origin")
    for name, value, origin in _describe(settings):
        print(f"{name:<32} {value:<40} {origin}")
    return 0


def _cmd_healthcheck(args: argparse.Namespace) -> int:
    import httpx

    from agentmemory_web_ingest.config import load_agentmemory_settings

    # Only the agentmemory settings matter here. Requiring an LLM key to
    # report that the daemon is unreachable would make the healthcheck fail
    # for a reason that has nothing to do with the check.
    settings = load_agentmemory_settings()
    endpoint = f"{settings.agentmemory_url.rstrip('/')}/agentmemory/mcp"

    try:
        response = httpx.post(
            endpoint,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "add_memory", "arguments": {"content": "healthcheck"}},
            },
            headers={
                "Authorization": f"Bearer {settings.agentmemory_secret}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            timeout=10,
        )
    except httpx.HTTPError as exc:
        print(
            f"agentmemory is unreachable at {settings.agentmemory_url}: {exc}",
            file=sys.stderr,
        )
        return 1

    if response.status_code == 401:
        print("agentmemory rejected the credentials", file=sys.stderr)
        return 1
    if response.status_code >= 400:
        print(f"agentmemory returned HTTP {response.status_code}", file=sys.stderr)
        return 1

    print("ok")
    return 0


def _report_to_dict(report: Any) -> dict[str, Any]:
    return {
        "url": report.url,
        "title": report.title,
        "status": report.status,
        "summary_written": report.summary_written,
        "points_written": report.points_written,
        "points_dropped": report.points_dropped,
        "memory_ids": report.memory_ids,
        "error": report.error,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agentmemory-web-ingest",
        description=(
            "Crawl articles, distil them with an LLM, write them into agentmemory."
        ),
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

    try:
        return args.func(args)
    except ConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
