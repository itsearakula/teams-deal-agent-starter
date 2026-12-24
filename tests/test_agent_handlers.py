"""Tests for M365 Agents SDK AgentApplication handlers and Adaptive Card submits."""

from __future__ import annotations

from pathlib import Path
import pytest

from microsoft_agents.activity import Activity
from microsoft_agents.hosting.core import TurnContext

from teams_deal_agent.agent import build_deal_agent
from teams_deal_agent.audit import ApprovalStatus
from teams_deal_agent.config import Settings
from teams_deal_agent.harness import (
    RecordingTurnContext,
    make_teams_activity,
    run_local_simulation,
)


SYNTHETIC_DATAROOM = Path(__file__).resolve().parent.parent / "examples" / "synthetic-dataroom"


@pytest.mark.asyncio
async def test_help_and_unknown_commands(tmp_path):
    settings = Settings(
        llm_mode="mock",
        audit_db_path=tmp_path / "audit.db",
        outbox_dir=tmp_path / "outbox",
        default_dataroom_path=SYNTHETIC_DATAROOM,
    )
    bundle = build_deal_agent(settings)
    sink: list[Activity] = []

    await bundle.app.on_turn(RecordingTurnContext(make_teams_activity(text="/help"), sink))
    assert len(sink) == 1
    assert "/diligence" in (sink[0].text or "")

    await bundle.app.on_turn(RecordingTurnContext(make_teams_activity(text="random text"), sink))
    assert "Unrecognized command" in (sink[1].text or "")


@pytest.mark.asyncio
async def test_diligence_ack_first_then_progress_then_reject(tmp_path):
    settings = Settings(
        llm_mode="mock",
        audit_db_path=tmp_path / "audit.db",
        outbox_dir=tmp_path / "outbox",
        default_dataroom_path=SYNTHETIC_DATAROOM,
    )
    transcript: list[Activity] = []

    def proactive_factory(_ctx: TurnContext):
        async def _send(act: Activity) -> None:
            transcript.append(act)

        return _send

    bundle = build_deal_agent(settings, proactive_sender_factory=proactive_factory)
    await bundle.job_runner.start()
    try:
        await bundle.app.on_turn(
            RecordingTurnContext(make_teams_activity(text="/diligence Project Meridian"), transcript)
        )
        # First activity MUST be the instant acknowledgement card
        assert "Queued diligence job" in (transcript[0].text or "")

        await bundle.job_runner.wait_until_idle()
        approvals = bundle.audit_store.list_approvals()
        assert len(approvals) == 1
        approval_id = approvals[0].approval_id

        # Check /status command
        status_sink: list[Activity] = []
        await bundle.app.on_turn(
            RecordingTurnContext(
                make_teams_activity(text=f"/status {approvals[0].job_id}"), status_sink
            )
        )
        assert "awaiting_approval" in (status_sink[0].text or "")

        # Reject via Adaptive Card Action.Submit
        reject_sink: list[Activity] = []
        await bundle.app.on_turn(
            RecordingTurnContext(
                make_teams_activity(
                    value={
                        "action": "reject",
                        "approval_id": approval_id,
                        "decision_note": "Waiting for seller GST clarification",
                    }
                ),
                reject_sink,
            )
        )
        assert "Rejected" in (reject_sink[0].text or "")
        assert bundle.audit_store.get_approval(approval_id).status == ApprovalStatus.REJECTED
        # Nothing written to outbox when rejected
        assert list((tmp_path / "outbox").glob("*.json")) == []

        # /audit command returns decision card with audit trail
        audit_sink: list[Activity] = []
        await bundle.app.on_turn(
            RecordingTurnContext(make_teams_activity(text=f"/audit {approval_id}"), audit_sink)
        )
        assert audit_sink[0].attachments
    finally:
        await bundle.job_runner.stop()


@pytest.mark.asyncio
async def test_end_to_end_local_harness(tmp_path):
    summary = await run_local_simulation(
        deal_name="Project Meridian",
        dataroom_path=SYNTHETIC_DATAROOM,
        llm_mode="mock",
        work_dir=tmp_path,
        verbose=False,
    )
    assert summary["status"] == "dispatched"
    assert summary["revision"] == 2
    assert summary["audit_events"] == ["CREATED", "EDITED", "APPROVED", "DISPATCHED"]
    assert len(summary["outbox_files"]) == 1


@pytest.mark.asyncio
async def test_gateway_approvals_sync_on_card_approve_and_reject(tmp_path):
    import httpx
    from teams_deal_agent.llm import GatewayLLMClient

    gateway_calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        gateway_calls.append((request.method, request.url.path, request.headers.get("x-admin-key")))
        return httpx.Response(200, json={"approval_id": "plg-apr-42", "status": "approved"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        settings = Settings(
            llm_mode="gateway",
            llm_base_url="http://gateway:8080/v1",
            llm_api_key="plg_token",
            gateway_approvals_enabled=True,
            gateway_admin_key="plg_admin_99",
            audit_db_path=tmp_path / "audit.db",
            outbox_dir=tmp_path / "outbox",
        )
        llm = GatewayLLMClient(settings, http_client=http_client)
        bundle = build_deal_agent(settings, llm_client=llm)
        rec = bundle.audit_store.create_approval(
            job_id="job-gw-1",
            deal_name="Project Meridian",
            recipient_group="IC <ic@example.com>",
            subject="IC Draft",
            draft_body="Verified findings",
            gateway_approval_id="plg-apr-42",
        )

        sink: list[Activity] = []
        await bundle.app.on_turn(
            RecordingTurnContext(
                make_teams_activity(
                    value={
                        "action": "approve",
                        "approval_id": rec.approval_id,
                        "decision_note": "Cleared by IC",
                    }
                ),
                sink,
            )
        )
        assert bundle.audit_store.get_approval(rec.approval_id).status == ApprovalStatus.DISPATCHED
        assert gateway_calls == [("POST", "/v1/approvals/plg-apr-42/approve", "plg_admin_99")]
