"""Microsoft 365 Agents SDK application wiring for Teams deal diligence."""

from __future__ import annotations

import json
import shlex
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

from microsoft_agents.activity import Activity, ActivityTypes
from microsoft_agents.hosting.aiohttp import CloudAdapter
from microsoft_agents.hosting.core import (
    AgentApplication,
    AgentAuthConfiguration,
    AnonymousTokenProvider,
    ApplicationOptions,
    CardFactory,
    ConnectionManager,
    MemoryStorage,
    MessageFactory,
    TurnContext,
    TurnState,
)

from teams_deal_agent.audit import ApprovalRecord, ApprovalTransitionError, AuditStore
from teams_deal_agent.cards import (
    build_ack_card,
    build_approval_card,
    build_decision_card,
    build_progress_card,
)
from teams_deal_agent.config import Settings
from teams_deal_agent.jobs import BackgroundJobRunner, DiligenceJob, JobProgress
from teams_deal_agent.llm import GatewayLLMClient


ProactiveSender = Callable[[Activity], Awaitable[None]]


def _card_activity(card: dict[str, Any], text: str | None = None) -> Activity:
    attachment = CardFactory.adaptive_card(card)
    return MessageFactory.attachment(attachment, text=text)


def default_local_outbox_dispatcher(outbox_dir: Path) -> Callable[[ApprovalRecord], str]:
    """Safe default dispatcher: writes approved drafts to a local JSON outbox file.

    Never sends real emails or external posts until you swap in Postmark/Graph/SMTP.
    """

    def _dispatch(record: ApprovalRecord) -> str:
        outbox_dir.mkdir(parents=True, exist_ok=True)
        out_path = outbox_dir / f"{record.approval_id}_rev{record.revision}.json"
        out_path.write_text(
            json.dumps(
                {
                    "approval_id": record.approval_id,
                    "job_id": record.job_id,
                    "deal_name": record.deal_name,
                    "recipient_group": record.recipient_group,
                    "subject": record.subject,
                    "body": record.draft_body,
                    "revision": record.revision,
                    "decided_by": record.decided_by,
                    "decision_note": record.decision_note,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        return str(out_path)

    return _dispatch


@dataclass
class DealAgentBundle:
    """Holds the M365 Agents SDK application, adapter, job runner, and audit store."""

    app: AgentApplication[TurnState]
    adapter: CloudAdapter
    job_runner: BackgroundJobRunner
    audit_store: AuditStore
    llm_client: GatewayLLMClient
    settings: Settings


def _parse_diligence_args(text: str, default_path: Path) -> tuple[str, Path]:
    cleaned = text.strip()
    if cleaned.lower().startswith("/diligence"):
        rest = cleaned[len("/diligence") :].strip()
    else:
        rest = cleaned
    if not rest:
        return "Project Meridian", default_path

    tokens = shlex.split(rest)
    if len(tokens) >= 2 and ("/" in tokens[-1] or tokens[-1].startswith(".")):
        path = Path(tokens[-1])
        deal = " ".join(tokens[:-1])
        return deal or "Project Meridian", path
    return " ".join(tokens), default_path


def build_deal_agent(
    settings: Settings | None = None,
    *,
    adapter: CloudAdapter | None = None,
    audit_store: AuditStore | None = None,
    llm_client: GatewayLLMClient | None = None,
    outbound_dispatcher: Callable[[ApprovalRecord], str] | None = None,
    proactive_sender_factory: Callable[[TurnContext], ProactiveSender] | None = None,
    stage_delay_sec: float = 0.0,
) -> DealAgentBundle:
    """Construct and wire the M365 Agents SDK AgentApplication."""
    cfg = settings or Settings.from_env()
    store = audit_store or AuditStore(cfg.audit_db_path)
    llm = llm_client or GatewayLLMClient(cfg)
    conn_mgr = ConnectionManager(
        lambda _auth_cfg: AnonymousTokenProvider(),
        connections_configurations={
            "SERVICE_CONNECTION": AgentAuthConfiguration(
                client_id=cfg.microsoft_app_id or "local-playground-app"
            )
        },
    )
    cloud_adapter = adapter or CloudAdapter(connection_manager=conn_mgr)
    dispatcher = outbound_dispatcher or default_local_outbox_dispatcher(cfg.outbox_dir)
    runner = BackgroundJobRunner(
        audit_store=store,
        llm_client=llm,
        stage_delay_sec=stage_delay_sec,
    )

    options = ApplicationOptions(
        adapter=cloud_adapter,
        bot_app_id=cfg.microsoft_app_id,
        storage=MemoryStorage(),
        remove_recipient_mention=True,
        start_typing_timer=False,
    )
    app: AgentApplication[TurnState] = AgentApplication(options, connection_manager=conn_mgr)

    def _make_proactive_sender(context: TurnContext) -> ProactiveSender:
        if proactive_sender_factory is not None:
            return proactive_sender_factory(context)

        continuation = context.activity.get_conversation_reference().get_continuation_activity()
        app_id = cfg.microsoft_app_id

        async def _send(activity: Activity) -> None:
            async def _callback(proactive_ctx: TurnContext) -> None:
                await proactive_ctx.send_activity(activity)

            await cloud_adapter.continue_conversation(app_id, continuation, _callback)

        return _send

    async def _handle_card_submit(context: TurnContext, value: dict[str, Any]) -> None:
        action = str(value.get("action", "")).strip().lower()
        approval_id = str(value.get("approval_id", "")).strip()
        if not approval_id:
            await context.send_activity("Missing approval_id on card submission.")
            return

        actor_id = (
            context.activity.from_property.id if context.activity.from_property else None
        ) or "unknown-user"
        actor_name = (
            context.activity.from_property.name if context.activity.from_property else None
        ) or "Teams Reviewer"

        try:
            if action == "approve":
                note = str(value.get("decision_note", "")).strip()
                existing = store.get_approval(approval_id)
                if cfg.gateway_approvals_enabled and existing.gateway_approval_id:
                    await llm.resolve_gateway_approval(
                        existing.gateway_approval_id,
                        decision="approve",
                        resolved_by=f"{actor_name} ({actor_id})",
                        note=note or "Approved via Teams Adaptive Card",
                    )
                store.approve(approval_id, actor_id=actor_id, actor_name=actor_name, note=note)
                dispatched, receipt = store.dispatch_approved(
                    approval_id,
                    dispatcher,
                    actor_id=actor_id,
                    actor_name=actor_name,
                )
                events = store.get_audit_events(approval_id)
                await context.send_activity(
                    _card_activity(
                        build_decision_card(dispatched, events, dispatch_receipt=receipt),
                        text=f"Approved & dispatched {approval_id}",
                    )
                )
            elif action == "reject":
                note = str(value.get("decision_note", "")).strip()
                existing = store.get_approval(approval_id)
                if cfg.gateway_approvals_enabled and existing.gateway_approval_id:
                    await llm.resolve_gateway_approval(
                        existing.gateway_approval_id,
                        decision="deny",
                        resolved_by=f"{actor_name} ({actor_id})",
                        note=note or "Rejected via Teams Adaptive Card",
                    )
                rejected = store.reject(
                    approval_id, actor_id=actor_id, actor_name=actor_name, note=note
                )
                events = store.get_audit_events(approval_id)
                await context.send_activity(
                    _card_activity(
                        build_decision_card(rejected, events),
                        text=f"Rejected {approval_id}",
                    )
                )
            elif action == "edit":
                edited_body = str(value.get("edited_body", "")).strip()
                edited_subject = str(value.get("edited_subject", "")).strip() or None
                edit_note = str(value.get("edit_note", "")).strip()
                updated = store.edit_draft(
                    approval_id,
                    new_body=edited_body,
                    new_subject=edited_subject,
                    actor_id=actor_id,
                    actor_name=actor_name,
                    note=edit_note,
                )
                summary = updated.memo_summary or {}
                await context.send_activity(
                    _card_activity(
                        build_approval_card(
                            updated,
                            flags_preview=summary.get("flags_preview", []),
                            documents_count=int(summary.get("documents_count", 0)),
                            rejected_hallucinations=int(summary.get("rejected_hallucinations", 0)),
                        ),
                        text=f"Updated draft {approval_id} to revision {updated.revision}",
                    )
                )
            else:
                await context.send_activity(f"Unsupported card action: '{action}'.")
        except (KeyError, ValueError, ApprovalTransitionError) as exc:
            await context.send_activity(f"Approval gate rejected action: {exc}")

    @app.activity(ActivityTypes.message)
    async def on_message(context: TurnContext, state: TurnState) -> None:
        if isinstance(context.activity.value, dict) and context.activity.value.get("action"):
            await _handle_card_submit(context, context.activity.value)
            return

        text = (context.activity.text or "").strip()
        lower = text.lower()

        if not text or lower in ("/help", "help", "hi", "hello"):
            await context.send_activity(
                "Commands:\n"
                "- /diligence <deal name> [path] -- run dataroom-redflags in the background and open an approval card\n"
                "- /status <job_id> -- check a background job\n"
                "- /audit <approval_id> -- inspect the immutable decision trail"
            )
            return

        if lower.startswith("/status"):
            parts = text.split(maxsplit=1)
            if len(parts) < 2:
                await context.send_activity("Usage: /status <job_id>")
                return
            job = runner.get_job(parts[1].strip())
            if job is None:
                await context.send_activity(f"No job found with ID {parts[1].strip()}.")
                return
            suffix = f" | Approval ID: {job.approval_id}" if job.approval_id else ""
            await context.send_activity(
                f"Job {job.job_id} ({job.deal_name}): {job.status.value} -- "
                f"{job.stage} ({job.percent}%){suffix}"
            )
            return

        if lower.startswith("/audit"):
            parts = text.split(maxsplit=1)
            if len(parts) < 2:
                await context.send_activity("Usage: /audit <approval_id>")
                return
            approval_id = parts[1].strip()
            try:
                record = store.get_approval(approval_id)
                events = store.get_audit_events(approval_id)
            except KeyError:
                await context.send_activity(f"No approval record found for {approval_id}.")
                return
            await context.send_activity(
                _card_activity(
                    build_decision_card(record, events),
                    text=f"Audit trail for {approval_id}",
                )
            )
            return

        if lower.startswith("/diligence"):
            deal_name, dataroom_path = _parse_diligence_args(text, cfg.default_dataroom_path)
            actor_id = (
                context.activity.from_property.id if context.activity.from_property else None
            ) or "teams-user"
            actor_name = (
                context.activity.from_property.name if context.activity.from_property else None
            ) or "Deal Analyst"

            send_proactive = _make_proactive_sender(context)

            async def _on_progress(progress: JobProgress) -> None:
                card = build_progress_card(
                    job_id=progress.job_id,
                    deal_name=progress.deal_name,
                    stage=progress.stage,
                    percent=progress.percent,
                    detail=progress.detail,
                    completed_steps=progress.completed_steps,
                )
                await send_proactive(
                    _card_activity(card, text=f"{progress.stage} ({progress.percent}%)")
                )

            async def _on_approval_ready(
                job: DiligenceJob, approval: ApprovalRecord, memo: Any
            ) -> None:
                summary = approval.memo_summary or {}
                card = build_approval_card(
                    approval,
                    flags_preview=summary.get("flags_preview", []),
                    documents_count=int(
                        summary.get("documents_count", len(memo.documents_ingested))
                    ),
                    rejected_hallucinations=int(
                        summary.get("rejected_hallucinations", len(memo.rejected_hallucinations))
                    ),
                )
                await send_proactive(
                    _card_activity(
                        card,
                        text=f"Approval required for {job.deal_name} ({approval.approval_id})",
                    )
                )

            async def _on_error(job: DiligenceJob, exc: Exception) -> None:
                await send_proactive(
                    MessageFactory.text(f"Diligence job {job.job_id} failed: {exc}")
                )

            job_id = f"job-{uuid.uuid4().hex[:8]}"
            # Send instant acknowledgement BEFORE enqueuing so Teams always sees the ack first.
            await context.send_activity(
                _card_activity(
                    build_ack_card(job_id, deal_name, str(dataroom_path)),
                    text=f"Queued diligence job {job_id} for {deal_name}",
                )
            )
            await runner.submit(
                job_id=job_id,
                deal_name=deal_name,
                dataroom_path=dataroom_path,
                requested_by_id=actor_id,
                requested_by_name=actor_name,
                on_progress=_on_progress,
                on_approval_ready=_on_approval_ready,
                on_error=_on_error,
            )
            return

        await context.send_activity(
            f"Unrecognized command: '{text}'. Try '/diligence Project Meridian' or '/help'."
        )

    return DealAgentBundle(
        app=app,
        adapter=cloud_adapter,
        job_runner=runner,
        audit_store=store,
        llm_client=llm,
        settings=cfg,
    )
