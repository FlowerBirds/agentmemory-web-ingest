import inspect
import time

import pytest

from agentmemory_web_ingest.auth import (
    LoginLimiter,
    SessionStore,
    check_token,
    generate_token,
)


def test_the_correct_token_is_accepted():
    assert check_token("secret", "secret") is True


def test_an_incorrect_token_is_rejected():
    assert check_token("secret", "wrong") is False


def test_an_empty_expected_token_rejects_everything():
    assert check_token("", "") is False
    assert check_token("", "anything") is False


def test_comparison_is_constant_time():
    """The comparison must not short-circuit on the first differing byte."""
    source = inspect.getsource(check_token)

    assert "compare_digest" in source
    assert "==" not in source.replace("is None", "").replace("!=", "")


def test_a_generated_token_is_32_bytes_of_hex():
    token = generate_token()

    assert len(token) == 64
    int(token, 16)  # valid hex


def test_generated_tokens_differ():
    assert generate_token() != generate_token()


def test_a_session_is_created_and_found():
    store = SessionStore(ttl_seconds=60)

    session_id = store.create()
    assert store.get(session_id) is not None


def test_an_unknown_session_is_not_found():
    store = SessionStore(ttl_seconds=60)

    assert store.get("nope") is None


def test_a_missing_session_id_is_not_found():
    store = SessionStore(ttl_seconds=60)

    assert store.get(None) is None
    assert store.get("") is None


def test_an_expired_session_is_not_found():
    store = SessionStore(ttl_seconds=60)

    session_id = store.create()
    store.ttl_seconds = 0.01
    time.sleep(0.05)

    assert store.get(session_id) is None


def test_activity_slides_the_expiry_forward():
    store = SessionStore(ttl_seconds=60)
    session_id = store.create()

    first = store.get(session_id)
    time.sleep(0.05)
    second = store.get(session_id)

    assert second is not None
    assert second >= first


def test_invalidating_a_session():
    store = SessionStore(ttl_seconds=60)
    session_id = store.create()

    store.invalidate(session_id)

    assert store.get(session_id) is None


def test_the_login_rate_limit_grows_with_failures():
    limiter = LoginLimiter(threshold=3, base_delay=0.01)

    assert limiter.delay_for("1.2.3.4") == 0.0
    limiter.record_failure("1.2.3.4")
    assert limiter.delay_for("1.2.3.4") == 0.0
    limiter.record_failure("1.2.3.4")
    limiter.record_failure("1.2.3.4")

    assert limiter.delay_for("1.2.3.4") > 0.0
    assert limiter.delay_for("5.6.7.8") == 0.0


def test_a_successful_login_clears_the_failures():
    limiter = LoginLimiter(threshold=3, base_delay=0.01)

    limiter.record_failure("1.2.3.4")
    limiter.record_success("1.2.3.4")

    assert limiter.delay_for("1.2.3.4") == 0.0


def test_the_delay_grows_with_each_further_failure():
    limiter = LoginLimiter(threshold=1, base_delay=0.01)

    limiter.record_failure("1.2.3.4")
    first = limiter.delay_for("1.2.3.4")
    limiter.record_failure("1.2.3.4")
    second = limiter.delay_for("1.2.3.4")

    assert second > first
