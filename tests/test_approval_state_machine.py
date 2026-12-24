"""Tests for the SQLite approval state machine and immutable audit ledger."""

from __future__ import annotations

import pytest

from teams_deal_agent.audit import (
    ApprovalStatus,
    ApprovalTransitionError,
    AuditStore,
)


def test_happy_path_edit_approve_dispatch(tmp_path):
    store = AuditStore(tmp_path / "audit.db")
    rec = store.create_approval(
        job_id="job-1",
        deal_name="Project Meridian",
        recipient_group="IC <ic@example.com>",
        subject="Draft Subject",
        draft_body="Initial body",
    )
    assert rec.status == ApprovalStatus.PENDING_REVIEW
    assert rec.revision == 1

    edited = store.edit_draft(
        rec.approval_id,
        new_body="Revised body with citation",
        new_subject="Revised Subject",
        actor_id="u1",
        actor_name="Analyst",
        note="Clarified revenue tie-out",
    )
    assert edited.revision == 2
    assert edited.status == ApprovalStatus.PENDING_REVIEW
    assert edited.subject == "Revised Subject"

    approved = store.approve(rec.approval_id, actor_id="u2", actor_name="Partner", note="Approved")
    assert approved.status == ApprovalStatus.APPROVED

    sent_payloads = []
    dispatched, receipt = store.dispatch_approved(
        rec.approval_id,
        lambda r: (sent_payloads.append(r.draft_body) or "outbox://msg-1"),
        actor_id="u2",
        actor_name="Partner",
    )
    assert dispatched.status == ApprovalStatus.DISPATCHED
    assert receipt == "outbox://msg-1"
    assert sent_payloads == ["Revised body with citation"]

    events = [e.event_type for e in store.get_audit_events(rec.approval_id)]
    assert events == ["CREATED", "EDITED", "APPROVED", "DISPATCHED"]


def test_unapproved_and_double_dispatch_are_blocked_and_logged(tmp_path):
    store = AuditStore(tmp_path / "audit.db")
    rec = store.create_approval(
        job_id="job-2",
        deal_name="Project Meridian",
        recipient_group="IC <ic@example.com>",
        subject="Draft",
        draft_body="Body",
    )

    with pytest.raises(ApprovalTransitionError):
        store.dispatch_approved(rec.approval_id, lambda _r: "should-not-send")

    store.approve(rec.approval_id, actor_id="u1", actor_name="Partner")
    store.dispatch_approved(rec.approval_id, lambda _r: "receipt-1")

    # Second dispatch attempt must fail (idempotency / no double send)
    with pytest.raises(ApprovalTransitionError):
        store.dispatch_approved(rec.approval_id, lambda _r: "receipt-2")

    events = [e.event_type for e in store.get_audit_events(rec.approval_id)]
    assert events == [
        "CREATED",
        "BLOCKED_DISPATCH",
        "APPROVED",
        "DISPATCHED",
        "BLOCKED_DISPATCH",
    ]


def test_rejected_cannot_be_edited_approved_or_dispatched(tmp_path):
    store = AuditStore(tmp_path / "audit.db")
    rec = store.create_approval(
        job_id="job-3",
        deal_name="Project Meridian",
        recipient_group="IC <ic@example.com>",
        subject="Draft",
        draft_body="Body",
    )
    rejected = store.reject(rec.approval_id, actor_id="u1", actor_name="Partner", note="Hold")
    assert rejected.status == ApprovalStatus.REJECTED

    with pytest.raises(ApprovalTransitionError):
        store.edit_draft(rec.approval_id, new_body="New", actor_id="u1", actor_name="Partner")
    with pytest.raises(ApprovalTransitionError):
        store.approve(rec.approval_id, actor_id="u1", actor_name="Partner")
    with pytest.raises(ApprovalTransitionError):
        store.dispatch_approved(rec.approval_id, lambda _r: "nope")


def test_empty_edit_raises_value_error(tmp_path):
    store = AuditStore(tmp_path / "audit.db")
    rec = store.create_approval(
        job_id="job-4",
        deal_name="Project Meridian",
        recipient_group="IC <ic@example.com>",
        subject="Draft",
        draft_body="Body",
    )
    with pytest.raises(ValueError):
        store.edit_draft(rec.approval_id, new_body="   ", actor_id="u1", actor_name="Partner")
