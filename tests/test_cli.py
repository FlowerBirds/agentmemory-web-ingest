import pytest

from agentmemory_web_ingest.cli import main


@pytest.fixture
def configured_env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")
    monkeypatch.setenv("WEB_INGEST_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("WEB_INGEST_WEB_TOKEN", "web-token")
    return tmp_path


def test_config_prints_the_resolved_settings(configured_env, capsys):
    exit_code = main(["config"])

    assert exit_code == 0
    output = capsys.readouterr().out
    assert "AGENTMEMORY_URL" in output


def test_config_redacts_the_secrets(configured_env, capsys):
    main(["config"])

    output = capsys.readouterr().out
    assert "web-token" not in output
    assert "<redacted>" in output


def test_config_shows_the_origin_of_each_value(configured_env, capsys):
    main(["config"])

    output = capsys.readouterr().out
    assert "environment" in output
    assert "default" in output


def test_config_reports_the_file_as_the_origin(monkeypatch, tmp_path, capsys):
    """A value that came from the TOML file is reported as such."""
    config = tmp_path / "config.toml"
    config.write_text(
        '\n[ingest]\ndedup_threshold = 0.5\n', encoding="utf-8"
    )
    monkeypatch.setenv("WEB_INGEST_CONFIG", str(config))
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")
    monkeypatch.setenv("WEB_INGEST_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("WEB_INGEST_WEB_TOKEN", "web-token")

    main(["config"])

    output = capsys.readouterr().out
    assert "file:" in output


def test_config_redacts_a_secret_that_came_from_the_file(monkeypatch, tmp_path, capsys):
    """An inline secret is a secret: it is not printed."""
    config = tmp_path / "config.toml"
    config.write_text('\n[llm]\napi_key = "sk-plaintext"\n', encoding="utf-8")
    monkeypatch.setenv("WEB_INGEST_CONFIG", str(config))
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.example.com/v1")
    monkeypatch.setenv("LLM_MODEL", "m")
    monkeypatch.setenv("WEB_INGEST_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("WEB_INGEST_WEB_TOKEN", "web-token")

    main(["config"])

    output = capsys.readouterr().out
    assert "sk-plaintext" not in output
    assert "<redacted>" in output


def test_feeds_add_then_list(configured_env, capsys):
    main(["feeds", "add", "https://example.com/f.xml"])
    main(["feeds", "list"])

    output = capsys.readouterr().out
    assert "https://example.com/f.xml" in output


def test_feeds_remove(configured_env, capsys):
    main(["feeds", "add", "https://example.com/f.xml"])
    main(["feeds", "remove", "https://example.com/f.xml"])
    capsys.readouterr()

    main(["feeds", "list"])

    listing = capsys.readouterr().out
    assert "https://example.com/f.xml" not in listing


def test_status_prints_the_counts(configured_env, capsys):
    main(["status"])

    output = capsys.readouterr().out
    assert "articles" in output.lower()


def test_healthcheck_fails_when_agentmemory_is_unreachable(configured_env, monkeypatch):
    monkeypatch.setenv("AGENTMEMORY_URL", "http://127.0.0.1:1")

    exit_code = main(["healthcheck"])

    assert exit_code == 1


def test_healthcheck_does_not_require_the_llm_settings(monkeypatch, capsys):
    """The check reports on agentmemory; an LLM key is irrelevant to it."""
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("AGENTMEMORY_URL", "http://127.0.0.1:1")

    exit_code = main(["healthcheck"])

    # It fails because agentmemory is unreachable, not because the LLM key is
    # missing.
    assert exit_code == 1
    assert "LLM" not in capsys.readouterr().err


def test_an_invalid_configuration_exits_non_zero(monkeypatch, capsys):
    monkeypatch.setenv("AGENTMEMORY_SECRET", "s")
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")
    monkeypatch.setenv("WEB_INGEST_DEDUP_THRESHOLD", "5")

    exit_code = main(["config"])

    assert exit_code == 2


def test_a_missing_secret_exits_non_zero(monkeypatch, capsys):
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")

    exit_code = main(["config"])

    assert exit_code == 2
    assert "AGENTMEMORY_SECRET" in capsys.readouterr().err


def test_the_version_flag_works(capsys):
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])

    assert excinfo.value.code == 0
    assert "0.1.0" in capsys.readouterr().out
