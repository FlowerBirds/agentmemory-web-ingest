import json
import logging

import httpx
import pytest
import respx

from agentmemory_web_ingest.writer import (
    TransientWriteError,
    WriteError,
    WriteResult,
    write_memory,
)

ENDPOINT = "http://127.0.0.1:3111/agentmemory/mcp"


def _tool_response(memory_id="mem_123", success=True, similar_to=None):
    inner = {"success": success, "memory": {"id": memory_id}}
    if similar_to:
        inner["similarTo"] = similar_to
    return httpx.Response(
        200,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "result": {"content": [{"type": "text", "text": json.dumps(inner)}]},
        },
    )


@respx.mock
def test_writes_a_memory():
    route = respx.post(ENDPOINT).mock(return_value=_tool_response())

    result = write_memory(
        base_url="http://127.0.0.1:3111",
        secret="s",
        project="web-knowledge",
        content="[web slug summary] The text.",
        memory_type="fact",
        concepts=["topic", "kind:summary"],
        timeout=30,
    )

    assert isinstance(result, WriteResult)
    assert result.memory_id == "mem_123"

    body = json.loads(route.calls[0].request.content)
    assert body["jsonrpc"] == "2.0"
    assert body["method"] == "tools/call"
    assert body["params"]["name"] == "add_memory"
    arguments = body["params"]["arguments"]
    assert arguments["content"] == "[web slug summary] The text."
    assert arguments["type"] == "fact"
    assert arguments["project"] == "web-knowledge"


@respx.mock
def test_the_concepts_are_sent_as_a_comma_separated_string():
    route = respx.post(ENDPOINT).mock(return_value=_tool_response())

    write_memory(
        base_url="http://127.0.0.1:3111",
        secret="s",
        project="web-knowledge",
        content="text",
        memory_type="fact",
        concepts=["topic", "kind:summary"],
        timeout=30,
    )

    body = json.loads(route.calls[0].request.content)
    assert body["params"]["arguments"]["concepts"] == "topic,kind:summary"


@respx.mock
def test_the_bearer_token_is_sent():
    route = respx.post(ENDPOINT).mock(return_value=_tool_response())

    write_memory(
        base_url="http://127.0.0.1:3111",
        secret="test-token-value",
        project="web-knowledge",
        content="text",
        memory_type="fact",
        concepts=[],
        timeout=30,
    )

    assert route.calls[0].request.headers["authorization"] == "Bearer test-token-value"


@respx.mock
def test_similar_to_is_reported():
    respx.post(ENDPOINT).mock(
        return_value=_tool_response(similar_to="mem_other")
    )

    result = write_memory(
        base_url="http://127.0.0.1:3111",
        secret="s",
        project="web-knowledge",
        content="text",
        memory_type="fact",
        concepts=[],
        timeout=30,
    )

    assert result.similar_to == "mem_other"


@respx.mock
def test_success_false_is_a_write_error():
    respx.post(ENDPOINT).mock(return_value=_tool_response(success=False))

    with pytest.raises(WriteError):
        write_memory(
            base_url="http://127.0.0.1:3111",
            secret="s",
            project="web-knowledge",
            content="text",
            memory_type="fact",
            concepts=[],
            timeout=30,
        )


@respx.mock
def test_a_tool_level_error_is_not_retried():
    respx.post(ENDPOINT).mock(
        return_value=httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "result": {
                    "isError": True,
                    "content": [{"type": "text", "text": "bad args"}],
                },
            },
        )
    )

    with pytest.raises(WriteError):
        write_memory(
            base_url="http://127.0.0.1:3111",
            secret="s",
            project="web-knowledge",
            content="text",
            memory_type="fact",
            concepts=[],
            timeout=30,
        )


@respx.mock
def test_an_unauthorised_response_is_a_write_error():
    respx.post(ENDPOINT).mock(return_value=httpx.Response(401))

    with pytest.raises(WriteError, match="401"):
        write_memory(
            base_url="http://127.0.0.1:3111",
            secret="s",
            project="web-knowledge",
            content="text",
            memory_type="fact",
            concepts=[],
            timeout=30,
        )


@respx.mock
def test_a_client_error_is_a_permanent_failure():
    respx.post(ENDPOINT).mock(return_value=httpx.Response(400))

    with pytest.raises(WriteError) as excinfo:
        write_memory(
            base_url="http://127.0.0.1:3111",
            secret="s",
            project="web-knowledge",
            content="text",
            memory_type="fact",
            concepts=[],
            timeout=30,
        )

    assert not isinstance(excinfo.value, TransientWriteError)


@respx.mock
def test_a_server_error_is_transient():
    respx.post(ENDPOINT).mock(return_value=httpx.Response(503))

    with pytest.raises(TransientWriteError):
        write_memory(
            base_url="http://127.0.0.1:3111",
            secret="s",
            project="web-knowledge",
            content="text",
            memory_type="fact",
            concepts=[],
            timeout=30,
        )


@respx.mock
def test_a_connection_error_is_transient():
    respx.post(ENDPOINT).mock(side_effect=httpx.ConnectError("refused"))

    with pytest.raises(TransientWriteError):
        write_memory(
            base_url="http://127.0.0.1:3111",
            secret="s",
            project="web-knowledge",
            content="text",
            memory_type="fact",
            concepts=[],
            timeout=30,
        )


@respx.mock
def test_the_http_error_is_logged_with_the_status_and_the_body(caplog):
    """The write failure has to be visible in the log, not only in the reply."""
    respx.post(ENDPOINT).mock(return_value=httpx.Response(502, text="Bad Gateway"))

    with caplog.at_level(logging.ERROR):
        with pytest.raises(TransientWriteError):
            write_memory(
                base_url="http://127.0.0.1:3111",
                secret="s",
                project="web-knowledge",
                content="text",
                memory_type="fact",
                concepts=[],
                timeout=30,
            )

    messages = " ".join(record.getMessage() for record in caplog.records)
    assert "502" in messages
    assert "Bad Gateway" in messages
    assert ENDPOINT in messages


@respx.mock
def test_the_secret_is_never_logged(caplog):
    """The log is operator-visible, so it must not carry the credential."""
    respx.post(ENDPOINT).mock(return_value=httpx.Response(502, text="Bad Gateway"))

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(TransientWriteError):
            write_memory(
                base_url="http://127.0.0.1:3111",
                secret="the-secret-value",
                project="web-knowledge",
                content="text",
                memory_type="fact",
                concepts=[],
                timeout=30,
            )

    messages = " ".join(record.getMessage() for record in caplog.records)
    assert "the-secret-value" not in messages


@respx.mock
def test_a_connection_failure_is_logged(caplog):
    respx.post(ENDPOINT).mock(side_effect=httpx.ConnectError("refused"))

    with caplog.at_level(logging.ERROR):
        with pytest.raises(TransientWriteError):
            write_memory(
                base_url="http://127.0.0.1:3111",
                secret="s",
                project="web-knowledge",
                content="text",
                memory_type="fact",
                concepts=[],
                timeout=30,
            )

    messages = " ".join(record.getMessage() for record in caplog.records)
    assert "refused" in messages.lower() or "unreachable" in messages.lower()


@respx.mock
def test_a_response_without_a_memory_id_is_a_write_error():
    respx.post(ENDPOINT).mock(
        return_value=httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "result": {"content": [{"type": "text", "text": json.dumps({"success": True})}]},
            },
        )
    )

    with pytest.raises(WriteError):
        write_memory(
            base_url="http://127.0.0.1:3111",
            secret="s",
            project="web-knowledge",
            content="text",
            memory_type="fact",
            concepts=[],
            timeout=30,
        )


@respx.mock
def test_a_trailing_slash_in_the_base_url_is_tolerated():
    route = respx.post(ENDPOINT).mock(return_value=_tool_response())

    write_memory(
        base_url="http://127.0.0.1:3111/",
        secret="s",
        project="web-knowledge",
        content="text",
        memory_type="fact",
        concepts=[],
        timeout=30,
    )

    assert route.called
