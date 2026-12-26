import os

import pytest

from agentmemory_web_ingest.config import (
    ConfigError,
    load_settings,
    resolve_state_db_path,
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """Every test starts from an environment with none of our variables set."""
    for key in list(os.environ):
        if key.startswith(("WEB_INGEST_", "AGENTMEMORY_", "LLM_")) or key == "LOG_LEVEL":
            monkeypatch.delenv(key, raising=False)


def write_config(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_defaults_apply_when_nothing_is_set(monkeypatch):
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")

    settings = load_settings()

    assert settings.agentmemory_url == "http://127.0.0.1:3111"
    assert settings.agentmemory_project == "web-knowledge"
    assert settings.dedup_threshold == 0.7
    assert settings.min_points == 2
    assert settings.max_points == 5
    assert settings.feed_poll_interval == 1800
    assert settings.state_dir.endswith(".agentmemory-web-ingest")
    assert settings.web_host == "127.0.0.1"
    assert settings.web_port == 8787
    assert settings.log_level == "INFO"


def test_environment_overrides_file(tmp_path, monkeypatch):
    path = write_config(
        tmp_path,
        """
[agentmemory]
url = "http://from-file:3111"

[ingest]
dedup_threshold = 0.5
""",
    )
    monkeypatch.setenv("WEB_INGEST_CONFIG", path)
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")
    monkeypatch.setenv("WEB_INGEST_DEDUP_THRESHOLD", "0.9")

    settings = load_settings()

    assert settings.dedup_threshold == 0.9
    assert settings.agentmemory_url == "http://from-file:3111"


def test_file_overrides_default(tmp_path, monkeypatch):
    path = write_config(
        tmp_path,
        """
[ingest]
dedup_threshold = 0.5
max_points = 4
""",
    )
    monkeypatch.setenv("WEB_INGEST_CONFIG", path)
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")

    settings = load_settings()

    assert settings.dedup_threshold == 0.5
    assert settings.max_points == 4


def test_unknown_section_is_rejected(tmp_path, monkeypatch):
    path = write_config(tmp_path, "\n[nosuchsection]\nvalue = 1\n")
    monkeypatch.setenv("WEB_INGEST_CONFIG", path)

    with pytest.raises(ConfigError, match="nosuchsection"):
        load_settings()


def test_unknown_key_is_rejected(tmp_path, monkeypatch):
    path = write_config(tmp_path, "\n[ingest]\ndedup_treshold = 0.5\n")
    monkeypatch.setenv("WEB_INGEST_CONFIG", path)

    with pytest.raises(ConfigError, match="dedup_treshold"):
        load_settings()


def test_plaintext_secret_in_file_is_accepted(tmp_path, monkeypatch):
    """The file may carry the secret inline, for a local deployment."""
    path = write_config(tmp_path, '\n[llm]\napi_key = "sk-plaintext"\n')
    monkeypatch.setenv("WEB_INGEST_CONFIG", path)
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_MODEL", "m")

    settings = load_settings()

    assert settings.llm_api_key == "sk-plaintext"


def test_web_token_in_file_is_accepted(tmp_path, monkeypatch):
    path = write_config(tmp_path, '\n[web]\ntoken = "plain"\n')
    monkeypatch.setenv("WEB_INGEST_CONFIG", path)
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")

    settings = load_settings()

    assert settings.web_token == "plain"


def test_agentmemory_secret_in_file_is_accepted(tmp_path, monkeypatch):
    path = write_config(tmp_path, '\n[agentmemory]\nsecret = "from-file"\n')
    monkeypatch.setenv("WEB_INGEST_CONFIG", path)
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")

    settings = load_settings()

    assert settings.agentmemory_secret == "from-file"


def test_environment_overrides_the_inline_secret_in_file(tmp_path, monkeypatch):
    """The environment still wins over a value in the file."""
    path = write_config(tmp_path, '\n[llm]\napi_key = "from-file"\n')
    monkeypatch.setenv("WEB_INGEST_CONFIG", path)
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "from-env")
    monkeypatch.setenv("LLM_MODEL", "m")

    settings = load_settings()

    assert settings.llm_api_key == "from-env"


def test_the_secret_file_still_wins_over_everything(tmp_path, monkeypatch):
    """The file form keeps its precedence: file > environment > inline."""
    secret_file = tmp_path / "secret"
    secret_file.write_text("from-secret-file", encoding="utf-8")
    path = write_config(
        tmp_path,
        f'\n[agentmemory]\nsecret = "from-config"\nsecret_file = "{secret_file.as_posix()}"\n',
    )
    monkeypatch.setenv("WEB_INGEST_CONFIG", path)
    monkeypatch.setenv("AGENTMEMORY_SECRET", "from-env")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")

    settings = load_settings()

    assert settings.agentmemory_secret == "from-secret-file"


def test_secret_file_supplies_the_secret(tmp_path, monkeypatch):
    secret_file = tmp_path / "secret"
    secret_file.write_text("  my-secret\n", encoding="utf-8")
    monkeypatch.setenv("AGENTMEMORY_SECRET_FILE", str(secret_file))
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")

    settings = load_settings()

    assert settings.agentmemory_secret == "my-secret"


def test_secret_file_beats_environment(monkeypatch, tmp_path):
    secret_file = tmp_path / "secret"
    secret_file.write_text("from-file", encoding="utf-8")
    monkeypatch.setenv("AGENTMEMORY_SECRET", "from-env")
    monkeypatch.setenv("AGENTMEMORY_SECRET_FILE", str(secret_file))
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")

    settings = load_settings()

    assert settings.agentmemory_secret == "from-file"


def test_empty_secret_file_is_an_error(monkeypatch, tmp_path):
    secret_file = tmp_path / "secret"
    secret_file.write_text("", encoding="utf-8")
    monkeypatch.setenv("AGENTMEMORY_SECRET_FILE", str(secret_file))
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")

    with pytest.raises(ConfigError, match="empty"):
        load_settings()


def test_missing_agentmemory_secret_is_an_error(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")

    with pytest.raises(ConfigError, match="AGENTMEMORY_SECRET"):
        load_settings()


def test_reasoning_split_is_on_by_default(monkeypatch):
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")

    settings = load_settings()

    assert settings.llm_reasoning_split is True


def test_reasoning_split_can_be_turned_off_by_environment(monkeypatch):
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")
    monkeypatch.setenv("LLM_REASONING_SPLIT", "false")

    settings = load_settings()

    assert settings.llm_reasoning_split is False


def test_reasoning_split_can_be_set_in_the_file(tmp_path, monkeypatch):
    path = write_config(tmp_path, "\n[llm]\nreasoning_split = false\n")
    monkeypatch.setenv("WEB_INGEST_CONFIG", path)
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")

    settings = load_settings()

    assert settings.llm_reasoning_split is False


def test_a_non_boolean_reasoning_split_is_rejected(monkeypatch):
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")
    monkeypatch.setenv("LLM_REASONING_SPLIT", "maybe")

    with pytest.raises(ConfigError, match="REASONING_SPLIT"):
        load_settings()


def test_missing_llm_settings_are_reported_together(monkeypatch):
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("WEB_INGEST_DISTILL_MODE", "llm")

    with pytest.raises(ConfigError) as excinfo:
        load_settings()

    message = str(excinfo.value)
    assert "LLM_BASE_URL" in message
    assert "LLM_API_KEY" in message
    assert "LLM_MODEL" in message


def test_chunk_mode_is_the_default(monkeypatch):
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")

    settings = load_settings()

    assert settings.distill_mode == "chunk"
    assert settings.chunk_chars == 1200


def test_chunk_mode_does_not_require_llm_settings(monkeypatch):
    """Chunk mode splits locally, so a deployment with no LLM still runs."""
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")

    settings = load_settings()

    assert settings.llm_base_url == ""
    assert settings.llm_model == ""


def test_distill_mode_can_be_set_by_environment(monkeypatch):
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")
    monkeypatch.setenv("WEB_INGEST_DISTILL_MODE", "llm")

    assert load_settings().distill_mode == "llm"


def test_distill_mode_can_be_set_in_the_file(tmp_path, monkeypatch):
    path = write_config(
        tmp_path,
        """
[ingest]
distill_mode = "llm"
chunk_chars = 800
""",
    )
    monkeypatch.setenv("WEB_INGEST_CONFIG", path)
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")

    settings = load_settings()

    assert settings.distill_mode == "llm"
    assert settings.chunk_chars == 800


def test_an_unknown_distill_mode_is_rejected(monkeypatch):
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("WEB_INGEST_DISTILL_MODE", "summary")

    with pytest.raises(ConfigError, match="DISTILL_MODE"):
        load_settings()


def test_a_non_positive_chunk_chars_is_rejected(monkeypatch):
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("WEB_INGEST_CHUNK_CHARS", "0")

    with pytest.raises(ConfigError, match="CHUNK_CHARS"):
        load_settings()


def test_dedup_threshold_out_of_range_is_rejected(monkeypatch):
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")
    monkeypatch.setenv("WEB_INGEST_DEDUP_THRESHOLD", "1.5")

    with pytest.raises(ConfigError, match="DEDUP_THRESHOLD"):
        load_settings()


def test_max_points_below_min_points_is_rejected(monkeypatch):
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")
    monkeypatch.setenv("WEB_INGEST_MIN_POINTS", "5")
    monkeypatch.setenv("WEB_INGEST_MAX_POINTS", "2")

    with pytest.raises(ConfigError, match="MAX_POINTS"):
        load_settings()


def test_empty_feed_list_is_not_an_error(monkeypatch):
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")

    settings = load_settings()

    assert settings.feeds == []


def test_feed_elements_split_on_comma(monkeypatch):
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")
    monkeypatch.setenv(
        "WEB_INGEST_FEEDS", "https://a.example.com/f.xml,https://b.example.com/f.xml"
    )

    settings = load_settings()

    assert settings.feeds == [
        "https://a.example.com/f.xml",
        "https://b.example.com/f.xml",
    ]


def test_absolute_state_db_overrides_state_dir(monkeypatch):
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")
    monkeypatch.setenv("WEB_INGEST_STATE_DIR", "/var/lib/x")
    monkeypatch.setenv("WEB_INGEST_STATE_DB", "/somewhere/else/state.db")

    assert (
        resolve_state_db_path(
            state_dir="/var/lib/x",
            state_db="/somewhere/else/state.db",
            default_dir="/home/u/.agentmemory-web-ingest",
        )
        == "/somewhere/else/state.db"
    )


def test_relative_state_db_resolves_inside_state_dir():
    assert (
        resolve_state_db_path(
            state_dir="/var/lib/x",
            state_db="custom.db",
            default_dir="/home/u/.agentmemory-web-ingest",
        )
        == "/var/lib/x/custom.db"
    )


def test_unset_state_db_defaults_to_state_db_in_dir():
    assert (
        resolve_state_db_path(
            state_dir="/var/lib/x",
            state_db=None,
            default_dir="/home/u/.agentmemory-web-ingest",
        )
        == "/var/lib/x/state.db"
    )


def test_relative_state_db_with_no_dir_uses_default_dir():
    assert (
        resolve_state_db_path(
            state_dir=None,
            state_db="custom.db",
            default_dir="/home/u/.agentmemory-web-ingest",
        )
        == "/home/u/.agentmemory-web-ingest/custom.db"
    )
