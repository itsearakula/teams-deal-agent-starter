"""Local Teams activity simulator -- runs the full flow with zero Azure/M365 setup.

Sends real Microsoft 365 Agents SDK Activity objects through AgentApplication,
captures instant ack + proactive progress + Adaptive Card approval + edit + approve,
and verifies the SQLite audit trail and local outbox receipt.
"""

from __future__ import annotations

import argparse
import asyncio
import tempfile
from pathlib import Path
from typing import Any

from microsoft_agents.activity import (
    Activity,
    ActivityTypes,
    ChannelAccount,
    ConversationAccount,
)
from microsoft_agents.hosting.core import TurnContext

from teams_deal_agent.agent import DealAgentBundle, build_deal_agent
from teams_deal_agent.config import Settings


class RecordingTurnContext(TurnContext):
    """Lightweight local TurnContext for simulating Teams turns without Azure auth."""

    def __init__(self, activity: Activity, sink: list[Activity]) -> None:
        self._sink = sink
        super().__init__(_NoOpAdapter(sink), activity)

    async def send_activity(self, activity_or_text: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(activity_or_text, str):
            act = Activity(type=ActivityTypes.message, text=activity_or_text)
        else:
            act = activity_or_text
        self._sink.append(act)
        return None


class _NoOpAdapter:
    def __init__(self, sink: list[Activity]) -> None:
        self._sink = sink

    async def send_activities(self, _ctx: TurnContext, activities: list[Activity]) -> list[Any]:
        self._sink.extend(activities)
        return []


def make_teams_activity(
    *,
    text: str | None = None,
    value: dict[str, Any] | None = None,
    user_id: str = "aad-analyst-01",
    user_name: str = "Aarav Mehta (VP, Deal Team)",
    conversation_id: str = "19:deal-room-meridian@thread.v2",
) -> Activity:
    return Activity(
        type=ActivityTypes.message,
        id="act-local-1",
        channel_id="msteams",
        service_url="http://localhost:3978/",
        from_property=ChannelAccount(id=user_id, name=user_name),
        recipient=ChannelAccount(id="bot-deal-agent", name="Deal Diligence Agent"),
        conversation=ConversationAccount(id=conversation_id),
        text=text,
        value=value,
    )


async def run_local_simulation(
    *,
    deal_name: str = "Project Meridian",
    dataroom_path: Path | None = None,
    llm_mode: str = "mock",
    work_dir: Path | None = None,
    verbose: bool = True,
) -> dict[str, Any]:
    """Run the full Teams diligence + approval + dispatch loop locally."""
    root = work_dir or Path(tempfile.mkdtemp(prefix="teams-deal-harness-"))
    dr_path = dataroom_path or Path("examples/synthetic-dataroom")

    base_settings = Settings.from_env()
    settings = Settings(
        llm_mode=llm_mode,
        llm_base_url=base_settings.llm_base_url,
        llm_api_key=base_settings.llm_api_key,
        llm_model=base_settings.llm_model if llm_mode != "mock" else "mock-deal-agent-v1",
        free_only=base_settings.free_only,
        audit_db_path=root / "deal_agent.db",
        outbox_dir=root / "outbox",
        default_dataroom_path=dr_path,
    )

    transcript: list[Activity] = []

    def _proactive_factory(_ctx: TurnContext):
        async def _send(activity: Activity) -> None:
            transcript.append(activity)
            if verbose:
                _print_activity("BOT [proactive]", activity)

        return _send

    bundle: DealAgentBundle = build_deal_agent(
        settings,
        proactive_sender_factory=_proactive_factory,
    )
    await bundle.job_runner.start()

    try:
        user_act = make_teams_activity(text=f"/diligence {deal_name} {dr_path}")
        if verbose:
            print(f"USER: {user_act.text}")
        ctx1 = RecordingTurnContext(user_act, transcript)
        await bundle.app.on_turn(ctx1)
        if verbose and transcript:
            _print_activity("BOT [instant ack]", transcript[0])

        await bundle.job_runner.wait_until_idle()

        approvals = bundle.audit_store.list_approvals()
        assert approvals, "Expected an approval record after background job completed"
        approval = approvals[0]

        edit_act = make_teams_activity(
            value={
                "action": "edit",
                "approval_id": approval.approval_id,
                "revision": approval.revision,
                "edited_subject": f"[IC Diligence - Reviewed] {deal_name}",
                "edited_body": approval.draft_body
                + "\n\nPartner note: Flag Helios 44% concentration at IC.",
                "edit_note": "Added partner concentration note",
            }
        )
        if verbose:
            print(f"USER [card submit]: Edit Draft ({approval.approval_id})")
        await bundle.app.on_turn(RecordingTurnContext(edit_act, transcript))
        if verbose:
            _print_activity("BOT [updated card]", transcript[-1])

        refreshed = bundle.audit_store.get_approval(approval.approval_id)
        approve_act = make_teams_activity(
            value={
                "action": "approve",
                "approval_id": refreshed.approval_id,
                "revision": refreshed.revision,
                "decision_note": "Verified citations; cleared for IC distribution.",
            }
        )
        if verbose:
            print(
                f"USER [card submit]: Approve & Send ({refreshed.approval_id}, rev {refreshed.revision})"
            )
        await bundle.app.on_turn(RecordingTurnContext(approve_act, transcript))
        if verbose:
            _print_activity("BOT [decision receipt]", transcript[-1])

        final_record = bundle.audit_store.get_approval(approval.approval_id)
        events = bundle.audit_store.get_audit_events(approval.approval_id)
        return {
            "approval_id": final_record.approval_id,
            "status": final_record.status.value,
            "revision": final_record.revision,
            "activities_count": len(transcript),
            "audit_events": [e.event_type for e in events],
            "outbox_files": [str(p) for p in (root / "outbox").glob("*.json")],
        }
    finally:
        await bundle.job_runner.stop()


def _print_activity(label: str, activity: Activity) -> None:
    card_title = ""
    if activity.attachments:
        content = activity.attachments[0].content
        if isinstance(content, dict) and content.get("body"):
            card_title = f" | Card: {content['body'][0].get('text', '')}"
    print(f"{label}: {activity.text or ''}{card_title}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Simulate a full Microsoft Teams deal-diligence conversation locally."
    )
    parser.add_argument("--deal-name", default="Project Meridian")
    parser.add_argument("--dataroom", default="examples/synthetic-dataroom")
    parser.add_argument("--mode", choices=["mock", "gateway", "openrouter"], default="mock")
    args = parser.parse_args()

    result = asyncio.run(
        run_local_simulation(
            deal_name=args.deal_name,
            dataroom_path=Path(args.dataroom),
            llm_mode=args.mode,
            verbose=True,
        )
    )
    print("\nSimulation summary:", result)


if __name__ == "__main__":
    main()
