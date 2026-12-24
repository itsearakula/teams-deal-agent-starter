"""Tests for Adaptive Card v1.5 builders."""

from __future__ import annotations

from teams_deal_agent.audit import ApprovalRecord, ApprovalStatus, AuditEvent
from teams_deal_agent.cards import (
    ADAPTIVE_CARD_SCHEMA,
    ADAPTIVE_CARD_VERSION,
    build_ack_card,
    build_approval_card,
    build_decision_card,
    build_progress_card,
)


def _sample_approval(status: ApprovalStatus = ApprovalStatus.PENDING_REVIEW) -> ApprovalRecord:
    return ApprovalRecord(
        approval_id="apr-test001",
        job_id="job-1234",
        deal_name="Project Meridian",
        recipient_group="IC <ic@synthetic-fund.example>",
        subject="[IC Draft] Project Meridian",
        draft_body="Team,\nSee verified red flags attached.",
        status=status,
        revision=1,
        created_at="2026-12-25T00:00:00+00:00",
        updated_at="2026-12-25T00:00:00+00:00",
        decided_by="Aarav Mehta (aad-01)" if status != ApprovalStatus.PENDING_REVIEW else None,
        decision_note="Looks good" if status != ApprovalStatus.PENDING_REVIEW else None,
    )


def test_ack_card_structure():
    card = build_ack_card("job-abc", "Project Meridian", "examples/synthetic-dataroom")
    assert card["type"] == "AdaptiveCard"
    assert card["version"] == ADAPTIVE_CARD_VERSION
    assert card["$schema"] == ADAPTIVE_CARD_SCHEMA
    assert "Project Meridian" in card["body"][0]["text"]
    facts = {f["title"]: f["value"] for f in card["body"][2]["facts"]}
    assert facts["Job ID"] == "job-abc"


def test_progress_card_bar_and_steps():
    card = build_progress_card(
        job_id="job-abc",
        deal_name="Project Meridian",
        stage="Running dataroom-redflags",
        percent=55,
        detail="Checking citations",
        completed_steps=["Ingested 5 files"],
    )
    assert card["type"] == "AdaptiveCard"
    assert "55%" in card["body"][1]["text"]
    assert "Running dataroom-redflags" in card["body"][1]["text"]
    assert "Ingested 5 files" in card["body"][3]["text"]


def test_approval_card_has_approve_edit_reject_actions():
    approval = _sample_approval()
    card = build_approval_card(
        approval,
        flags_preview=[
            {
                "severity": "high",
                "title": "FY25 Revenue mismatch",
                "citation": "01_CIM_Project_Meridian.pdf (Page 1)",
            }
        ],
        documents_count=5,
        rejected_hallucinations=1,
    )
    assert card["type"] == "AdaptiveCard"
    actions = card["actions"]
    assert len(actions) == 3

    approve_btn = actions[0]
    edit_btn = actions[1]
    reject_btn = actions[2]

    assert approve_btn["type"] == "Action.Submit"
    assert approve_btn["data"]["action"] == "approve"
    assert approve_btn["data"]["approval_id"] == "apr-test001"

    assert edit_btn["type"] == "Action.ShowCard"
    edit_submit = edit_btn["card"]["actions"][0]
    assert edit_submit["data"]["action"] == "edit"
    edit_input_ids = {b["id"] for b in edit_btn["card"]["body"] if b["type"] == "Input.Text"}
    assert {"edited_subject", "edited_body", "edit_note"}.issubset(edit_input_ids)

    assert reject_btn["type"] == "Action.Submit"
    assert reject_btn["data"]["action"] == "reject"


def test_decision_card_dispatched_and_rejected():
    events = [
        AuditEvent(
            event_id=1,
            approval_id="apr-test001",
            event_type="CREATED",
            actor_id="sys",
            actor_name="agent",
            revision=1,
            note="Created",
            created_at="2026-12-25T00:00:00+00:00",
        ),
        AuditEvent(
            event_id=2,
            approval_id="apr-test001",
            event_type="APPROVED",
            actor_id="aad-01",
            actor_name="Aarav",
            revision=1,
            note="Verified",
            created_at="2026-12-25T00:01:00+00:00",
        ),
    ]
    dispatched = build_decision_card(
        _sample_approval(ApprovalStatus.DISPATCHED),
        events,
        dispatch_receipt="outbox/apr-test001_rev1.json",
    )
    assert "Approved & Dispatched" in dispatched["body"][0]["text"]
    assert dispatched["body"][0]["color"] == "Good"

    rejected = build_decision_card(_sample_approval(ApprovalStatus.REJECTED), events)
    assert "Rejected (Not Sent)" in rejected["body"][0]["text"]
    assert rejected["body"][0]["color"] == "Attention"
