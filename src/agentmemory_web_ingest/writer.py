"""Write memories into agentmemory.

Talks to agentmemory's MCP Streamable HTTP endpoint
(`POST <base>/agentmemory/mcp`) with a JSON-RPC `tools/call` for
`add_memory` — the AML-compatible alias for `memory_save`.

Using the MCP endpoint rather than the REST `/remember` route keeps the
supersession, TTL, auditing and `origin` stamping identical to agent-authored
memories.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

import httpx


class WriteError(Exception):
    """The write failed and will not succeed on a retry."""


class TransientWriteError(WriteError):
    """The write failed in a way that a retry might fix."""


@dataclass(frozen=True)
class WriteResult:
    """The outcome of one successful write."""

    memory_id: str
    similar_to: str | None = None


def _endpoint(base_url: str) -> str:
    return f"{base_url.rstrip('/')}/agentmemory/mcp"


def write_memory(
    base_url: str,
    secret: str,
    project: str,
    content: str,
    memory_type: str,
    concepts: list[str],
    timeout: int,
) -> WriteResult:
    """Write one memory. Returns the id agentmemory assigned.

    Raises TransientWriteError for a 5xx, a timeout or a connection error, and
    WriteError for anything else — including a 401, which is a configuration
    problem and must not be retried.
    """
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "add_memory",
            "arguments": {
                "content": content,
                "type": memory_type,
                "concepts": ",".join(concepts),
                "project": project,
            },
        },
    }

    try:
        response = httpx.post(
            _endpoint(base_url),
            json=payload,
            headers={
                "Authorization": f"Bearer {secret}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            timeout=timeout,
        )
    except httpx.TimeoutException as exc:
        raise TransientWriteError(f"timed out: {exc}") from exc
    except httpx.HTTPError as exc:
        raise TransientWriteError(f"agentmemory is unreachable: {exc}") from exc

    if response.status_code == 401:
        raise WriteError(
            "agentmemory rejected the credentials (HTTP 401); check AGENTMEMORY_SECRET"
        )
    if response.status_code >= 500:
        raise TransientWriteError(f"agentmemory returned HTTP {response.status_code}")
    if response.status_code >= 400:
        raise WriteError(f"agentmemory returned HTTP {response.status_code}")

    try:
        body = response.json()
    except ValueError as exc:
        raise WriteError(f"agentmemory returned a non-JSON body: {exc}") from exc

    result = body.get("result")
    if result is None:
        raise WriteError(f"agentmemory returned an error: {body.get('error')}")

    if result.get("isError"):
        raise WriteError(f"agentmemory rejected the write: {result.get('content')}")

    try:
        text = result["content"][0]["text"]
    except (KeyError, IndexError, TypeError) as exc:
        raise WriteError(f"unexpected response shape: {exc}") from exc

    try:
        inner = json.loads(text)
    except json.JSONDecodeError as exc:
        raise WriteError(f"tool result is not valid JSON: {exc}") from exc

    if not inner.get("success"):
        raise WriteError(f"agentmemory did not store the memory: {inner}")

    memory = inner.get("memory") or {}
    memory_id = memory.get("id")
    if not memory_id:
        raise WriteError(f"agentmemory returned no memory id: {inner}")

    return WriteResult(memory_id=memory_id, similar_to=inner.get("similarTo"))
