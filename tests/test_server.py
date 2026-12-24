"""Tests for the aiohttp HTTP server (/health and /api/audit)."""

from __future__ import annotations

from aiohttp.test_utils import TestClient, TestServer
import pytest

from teams_deal_agent.config import Settings
from teams_deal_agent.server import create_web_app


@pytest.mark.asyncio
async def test_health_and_audit_endpoints(tmp_path):
    settings = Settings(
        llm_mode="mock",
        audit_db_path=tmp_path / "audit.db",
        outbox_dir=tmp_path / "outbox",
    )
    web_app, bundle = create_web_app(settings)
    bundle.audit_store.create_approval(
        job_id="job-http-1",
        deal_name="Project Meridian",
        recipient_group="IC <ic@example.com>",
        subject="Test Subject",
        draft_body="Test Body",
    )

    async with TestClient(TestServer(web_app)) as client:
        resp = await client.get("/health")
        assert resp.status == 200
        data = await resp.json()
        assert data["status"] == "ok"
        assert data["llm_mode"] == "mock"

        audit_resp = await client.get("/api/audit")
        assert audit_resp.status == 200
        audit_data = await audit_resp.json()
        assert len(audit_data["approvals"]) == 1
        assert audit_data["approvals"][0]["deal_name"] == "Project Meridian"
