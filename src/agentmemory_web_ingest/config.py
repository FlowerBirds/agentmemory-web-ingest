"""Configuration resolution.

The only module that reads the environment or the configuration file. Every
other module receives an already-validated Settings object.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_STATE_DIR_NAME = ".agentmemory-web-ingest"
DEFAULT_AGENTMEMORY_URL = "http://127.0.0.1:3111"
DEFAULT_AGENTMEMORY_PROJECT = "web-knowledge"
DEFAULT_DEDUP_THRESHOLD = 0.7
DEFAULT_MIN_POINTS = 2
DEFAULT_MAX_POINTS = 5
DEFAULT_DISTILL_MODE = "chunk"
DISTILL_MODES = ("chunk", "llm")
DEFAULT_CHUNK_CHARS = 1200
DEFAULT_MIN_TEXT_CHARS = 500
DEFAULT_MAX_HTML_BYTES = 5242880
DEFAULT_FETCH_TIMEOUT = 30
DEFAULT_LLM_TIMEOUT = 120
DEFAULT_LLM_REASONING_SPLIT = True
DEFAULT_MAX_WRITE_ATTEMPTS = 3
DEFAULT_MAX_FEED_FAILURES = 10
DEFAULT_MAX_ARTICLES_PER_CYCLE = 20
DEFAULT_FEED_POLL_INTERVAL = 1800
DEFAULT_WEB_HOST = "127.0.0.1"
DEFAULT_WEB_PORT = 8787
DEFAULT_LOG_LEVEL = "INFO"

MEMORY_TYPES = ("pattern", "preference", "architecture", "bug", "workflow", "fact")

# section -> key -> environment variable. One-to-one: every key has exactly one
# environment equivalent, so there is never a question of which source wins.
ENV_BY_KEY: dict[str, dict[str, str]] = {
    "agentmemory": {
        "url": "AGENTMEMORY_URL",
        "secret": "AGENTMEMORY_SECRET",
        "secret_file": "AGENTMEMORY_SECRET_FILE",
        "project": "AGENTMEMORY_PROJECT",
    },
    "llm": {
        "base_url": "LLM_BASE_URL",
        "api_key": "LLM_API_KEY",
        "api_key_file": "LLM_API_KEY_FILE",
        "model": "LLM_MODEL",
        "timeout": "LLM_TIMEOUT",
        "reasoning_split": "LLM_REASONING_SPLIT",
    },
    "ingest": {
        "feeds": "WEB_INGEST_FEEDS",
        "feed_poll_interval": "WEB_INGEST_FEED_POLL_INTERVAL",
        "dedup_threshold": "WEB_INGEST_DEDUP_THRESHOLD",
        "min_points": "WEB_INGEST_MIN_POINTS",
        "max_points": "WEB_INGEST_MAX_POINTS",
        "distill_mode": "WEB_INGEST_DISTILL_MODE",
        "chunk_chars": "WEB_INGEST_CHUNK_CHARS",
        "min_text_chars": "WEB_INGEST_MIN_TEXT_CHARS",
        "max_html_bytes": "WEB_INGEST_MAX_HTML_BYTES",
        "fetch_timeout": "WEB_INGEST_FETCH_TIMEOUT",
        "max_write_attempts": "WEB_INGEST_MAX_WRITE_ATTEMPTS",
        "max_feed_failures": "WEB_INGEST_MAX_FEED_FAILURES",
        "max_articles_per_cycle": "WEB_INGEST_MAX_ARTICLES_PER_CYCLE",
    },
    "state": {
        "dir": "WEB_INGEST_STATE_DIR",
        "db": "WEB_INGEST_STATE_DB",
    },
    "web": {
        "host": "WEB_INGEST_WEB_HOST",
        "port": "WEB_INGEST_WEB_PORT",
        "token": "WEB_INGEST_WEB_TOKEN",
        "token_file": "WEB_INGEST_WEB_TOKEN_FILE",
    },
    "logging": {
        "level": "LOG_LEVEL",
    },
}

# Settings whose value is a secret. The TOML file may carry them inline — a
# local deployment keeps one file with everything in it — and so may the
# environment, under the variable named in ENV_BY_KEY.
#
# Each of these has a matching *_FILE key: a file whose contents are the
# secret. The file form keeps the top precedence (file > environment > the
# inline value in the TOML file), because a mounted secret file is the form
# that does not leak into `docker inspect` or `kubectl describe pod`.
SECRET_KEYS = {
    ("agentmemory", "secret"),
    ("llm", "api_key"),
    ("web", "token"),
}


class ConfigError(Exception):
    """Raised when the configuration is invalid. Collects every problem."""


@dataclass(frozen=True)
class Settings:
    agentmemory_url: str
    agentmemory_secret: str
    agentmemory_project: str
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_timeout: int
    llm_reasoning_split: bool = True
    feeds: list[str] = field(default_factory=list)
    feed_poll_interval: int = DEFAULT_FEED_POLL_INTERVAL
    dedup_threshold: float = DEFAULT_DEDUP_THRESHOLD
    min_points: int = DEFAULT_MIN_POINTS
    max_points: int = DEFAULT_MAX_POINTS
    # How a fetched article becomes memories: "chunk" splits the extracted
    # main text locally with no LLM call, "llm" distils it into a summary and
    # key points. Chunk is the default because it costs nothing.
    distill_mode: str = DEFAULT_DISTILL_MODE
    chunk_chars: int = DEFAULT_CHUNK_CHARS
    min_text_chars: int = DEFAULT_MIN_TEXT_CHARS
    max_html_bytes: int = DEFAULT_MAX_HTML_BYTES
    fetch_timeout: int = DEFAULT_FETCH_TIMEOUT
    max_write_attempts: int = DEFAULT_MAX_WRITE_ATTEMPTS
    max_feed_failures: int = DEFAULT_MAX_FEED_FAILURES
    max_articles_per_cycle: int = DEFAULT_MAX_ARTICLES_PER_CYCLE
    state_dir: str = ""
    state_db: str | None = None
    web_host: str = DEFAULT_WEB_HOST
    web_port: int = DEFAULT_WEB_PORT
    web_token: str | None = None
    log_level: str = DEFAULT_LOG_LEVEL
    # Where each setting's value came from, keyed by its environment
    # variable name: "environment", "file: <path>", or "default". The
    # `config` command prints this so an operator can see what the process
    # actually resolved without reading every source.
    origins: dict[str, str] = field(default_factory=dict)


def _default_state_dir() -> str:
    return str(Path.home() / DEFAULT_STATE_DIR_NAME)


def _is_absolute(path: str) -> bool:
    """True for an absolute path in either POSIX or Windows form.

    A POSIX path is absolute when it starts with a slash; a Windows path when
    it has a drive letter or starts with a UNC prefix. Both are recognised on
    every platform, because the configured paths are POSIX-shaped regardless of
    where the service runs.
    """
    if path.startswith("/"):
        return True
    if path.startswith("\\\\"):
        return True
    return len(path) > 1 and path[1] == ":"


def _join(base: str, name: str) -> str:
    """Join a directory and a file name, keeping POSIX separators."""
    separator = "/" if base.startswith("/") or "/" in base else "\\"
    if base.endswith(("/", "\\")):
        return f"{base}{name}"
    return f"{base}{separator}{name}"


def _read_secret_file(path: str, label: str, errors: list[str]) -> str | None:
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        errors.append(f"{label}: cannot read {path!r}: {exc}")
        return None
    value = raw.strip()
    if not value:
        errors.append(f"{label}: secret file {path!r} is empty")
        return None
    return value


def _env_int(name: str, errors: list[str]) -> int | None:
    raw = os.environ.get(name)
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        errors.append(f"{name}: {raw!r} is not an integer")
        return None


def _env_float(name: str, errors: list[str]) -> float | None:
    raw = os.environ.get(name)
    if raw is None:
        return None
    try:
        return float(raw)
    except ValueError:
        errors.append(f"{name}: {raw!r} is not a number")
        return None


def _load_file(path: str, errors: list[str]) -> dict[str, Any]:
    try:
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
    except OSError as exc:
        errors.append(f"WEB_INGEST_CONFIG: cannot read {path!r}: {exc}")
        return {}
    except tomllib.TOMLDecodeError as exc:
        errors.append(f"WEB_INGEST_CONFIG: {path!r} is not valid TOML: {exc}")
        return {}

    for section, keys in data.items():
        if section not in ENV_BY_KEY:
            errors.append(f"{path}: unknown section [{section}]")
            continue
        if not isinstance(keys, dict):
            errors.append(f"{path}: [{section}] must be a table")
            continue
        for key in keys:
            if key not in ENV_BY_KEY[section]:
                errors.append(f"{path}: unknown key [{section}].{key}")
    return data


def _merged(section: str, key: str, file_data: dict[str, Any]) -> tuple[Any, str]:
    """Return (value, origin) for one setting, environment winning over the file."""
    env_name = ENV_BY_KEY[section][key]
    raw = os.environ.get(env_name)
    if raw is not None:
        return raw, "environment"
    table = file_data.get(section)
    if isinstance(table, dict) and key in table:
        return table[key], "file"
    return None, "default"


def _origin_label(origin: str, config_path: str | None) -> str:
    """Turn an internal origin into what the `config` command prints.

    A value from the file names the file, because that is what an operator
    needs to see: which file to edit.
    """
    if origin == "file":
        return f"file: {config_path}" if config_path else "file"
    return origin


def resolve_state_db_path(
    state_dir: str | None, state_db: str | None, default_dir: str
) -> str:
    """Resolve the SQLite path.

    An absolute state_db is used verbatim. A relative one resolves inside
    state_dir. Neither ever resolves against the working directory.

    The path is assembled with string joining rather than pathlib, because the
    configured paths are POSIX-shaped (`/var/lib/agentmemory-web-ingest`)
    regardless of the platform the service runs on. pathlib would rewrite them
    into the host's separators, which turns a container path into something that
    does not name the same location.
    """
    if state_db:
        if _is_absolute(state_db):
            return state_db
        base = state_dir if state_dir else default_dir
        return _join(base, state_db)
    base = state_dir if state_dir else default_dir
    return _join(base, "state.db")


def load_settings(environ: dict[str, str] | None = None) -> Settings:
    """Resolve settings from the environment, the TOML file and the defaults.

    Raises ConfigError listing every problem found, not just the first.
    """
    return _load(require_llm=True, environ=environ)


def load_agentmemory_settings(environ: dict[str, str] | None = None) -> Settings:
    """Resolve only the settings needed to reach agentmemory.

    The healthcheck uses this: it must be able to report that agentmemory is
    unreachable without also requiring an LLM key that has nothing to do with
    the check.
    """
    return _load(require_llm=False, environ=environ)


def _load(require_llm: bool, environ: dict[str, str] | None = None) -> Settings:
    if environ is not None:
        os.environ.update(environ)

    errors: list[str] = []
    file_data: dict[str, Any] = {}
    # Where each setting came from, keyed by its environment variable name.
    # The `config` command prints this.
    origins: dict[str, str] = {}

    config_path = os.environ.get("WEB_INGEST_CONFIG")
    if config_path:
        file_data = _load_file(config_path, errors)

    def record(section: str, key: str, origin: str) -> None:
        origins[ENV_BY_KEY[section][key]] = _origin_label(origin, config_path)

    def get(section: str, key: str, default: Any) -> Any:
        value, origin = _merged(section, key, file_data)
        record(section, key, origin)
        return default if value is None else value

    def get_int(section: str, key: str, default: int) -> int:
        value, origin = _merged(section, key, file_data)
        record(section, key, origin)
        if value is None:
            return default
        if origin == "environment":
            parsed = _env_int(ENV_BY_KEY[section][key], errors)
            return default if parsed is None else parsed
        try:
            return int(value)
        except (TypeError, ValueError):
            errors.append(f"{ENV_BY_KEY[section][key]}: {value!r} is not an integer")
            return default

    def get_float(section: str, key: str, default: float) -> float:
        value, origin = _merged(section, key, file_data)
        record(section, key, origin)
        if value is None:
            return default
        if origin == "environment":
            parsed = _env_float(ENV_BY_KEY[section][key], errors)
            return default if parsed is None else parsed
        try:
            return float(value)
        except (TypeError, ValueError):
            errors.append(f"{ENV_BY_KEY[section][key]}: {value!r} is not a number")
            return default

    def get_str(section: str, key: str, default: str) -> str:
        value, origin = _merged(section, key, file_data)
        record(section, key, origin)
        return default if value is None else str(value)

    def get_bool(section: str, key: str, default: bool) -> bool:
        value, origin = _merged(section, key, file_data)
        record(section, key, origin)
        if value is None:
            return default
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in ("true", "1", "yes", "on"):
            return True
        if text in ("false", "0", "no", "off"):
            return False
        errors.append(
            f"{ENV_BY_KEY[section][key]}: {value!r} is not a boolean "
            f"(use true or false)"
        )
        return default

    # Secrets, in descending precedence: the *_FILE, then the environment
    # variable, then the inline value in the TOML file.
    #
    # The file form wins because a mounted secret file is the one that does
    # not leak into `docker inspect` or `kubectl describe pod`, so a
    # deployment that sets both means the mounted file.
    def get_secret(
        env_name: str, file_key: tuple[str, str], inline_key: tuple[str, str]
    ) -> str | None:
        file_value, file_origin = _merged(file_key[0], file_key[1], file_data)
        if file_value is not None:
            origins[env_name] = _origin_label(file_origin, config_path)
            return _read_secret_file(str(file_value), env_name, errors)

        raw = os.environ.get(env_name)
        if raw is not None:
            origins[env_name] = "environment"
            value = raw.strip()
            if not value:
                errors.append(f"{env_name}: is empty")
                return None
            return value

        inline, inline_origin = _merged(inline_key[0], inline_key[1], file_data)
        if inline is None:
            return None
        origins[env_name] = _origin_label(inline_origin, config_path)
        value = str(inline).strip()
        if not value:
            errors.append(f"{env_name}: is empty")
            return None
        return value

    agentmemory_secret = get_secret(
        "AGENTMEMORY_SECRET", ("agentmemory", "secret_file"), ("agentmemory", "secret")
    )
    llm_api_key = get_secret(
        "LLM_API_KEY", ("llm", "api_key_file"), ("llm", "api_key")
    )
    web_token = get_secret(
        "WEB_INGEST_WEB_TOKEN", ("web", "token_file"), ("web", "token")
    )

    if agentmemory_secret is None:
        errors.append(
            "AGENTMEMORY_SECRET: is required (or set AGENTMEMORY_SECRET_FILE)"
        )

    distill_mode = get_str("ingest", "distill_mode", DEFAULT_DISTILL_MODE).strip().lower()
    if distill_mode not in DISTILL_MODES:
        errors.append(
            f"WEB_INGEST_DISTILL_MODE: {distill_mode!r} must be one of "
            f"{', '.join(DISTILL_MODES)}"
        )
        distill_mode = DEFAULT_DISTILL_MODE

    chunk_chars = get_int("ingest", "chunk_chars", DEFAULT_CHUNK_CHARS)
    if chunk_chars <= 0:
        errors.append(f"WEB_INGEST_CHUNK_CHARS: {chunk_chars} must be > 0")

    # The LLM is only needed in llm mode. In chunk mode the article is split
    # locally, so a deployment with no LLM configured still works.
    llm_base_url = get_str("llm", "base_url", "")
    if not llm_base_url and require_llm and distill_mode == "llm":
        errors.append("LLM_BASE_URL: is required")
    llm_model = get_str("llm", "model", "")
    if not llm_model and require_llm and distill_mode == "llm":
        errors.append("LLM_MODEL: is required")
    if llm_api_key is None and require_llm and distill_mode == "llm":
        errors.append("LLM_API_KEY: is required (or set LLM_API_KEY_FILE)")

    feeds_value = get("ingest", "feeds", [])
    if isinstance(feeds_value, str):
        feeds = [part.strip() for part in feeds_value.split(",") if part.strip()]
    elif isinstance(feeds_value, list):
        feeds = [str(part).strip() for part in feeds_value if str(part).strip()]
    else:
        errors.append("WEB_INGEST_FEEDS: must be a comma-separated string or a list")
        feeds = []

    dedup_threshold = get_float("ingest", "dedup_threshold", DEFAULT_DEDUP_THRESHOLD)
    if not 0.0 <= dedup_threshold <= 1.0:
        errors.append(
            f"WEB_INGEST_DEDUP_THRESHOLD: {dedup_threshold} is outside [0, 1]"
        )

    min_points = get_int("ingest", "min_points", DEFAULT_MIN_POINTS)
    max_points = get_int("ingest", "max_points", DEFAULT_MAX_POINTS)
    if min_points < 0:
        errors.append(f"WEB_INGEST_MIN_POINTS: {min_points} must be >= 0")
    if max_points < min_points:
        errors.append(
            f"WEB_INGEST_MAX_POINTS: {max_points} must be "
            f">= WEB_INGEST_MIN_POINTS ({min_points})"
        )

    min_text_chars = get_int("ingest", "min_text_chars", DEFAULT_MIN_TEXT_CHARS)
    if min_text_chars < 0:
        errors.append(f"WEB_INGEST_MIN_TEXT_CHARS: {min_text_chars} must be >= 0")

    max_html_bytes = get_int("ingest", "max_html_bytes", DEFAULT_MAX_HTML_BYTES)
    if max_html_bytes <= 0:
        errors.append(f"WEB_INGEST_MAX_HTML_BYTES: {max_html_bytes} must be > 0")

    fetch_timeout = get_int("ingest", "fetch_timeout", DEFAULT_FETCH_TIMEOUT)
    if fetch_timeout <= 0:
        errors.append(f"WEB_INGEST_FETCH_TIMEOUT: {fetch_timeout} must be > 0")

    llm_timeout = get_int("llm", "timeout", DEFAULT_LLM_TIMEOUT)
    if llm_timeout <= 0:
        errors.append(f"LLM_TIMEOUT: {llm_timeout} must be > 0")

    llm_reasoning_split = get_bool("llm", "reasoning_split", DEFAULT_LLM_REASONING_SPLIT)

    max_write_attempts = get_int(
        "ingest", "max_write_attempts", DEFAULT_MAX_WRITE_ATTEMPTS
    )
    if max_write_attempts <= 0:
        errors.append(f"WEB_INGEST_MAX_WRITE_ATTEMPTS: {max_write_attempts} must be > 0")

    max_feed_failures = get_int("ingest", "max_feed_failures", DEFAULT_MAX_FEED_FAILURES)
    if max_feed_failures <= 0:
        errors.append(f"WEB_INGEST_MAX_FEED_FAILURES: {max_feed_failures} must be > 0")

    max_articles_per_cycle = get_int(
        "ingest", "max_articles_per_cycle", DEFAULT_MAX_ARTICLES_PER_CYCLE
    )
    if max_articles_per_cycle <= 0:
        errors.append(
            f"WEB_INGEST_MAX_ARTICLES_PER_CYCLE: {max_articles_per_cycle} must be > 0"
        )

    feed_poll_interval = get_int(
        "ingest", "feed_poll_interval", DEFAULT_FEED_POLL_INTERVAL
    )
    if feed_poll_interval <= 0:
        errors.append(f"WEB_INGEST_FEED_POLL_INTERVAL: {feed_poll_interval} must be > 0")

    state_dir = get_str("state", "dir", "") or _default_state_dir()
    state_db_raw = get("state", "db", None)
    state_db = str(state_db_raw) if state_db_raw is not None else None
    state_db_path = resolve_state_db_path(state_dir, state_db, _default_state_dir())

    web_host = get_str("web", "host", DEFAULT_WEB_HOST)
    web_port = get_int("web", "port", DEFAULT_WEB_PORT)
    if not 0 < web_port < 65536:
        errors.append(f"WEB_INGEST_WEB_PORT: {web_port} is not a valid port")

    agentmemory_url = get_str("agentmemory", "url", DEFAULT_AGENTMEMORY_URL)
    if not agentmemory_url.startswith(("http://", "https://")):
        errors.append(
            f"AGENTMEMORY_URL: {agentmemory_url!r} must start with http:// or https://"
        )

    log_level = get_str("logging", "level", DEFAULT_LOG_LEVEL).upper()

    if errors:
        raise ConfigError(
            "Invalid configuration:\n" + "\n".join(f"  - {message}" for message in errors)
        )

    return Settings(
        agentmemory_url=agentmemory_url.rstrip("/"),
        agentmemory_secret=agentmemory_secret,
        agentmemory_project=get_str("agentmemory", "project", DEFAULT_AGENTMEMORY_PROJECT),
        llm_base_url=llm_base_url,
        llm_api_key=llm_api_key or "",
        llm_model=llm_model,
        llm_timeout=llm_timeout,
        llm_reasoning_split=llm_reasoning_split,
        feeds=feeds,
        feed_poll_interval=feed_poll_interval,
        dedup_threshold=dedup_threshold,
        min_points=min_points,
        max_points=max_points,
        distill_mode=distill_mode,
        chunk_chars=chunk_chars,
        min_text_chars=min_text_chars,
        max_html_bytes=max_html_bytes,
        fetch_timeout=fetch_timeout,
        max_write_attempts=max_write_attempts,
        max_feed_failures=max_feed_failures,
        max_articles_per_cycle=max_articles_per_cycle,
        state_dir=state_dir,
        state_db=state_db_path,
        web_host=web_host,
        web_port=web_port,
        web_token=web_token,
        log_level=log_level,
        origins=origins,
    )
