"""Unit tests for `AnthropicProvider`, error mapping, and proxy wire compatibility."""

import json
from typing import Any
from uuid import uuid4

import httpx
import pytest

from orqen_core.runs import RunGrant
from orqen_proxy.providers import AnthropicProvider, ProviderFailure, ProviderRejected
from orqen_proxy.wire import MessagesRequest


def grant() -> RunGrant:
    return RunGrant(
        tenant_id=uuid4(),
        user_id=uuid4(),
        submission_id=uuid4(),
        test_case_id=uuid4(),
        models=("claude-haiku-4-5",),
        budget_tokens=4000,
    )


def req(**extra: Any) -> MessagesRequest:
    base: dict[str, Any] = {
        "model": "claude-haiku-4-5",
        "max_tokens": 256,
        "temperature": 0.0,
        "system": "be brief",
        "messages": [{"role": "user", "content": "hi"}],
    }
    return MessagesRequest(**(base | extra))


def mock_client(handler: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_anthropic_provider_forwards_request_and_parses_tool_use() -> None:
    seen: list[httpx.Request] = []

    def reply(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "id": "msg_123",
                "type": "message",
                "role": "assistant",
                "model": "claude-haiku-4-5",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_1",
                        "name": "calculator",
                        "input": {"expression": "2 + 2"},
                    }
                ],
                "stop_reason": "tool_use",
                "usage": {
                    "input_tokens": 120,
                    "output_tokens": 45,
                    "cache_creation_input_tokens": 10,
                    "cache_read_input_tokens": 5,
                },
            },
        )

    async with mock_client(reply) as client:
        provider = AnthropicProvider("sk-ant-secret", client, base_url="https://api.anthropic.com/")
        resp = await provider.create(
            req(tools=[{"name": "calculator", "description": "math", "input_schema": {}}]),
            grant(),
        )

    assert str(seen[0].url) == "https://api.anthropic.com/v1/messages"
    assert seen[0].headers["x-api-key"] == "sk-ant-secret"
    assert seen[0].headers["anthropic-version"] == "2023-06-01"
    body = json.loads(seen[0].content)
    assert body["model"] == "claude-haiku-4-5"
    assert body["tools"][0]["name"] == "calculator"
    assert resp.stop_reason == "tool_use"
    assert resp.usage.input_tokens == 120
    assert resp.usage.output_tokens == 45
    assert resp.usage.cache_read_input_tokens == 5


@pytest.mark.parametrize("status", [429, 500, 502, 503])
async def test_anthropic_provider_maps_transient_errors_to_provider_failure(status: int) -> None:
    def reply(_: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"error": {"type": "api_error", "message": "busy"}})

    async with mock_client(reply) as client:
        provider = AnthropicProvider("sk-ant-secret", client)
        with pytest.raises(ProviderFailure, match=str(status)):
            await provider.create(req(), grant())


async def test_anthropic_provider_never_leaks_api_key_on_auth_error() -> None:
    def reply(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "bad key sk-ant-secret"}})

    async with mock_client(reply) as client:
        provider = AnthropicProvider("sk-ant-secret", client)
        with pytest.raises(ProviderFailure, match="authentication failed") as exc:
            await provider.create(req(), grant())
        assert "sk-ant-secret" not in str(exc.value)


async def test_anthropic_provider_maps_400_to_provider_rejected() -> None:
    def reply(_: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"message": "unknown model"}})

    async with mock_client(reply) as client:
        provider = AnthropicProvider("sk-ant-secret", client)
        with pytest.raises(ProviderRejected, match="unknown model") as exc:
            await provider.create(req(), grant())
        assert exc.value.status_code == 400


async def test_anthropic_provider_maps_network_errors_and_bad_json_to_failure() -> None:
    def boom(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out")

    async with mock_client(boom) as client:
        provider = AnthropicProvider("sk-ant-secret", client)
        with pytest.raises(ProviderFailure, match="unreachable"):
            await provider.create(req(), grant())

    def bad_json(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"not-json")

    async with mock_client(bad_json) as client:
        provider = AnthropicProvider("sk-ant-secret", client)
        with pytest.raises(ProviderFailure, match="invalid payload"):
            await provider.create(req(), grant())
