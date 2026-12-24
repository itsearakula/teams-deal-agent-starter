"""Adaptive Card v1.5 builders for Microsoft Teams and M365 Agents Playground."""

from __future__ import annotations

from typing import Any

from teams_deal_agent.audit import ApprovalRecord, ApprovalStatus, AuditEvent

ADAPTIVE_CARD_SCHEMA = "http://adaptivecards.io/schemas/adaptive-card.json"
ADAPTIVE_CARD_VERSION = "1.5"


def _base_card(body: list[dict[str, Any]], actions: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    card: dict[str, Any] = {
        "$schema": ADAPTIVE_CARD_SCHEMA,
        "type": "AdaptiveCard",
        "version": ADAPTIVE_CARD_VERSION,
        "body": body,
    }
    if actions:
        card["actions"] = actions
    return card


def build_ack_card(job_id: str, deal_name: str, dataroom_path: str) -> dict[str, Any]:
    """Instant acknowledgement card returned before background diligence starts."""
    return _base_card(
        body=[
            {
                "type": "TextBlock",
                "text": f"Diligence job queued: {deal_name}",
                "weight": "Bolder",
                "size": "Medium",
                "wrap": True,
            },
            {
                "type": "TextBlock",
                "text": (
                    "Running dataroom-redflags in the background. Progress updates will post "
                    "here automatically, and nothing will be sent without your approval."
                ),
                "wrap": True,
                "isSubtle": True,
            },
            {
                "type": "FactSet",
                "facts": [
                    {"title": "Job ID", "value": job_id},
                    {"title": "Deal", "value": deal_name},
                    {"title": "Data Room", "value": dataroom_path},
                    {"title": "Status", "value": "Queued (0%)"},
                ],
            },
        ]
    )


def build_progress_card(
    *,
    job_id: str,
    deal_name: str,
    stage: str,
    percent: int,
    detail: str,
    completed_steps: list[str],
) -> dict[str, Any]:
    """Live progress card sent proactively or via update_activity."""
    filled = max(0, min(10, round(percent / 10)))
    bar = "[" + ("#" * filled) + ("-" * (10 - filled)) + f"] {percent}%"

    step_lines = "\n".join(f"- [x] {s}" for s in completed_steps) if completed_steps else "- Starting worker..."
    return _base_card(
        body=[
            {
                "type": "TextBlock",
                "text": f"Running diligence: {deal_name}",
                "weight": "Bolder",
                "size": "Medium",
                "wrap": True,
            },
            {
                "type": "TextBlock",
                "text": f"{bar}  |  Stage: **{stage}**",
                "fontType": "Monospace",
                "wrap": True,
            },
            {
                "type": "TextBlock",
                "text": detail,
                "wrap": True,
                "isSubtle": True,
            },
            {
                "type": "TextBlock",
                "text": step_lines,
                "wrap": True,
                "spacing": "Small",
            },
            {
                "type": "FactSet",
                "facts": [
                    {"title": "Job ID", "value": job_id},
                    {"title": "Gate", "value": "Human approval required before any send"},
                ],
            },
        ]
    )


def build_approval_card(
    approval: ApprovalRecord,
    *,
    flags_preview: list[dict[str, str]],
    documents_count: int,
    rejected_hallucinations: int,
) -> dict[str, Any]:
    """Approval gate card with Approve / Edit / Reject actions."""
    flag_blocks: list[dict[str, Any]] = []
    for item in flags_preview[:5]:
        flag_blocks.append(
            {
                "type": "TextBlock",
                "text": f"**[{item.get('severity', 'HIGH').upper()}]** {item['title']} -- _{item.get('citation', 'verified')}_",
                "wrap": True,
                "spacing": "Small",
            }
        )
    if not flag_blocks:
        flag_blocks.append(
            {
                "type": "TextBlock",
                "text": "No verified red flags detected.",
                "isSubtle": True,
                "wrap": True,
            }
        )

    body: list[dict[str, Any]] = [
        {
            "type": "TextBlock",
            "text": f"Approval Required: {approval.deal_name} (Rev {approval.revision})",
            "weight": "Bolder",
            "size": "Medium",
            "color": "Attention",
            "wrap": True,
        },
        {
            "type": "FactSet",
            "facts": [
                {"title": "Approval ID", "value": approval.approval_id},
                {"title": "Job ID", "value": approval.job_id},
                {"title": "Documents", "value": str(documents_count)},
                {"title": "Verified Flags", "value": str(len(flags_preview))},
                {"title": "Dropped Hallucinations", "value": str(rejected_hallucinations)},
                {"title": "Recipient", "value": approval.recipient_group},
                {"title": "Subject", "value": approval.subject},
            ],
        },
        {
            "type": "TextBlock",
            "text": "Verified Red Flags (Citation-Checked)",
            "weight": "Bolder",
            "separator": True,
            "wrap": True,
        },
        *flag_blocks,
        {
            "type": "TextBlock",
            "text": "Draft Outbound IC Email (Held Until Approved)",
            "weight": "Bolder",
            "separator": True,
            "wrap": True,
        },
        {
            "type": "Container",
            "style": "emphasis",
            "items": [
                {
                    "type": "TextBlock",
                    "text": approval.draft_body,
                    "wrap": True,
                    "fontType": "Monospace",
                }
            ],
        },
        {
            "type": "Input.Text",
            "id": "decision_note",
            "label": "Reviewer note (logged to audit trail)",
            "placeholder": "Optional reason or sign-off comment",
            "isMultiline": False,
        },
    ]

    actions: list[dict[str, Any]] = [
        {
            "type": "Action.Submit",
            "title": "Approve & Send",
            "style": "positive",
            "data": {
                "action": "approve",
                "approval_id": approval.approval_id,
                "revision": approval.revision,
            },
        },
        {
            "type": "Action.ShowCard",
            "title": "Edit Draft",
            "card": {
                "type": "AdaptiveCard",
                "version": ADAPTIVE_CARD_VERSION,
                "body": [
                    {
                        "type": "Input.Text",
                        "id": "edited_subject",
                        "label": "Subject",
                        "value": approval.subject,
                    },
                    {
                        "type": "Input.Text",
                        "id": "edited_body",
                        "label": "Draft Body",
                        "value": approval.draft_body,
                        "isMultiline": True,
                    },
                    {
                        "type": "Input.Text",
                        "id": "edit_note",
                        "label": "Edit reason",
                        "placeholder": "What changed?",
                    },
                ],
                "actions": [
                    {
                        "type": "Action.Submit",
                        "title": "Save Revision",
                        "data": {
                            "action": "edit",
                            "approval_id": approval.approval_id,
                            "revision": approval.revision,
                        },
                    }
                ],
            },
        },
        {
            "type": "Action.Submit",
            "title": "Reject",
            "style": "destructive",
            "data": {
                "action": "reject",
                "approval_id": approval.approval_id,
                "revision": approval.revision,
            },
        },
    ]
    return _base_card(body=body, actions=actions)


def build_decision_card(
    approval: ApprovalRecord,
    audit_events: list[AuditEvent],
    *,
    dispatch_receipt: str | None = None,
) -> dict[str, Any]:
    """Immutable receipt card shown after an Approve/Dispatch or Reject decision."""
    is_dispatched = approval.status in (ApprovalStatus.APPROVED, ApprovalStatus.DISPATCHED)
    color = "Good" if is_dispatched else "Attention"
    headline = (
        f"Approved & Dispatched: {approval.deal_name}"
        if approval.status == ApprovalStatus.DISPATCHED
        else (
            f"Approved: {approval.deal_name}"
            if approval.status == ApprovalStatus.APPROVED
            else f"Rejected (Not Sent): {approval.deal_name}"
        )
    )

    facts = [
        {"title": "Approval ID", "value": approval.approval_id},
        {"title": "Final Status", "value": approval.status.value.upper()},
        {"title": "Revision", "value": str(approval.revision)},
        {"title": "Decided By", "value": approval.decided_by or "unknown"},
        {"title": "Note", "value": approval.decision_note or "-"},
    ]
    if dispatch_receipt:
        facts.append({"title": "Outbox Receipt", "value": dispatch_receipt})

    audit_lines = "\n".join(
        f"- {e.created_at} **{e.event_type}** (rev {e.revision}) by {e.actor_name}: {e.note}"
        for e in audit_events[-6:]
    )
    return _base_card(
        body=[
            {
                "type": "TextBlock",
                "text": headline,
                "weight": "Bolder",
                "size": "Medium",
                "color": color,
                "wrap": True,
            },
            {"type": "FactSet", "facts": facts},
            {
                "type": "TextBlock",
                "text": "Audit Trail",
                "weight": "Bolder",
                "separator": True,
                "wrap": True,
            },
            {
                "type": "TextBlock",
                "text": audit_lines or "No audit events recorded.",
                "wrap": True,
                "isSubtle": True,
            },
        ]
    )
