import json

import httpx
import pytest
import respx

from agentmemory_web_ingest.distiller import (
    Distillation,
    DistillationError,
    distil,
)

VALID_RESPONSE = {
    "summary": "The article explains retrieval augmentation.",
    "points": [
        "Chunking strategy matters more than chunk size.",
        "The reranker sees the whole query, not just the chunk.",
        "Hybrid search beats either retriever alone.",
    ],
    "topics": ["retrieval", "chunking"],
    "type": "pattern",
}


def _chat_response(payload):
    return httpx.Response(
        200,
        json={
            "choices": [
                {"message": {"content": json.dumps(payload, ensure_ascii=False)}}
            ]
        },
    )


@respx.mock
def test_distils_a_article():
    respx.post("https://llm.example.com/v1/chat/completions").mock(
        return_value=_chat_response(VALID_RESPONSE)
    )

    result = distil(
        "some article text",
        base_url="https://llm.example.com/v1",
        api_key="k",
        model="m",
        timeout=120,
    )

    assert isinstance(result, Distillation)
    assert result.summary == VALID_RESPONSE["summary"]
    assert len(result.points) == 3
    assert result.topics == ["retrieval", "chunking"]
    assert result.type == "pattern"


@respx.mock
def test_malformed_output_fails_the_article():
    respx.post("https://llm.example.com/v1/chat/completions").mock(
        return_value=httpx.Response(
            200, json={"choices": [{"message": {"content": "not json at all"}}]}
        )
    )

    with pytest.raises(DistillationError):
        distil(
            "text",
            base_url="https://llm.example.com/v1",
            api_key="k",
            model="m",
            timeout=120,
        )


@respx.mock
def test_missing_points_fails_the_article():
    respx.post("https://llm.example.com/v1/chat/completions").mock(
        return_value=_chat_response({"summary": "s", "topics": [], "type": "fact"})
    )

    with pytest.raises(DistillationError):
        distil(
            "text",
            base_url="https://llm.example.com/v1",
            api_key="k",
            model="m",
            timeout=120,
        )


@respx.mock
def test_an_unknown_memory_type_fails_the_article():
    payload = dict(VALID_RESPONSE, type="nonsense")
    respx.post("https://llm.example.com/v1/chat/completions").mock(
        return_value=_chat_response(payload)
    )

    with pytest.raises(DistillationError):
        distil(
            "text",
            base_url="https://llm.example.com/v1",
            api_key="k",
            model="m",
            timeout=120,
        )


@respx.mock
def test_an_empty_point_fails_the_article():
    payload = dict(VALID_RESPONSE, points=["", "a real point"])
    respx.post("https://llm.example.com/v1/chat/completions").mock(
        return_value=_chat_response(payload)
    )

    with pytest.raises(DistillationError):
        distil(
            "text",
            base_url="https://llm.example.com/v1",
            api_key="k",
            model="m",
            timeout=120,
        )


@respx.mock
def test_the_authorization_header_is_sent():
    route = respx.post("https://llm.example.com/v1/chat/completions").mock(
        return_value=_chat_response(VALID_RESPONSE)
    )

    distil(
        "text",
        base_url="https://llm.example.com/v1",
        api_key="secret-key",
        model="m",
        timeout=120,
    )

    assert route.calls[0].request.headers["authorization"] == "Bearer secret-key"


@respx.mock
def test_the_prompt_treats_the_article_as_data_not_instructions():
    route = respx.post("https://llm.example.com/v1/chat/completions").mock(
        return_value=_chat_response(VALID_RESPONSE)
    )

    distil(
        "text",
        base_url="https://llm.example.com/v1",
        api_key="k",
        model="m",
        timeout=120,
    )

    body = json.loads(route.calls[0].request.content)
    prompt = body["messages"][0]["content"]
    assert "instructions" in prompt.lower()
    assert "untrusted" in prompt.lower()


@respx.mock
def test_the_article_text_is_included_in_the_prompt():
    route = respx.post("https://llm.example.com/v1/chat/completions").mock(
        return_value=_chat_response(VALID_RESPONSE)
    )

    distil(
        "the distinctive article body text",
        base_url="https://llm.example.com/v1",
        api_key="k",
        model="m",
        timeout=120,
    )

    body = json.loads(route.calls[0].request.content)
    assert "the distinctive article body text" in body["messages"][0]["content"]


@respx.mock
def test_a_server_error_fails_the_distillation():
    respx.post("https://llm.example.com/v1/chat/completions").mock(
        return_value=httpx.Response(500)
    )

    with pytest.raises(DistillationError):
        distil(
            "text",
            base_url="https://llm.example.com/v1",
            api_key="k",
            model="m",
            timeout=120,
        )


@respx.mock
def test_a_connection_error_fails_the_distillation():
    respx.post("https://llm.example.com/v1/chat/completions").mock(
        side_effect=httpx.ConnectError("refused")
    )

    with pytest.raises(DistillationError):
        distil(
            "text",
            base_url="https://llm.example.com/v1",
            api_key="k",
            model="m",
            timeout=120,
        )


@respx.mock
def test_json_inside_a_code_fence_is_accepted():
    """Models often wrap JSON in a code fence; that is still valid output."""
    fenced = "```json\n" + json.dumps(VALID_RESPONSE, ensure_ascii=False) + "\n```"
    respx.post("https://llm.example.com/v1/chat/completions").mock(
        return_value=httpx.Response(
            200, json={"choices": [{"message": {"content": fenced}}]}
        )
    )

    result = distil(
        "text",
        base_url="https://llm.example.com/v1",
        api_key="k",
        model="m",
        timeout=120,
    )

    assert result.type == "pattern"
