"""Tests for GatewayLLMClient (private-llm-gateway compatibility & free-model guard)."""

from __future__ import annotations

import json
import httpx
import pytest

from teams_deal_agent.config import Settings
from teams_deal_agent.llm import GatewayLLMClient


@pytest.mark.asyncio
async def test_gateway_client_sends_openai_compat_request_with_user_headers():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["user_id"] = request.headers.get("x-user-id")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Drafted via private gateway."}}]},
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        settings = Settings(
            llm_mode="gateway",
            llm_base_url="http://gateway.internal:8080/v1",
            llm_api_key="default-key",
            llm_model="qwen2.5:14b",
        )
        client = GatewayLLMClient(settings, http_client=http_client)
        result = await client.chat_completion(
            "You are a diligence analyst.",
            "Summarize red flags.",
            user_id="aad-analyst-42",
            user_api_key="per-user-key-xyz",
        )

    assert result == "Drafted via private gateway."
    assert captured["url"] == "http://gateway.internal:8080/v1/chat/completions"
    assert captured["auth"] == "Bearer per-user-key-xyz"
    assert captured["user_id"] == "aad-analyst-42"
    assert captured["body"]["model"] == "qwen2.5:14b"


@pytest.mark.asyncio
async def test_openrouter_free_only_guard_blocks_paid_models():
    settings = Settings(
        llm_mode="openrouter",
        llm_base_url="https://openrouter.ai/api/v1",
        llm_api_key="test-key",
        llm_model="openai/gpt-4o",
        free_only=True,
    )
    client = GatewayLLMClient(settings)
    with pytest.raises(ValueError, match="Refusing non-free OpenRouter model"):
        await client.chat_completion("sys", "user")

    with pytest.raises(ValueError, match="Refusing non-free OpenRouter model"):
        client.build_dataroom_llm_config()


@pytest.mark.asyncio
async def test_gateway_explicit_approval_create_approve_deny_and_get():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(
            {
                "method": request.method,
                "url": str(request.url),
                "auth": request.headers.get("authorization"),
                "admin_key": request.headers.get("x-admin-key"),
                "body": json.loads(request.content.decode("utf-8")) if request.content else None,
            }
        )
        if request.method == "POST" and request.url.path == "/v1/approvals":
            return httpx.Response(201, json={"approval_id": "plg-apr-99", "status": "pending"})
        if request.method == "POST" and request.url.path == "/v1/approvals/plg-apr-99/approve":
            return httpx.Response(200, json={"approval_id": "plg-apr-99", "status": "approved"})
        if request.method == "POST" and request.url.path == "/v1/approvals/plg-apr-99/deny":
            return httpx.Response(200, json={"approval_id": "plg-apr-99", "status": "denied"})
        if request.method == "GET" and request.url.path == "/v1/approvals/plg-apr-99":
            return httpx.Response(200, json={"approval_id": "plg-apr-99", "status": "approved"})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        settings = Settings(
            llm_mode="gateway",
            llm_base_url="http://gateway:8080/v1",
            llm_api_key="plg_user_token_123",
            gateway_approvals_enabled=True,
            gateway_admin_key="plg_admin_secret",
        )
        client = GatewayLLMClient(settings, http_client=http_client)

        apr_id = await client.create_gateway_approval(
            tool_name="send_email",
            model="qwen2.5:14b",
            summary="Send Project Meridian IC memo",
            reason="Requires human approval",
            arguments={"deal": "Project Meridian"},
            user_id="aad-analyst-01",
        )
        assert apr_id == "plg-apr-99"

        approved = await client.resolve_gateway_approval(
            apr_id, decision="approve", resolved_by="Aarav Mehta", note="Verified"
        )
        assert approved["status"] == "approved"

        denied = await client.resolve_gateway_approval(
            apr_id, decision="deny", resolved_by="Aarav Mehta", note="Hold"
        )
        assert denied["status"] == "denied"

        fetched = await client.get_gateway_approval(apr_id)
        assert fetched["approval_id"] == "plg-apr-99"

    assert calls[0]["auth"] == "Bearer plg_user_token_123"
    assert calls[0]["body"]["tool_name"] == "send_email"
    assert calls[1]["admin_key"] == "plg_admin_secret"
    assert calls[1]["body"] == {"resolved_by": "Aarav Mehta", "note": "Verified"}
    assert calls[2]["admin_key"] == "plg_admin_secret"
