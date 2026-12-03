import json
import logging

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
def test_the_prompt_asks_for_code_to_be_preserved():
    """A point must carry the technical substance, not just the prose."""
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

    prompt = json.loads(route.calls[0].request.content)["messages"][0]["content"]
    lowered = prompt.lower()
    assert "code" in lowered
    assert "api names" in lowered or "function names" in lowered
    assert "pitfall" in lowered


@respx.mock
def test_the_prompt_does_not_ask_the_points_to_drop_the_article_context():
    """The old wording told the model to leave out the surrounding article."""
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

    prompt = json.loads(route.calls[0].request.content)["messages"][0]["content"]
    assert "without the surrounding article" not in prompt.lower()


@respx.mock
def test_the_prompt_asks_for_the_technology_stack():
    """The concepts field is for the languages, frameworks and tools."""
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

    prompt = json.loads(route.calls[0].request.content)["messages"][0]["content"]
    lowered = prompt.lower()
    assert '"concepts"' in lowered
    assert "language" in lowered
    assert "framework" in lowered
    assert "middleware" in lowered


@respx.mock
def test_the_concepts_are_returned_separately_from_the_topics():
    """The technology stack is its own field, not a topic."""
    payload = dict(VALID_RESPONSE)
    payload["concepts"] = ["java", "spring-boot", "hibernate", "mysql", "nginx", "linux"]
    respx.post("https://llm.example.com/v1/chat/completions").mock(
        return_value=_chat_response(payload)
    )

    result = distil(
        "text",
        base_url="https://llm.example.com/v1",
        api_key="k",
        model="m",
        timeout=120,
    )

    assert result.concepts == ["java", "spring-boot", "hibernate", "mysql", "nginx", "linux"]
    assert result.topics == VALID_RESPONSE["topics"]


@respx.mock
def test_a_response_without_concepts_is_accepted():
    """A model that omits the field still produces a usable distillation."""
    respx.post("https://llm.example.com/v1/chat/completions").mock(
        return_value=_chat_response(VALID_RESPONSE)
    )

    result = distil(
        "text",
        base_url="https://llm.example.com/v1",
        api_key="k",
        model="m",
        timeout=120,
    )

    assert result.concepts == []


@respx.mock
def test_the_prompt_asks_for_few_long_points():
    """Few points, each substantial — not many thin ones."""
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

    prompt = json.loads(route.calls[0].request.content)["messages"][0]["content"]
    assert "2-5" in prompt
    assert "800-1500" in prompt


@respx.mock
def test_the_prompt_asks_for_the_articles_own_language():
    """A Chinese article must be summarised in Chinese.

    The corpus is read by the engineer who wrote the article. An English
    summary of a Chinese article has to be translated before it can be used,
    and the translation loses the precise wording that made the point worth
    keeping.
    """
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

    prompt = json.loads(route.calls[0].request.content)["messages"][0]["content"]
    lowered = prompt.lower()
    assert "language" in lowered
    assert "chinese" in lowered
    assert "english" in lowered


@respx.mock
def test_the_prompt_asks_whether_the_article_is_about_software():
    """The corpus is for coding agents, so irrelevant articles are dropped."""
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

    prompt = json.loads(route.calls[0].request.content)["messages"][0]["content"]
    lowered = prompt.lower()
    assert "relevant" in lowered
    assert "software" in lowered


@respx.mock
def test_an_irrelevant_article_produces_no_points():
    """A personal essay yields no points, and the caller can tell."""
    payload = {
        "relevant": False,
        "summary": "",
        "points": [],
        "topics": [],
        "concepts": [],
        "type": "fact",
    }
    respx.post("https://llm.example.com/v1/chat/completions").mock(
        return_value=_chat_response(payload)
    )

    result = distil(
        "My year in review",
        base_url="https://llm.example.com/v1",
        api_key="k",
        model="m",
        timeout=120,
    )

    assert result.relevant is False
    assert result.points == []


@respx.mock
def test_a_relevant_article_is_marked_relevant():
    payload = dict(VALID_RESPONSE)
    payload["relevant"] = True
    respx.post("https://llm.example.com/v1/chat/completions").mock(
        return_value=_chat_response(payload)
    )

    result = distil(
        "text",
        base_url="https://llm.example.com/v1",
        api_key="k",
        model="m",
        timeout=120,
    )

    assert result.relevant is True


@respx.mock
def test_a_response_without_the_relevance_field_is_treated_as_relevant():
    """A model that does not report relevance still produced a distillation.

    Failing the article would throw away a good summary over a field the
    model simply did not fill in.
    """
    respx.post("https://llm.example.com/v1/chat/completions").mock(
        return_value=_chat_response(VALID_RESPONSE)
    )

    result = distil(
        "text",
        base_url="https://llm.example.com/v1",
        api_key="k",
        model="m",
        timeout=120,
    )

    assert result.relevant is True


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
def test_the_http_error_is_logged_with_the_status_and_the_body(caplog):
    """A failure the operator cannot see is a failure they cannot act on."""
    respx.post("https://llm.example.com/v1/chat/completions").mock(
        return_value=httpx.Response(502, text="Bad Gateway")
    )

    with caplog.at_level(logging.ERROR):
        with pytest.raises(DistillationError):
            distil(
                "text",
                base_url="https://llm.example.com/v1",
                api_key="k",
                model="m",
                timeout=120,
            )

    messages = " ".join(record.getMessage() for record in caplog.records)
    assert "502" in messages
    assert "Bad Gateway" in messages


@respx.mock
def test_the_endpoint_and_the_model_are_logged_on_failure(caplog):
    """Which endpoint failed, and with which model."""
    respx.post("https://llm.example.com/v1/chat/completions").mock(
        return_value=httpx.Response(502, text="Bad Gateway")
    )

    with caplog.at_level(logging.ERROR):
        with pytest.raises(DistillationError):
            distil(
                "text",
                base_url="https://llm.example.com/v1",
                api_key="k",
                model="the-model",
                timeout=120,
            )

    messages = " ".join(record.getMessage() for record in caplog.records)
    assert "https://llm.example.com/v1/chat/completions" in messages
    assert "the-model" in messages


@respx.mock
def test_a_connection_failure_is_logged(caplog):
    respx.post("https://llm.example.com/v1/chat/completions").mock(
        side_effect=httpx.ConnectError("connection refused")
    )

    with caplog.at_level(logging.ERROR):
        with pytest.raises(DistillationError):
            distil(
                "text",
                base_url="https://llm.example.com/v1",
                api_key="k",
                model="m",
                timeout=120,
            )

    messages = " ".join(record.getMessage() for record in caplog.records)
    assert "refused" in messages.lower() or "unreachable" in messages.lower()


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


@respx.mock
def test_a_think_block_before_the_json_is_accepted():
    """Reasoning models emit a think block; the JSON still follows it."""
    raw = (
        "<think>We need summarise the article. The key points are...</think>\n\n"
        + json.dumps(VALID_RESPONSE, ensure_ascii=False)
    )
    respx.post("https://llm.example.com/v1/chat/completions").mock(
        return_value=httpx.Response(
            200, json={"choices": [{"message": {"content": raw}}]}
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
    assert result.summary == VALID_RESPONSE["summary"]


@respx.mock
def test_a_think_block_inside_a_code_fence_is_accepted():
    """The fence may wrap both the think block and the JSON."""
    raw = (
        "```json\n<think>reasoning</think>\n"
        + json.dumps(VALID_RESPONSE, ensure_ascii=False)
        + "\n```"
    )
    respx.post("https://llm.example.com/v1/chat/completions").mock(
        return_value=httpx.Response(
            200, json={"choices": [{"message": {"content": raw}}]}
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


@respx.mock
def test_reasoning_is_split_out_by_default():
    """The request asks the gateway to move the thinking out of the content."""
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

    assert route.calls.last.request.content is not None
    body = json.loads(route.calls.last.request.content)
    assert body["reasoning_split"] is True


@respx.mock
def test_the_reasoning_split_flag_can_be_turned_off():
    """A gateway that rejects the flag can be served without it."""
    route = respx.post("https://llm.example.com/v1/chat/completions").mock(
        return_value=_chat_response(VALID_RESPONSE)
    )

    distil(
        "text",
        base_url="https://llm.example.com/v1",
        api_key="k",
        model="m",
        timeout=120,
        reasoning_split=False,
    )

    body = json.loads(route.calls.last.request.content)
    assert body["reasoning_split"] is False
