"""SQLite-backed approval state machine and immutable audit ledger.

Hard rule: no drafted email or memo may leave the system unless its state is
explicitly APPROVED by a human reviewer. Every create, edit, approve, reject,
dispatch, or blocked-dispatch attempt is logged.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable


class ApprovalStatus(str, Enum):
    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    DISPATCHED = "dispatched"


class ApprovalTransitionError(RuntimeError):
    """Raised when an invalid state transition or unapproved dispatch is attempted."""


@dataclass(frozen=True)
class ApprovalRecord:
    approval_id: str
    job_id: str
    deal_name: str
    recipient_group: str
    subject: str
    draft_body: str
    status: ApprovalStatus
    revision: int
    created_at: str
    updated_at: str
    decided_by: str | None = None
    decision_note: str | None = None
    memo_summary: dict[str, Any] | None = None
    gateway_approval_id: str | None = None


@dataclass(frozen=True)
class AuditEvent:
    event_id: int
    approval_id: str
    event_type: str
    actor_id: str
    actor_name: str
    revision: int
    note: str
    created_at: str


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class AuditStore:
    """Durable SQLite store for approval records and immutable decision audit logs."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS approvals (
                    approval_id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL,
                    deal_name TEXT NOT NULL,
                    recipient_group TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    draft_body TEXT NOT NULL,
                    status TEXT NOT NULL,
                    revision INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    decided_by TEXT,
                    decision_note TEXT,
                    memo_summary_json TEXT,
                    gateway_approval_id TEXT
                );

                CREATE TABLE IF NOT EXISTS audit_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    approval_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    actor_id TEXT NOT NULL,
                    actor_name TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    note TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (approval_id) REFERENCES approvals(approval_id)
                );
                """
            )

    def create_approval(
        self,
        *,
        job_id: str,
        deal_name: str,
        recipient_group: str,
        subject: str,
        draft_body: str,
        memo_summary: dict[str, Any] | None = None,
        gateway_approval_id: str | None = None,
        actor_id: str = "system",
        actor_name: str = "teams-deal-agent",
    ) -> ApprovalRecord:
        approval_id = f"apr-{uuid.uuid4().hex[:10]}"
        now = _utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO approvals (
                    approval_id, job_id, deal_name, recipient_group, subject,
                    draft_body, status, revision, created_at, updated_at, memo_summary_json, gateway_approval_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
                """,
                (
                    approval_id,
                    job_id,
                    deal_name,
                    recipient_group,
                    subject,
                    draft_body,
                    ApprovalStatus.PENDING_REVIEW.value,
                    now,
                    now,
                    json.dumps(memo_summary or {}),
                    gateway_approval_id,
                ),
            )
            self._append_event(
                conn,
                approval_id=approval_id,
                event_type="CREATED",
                actor_id=actor_id,
                actor_name=actor_name,
                revision=1,
                note=f"Draft created for {deal_name}; held at approval gate.",
                created_at=now,
            )
        return self.get_approval(approval_id)

    def get_approval(self, approval_id: str) -> ApprovalRecord:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)
            ).fetchone()
        if row is None:
            raise KeyError(f"Unknown approval_id: {approval_id}")
        return self._row_to_record(row)

    def list_approvals(self, limit: int = 25) -> list[ApprovalRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM approvals ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def get_audit_events(self, approval_id: str) -> list[AuditEvent]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_events WHERE approval_id = ? ORDER BY event_id ASC",
                (approval_id,),
            ).fetchall()
        return [
            AuditEvent(
                event_id=r["event_id"],
                approval_id=r["approval_id"],
                event_type=r["event_type"],
                actor_id=r["actor_id"],
                actor_name=r["actor_name"],
                revision=r["revision"],
                note=r["note"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def edit_draft(
        self,
        approval_id: str,
        *,
        new_body: str,
        actor_id: str,
        actor_name: str,
        note: str = "",
        new_subject: str | None = None,
    ) -> ApprovalRecord:
        record = self.get_approval(approval_id)
        if record.status != ApprovalStatus.PENDING_REVIEW:
            raise ApprovalTransitionError(
                f"Cannot edit approval {approval_id} in state '{record.status.value}'."
            )
        cleaned = new_body.strip()
        if not cleaned:
            raise ValueError("Edited draft body cannot be empty.")

        new_rev = record.revision + 1
        now = _utc_now()
        subject = (new_subject or record.subject).strip()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE approvals
                SET draft_body = ?, subject = ?, revision = ?, updated_at = ?, decision_note = ?
                WHERE approval_id = ?
                """,
                (cleaned, subject, new_rev, now, note or "Draft edited", approval_id),
            )
            self._append_event(
                conn,
                approval_id=approval_id,
                event_type="EDITED",
                actor_id=actor_id,
                actor_name=actor_name,
                revision=new_rev,
                note=note or f"Draft edited to revision {new_rev}.",
                created_at=now,
            )
        return self.get_approval(approval_id)

    def approve(
        self,
        approval_id: str,
        *,
        actor_id: str,
        actor_name: str,
        note: str = "",
    ) -> ApprovalRecord:
        record = self.get_approval(approval_id)
        if record.status != ApprovalStatus.PENDING_REVIEW:
            raise ApprovalTransitionError(
                f"Cannot approve {approval_id}: current state is '{record.status.value}'."
            )
        now = _utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE approvals
                SET status = ?, updated_at = ?, decided_by = ?, decision_note = ?
                WHERE approval_id = ?
                """,
                (
                    ApprovalStatus.APPROVED.value,
                    now,
                    f"{actor_name} ({actor_id})",
                    note or "Approved in Teams",
                    approval_id,
                ),
            )
            self._append_event(
                conn,
                approval_id=approval_id,
                event_type="APPROVED",
                actor_id=actor_id,
                actor_name=actor_name,
                revision=record.revision,
                note=note or "Approved via Adaptive Card.",
                created_at=now,
            )
        return self.get_approval(approval_id)

    def reject(
        self,
        approval_id: str,
        *,
        actor_id: str,
        actor_name: str,
        note: str = "",
    ) -> ApprovalRecord:
        record = self.get_approval(approval_id)
        if record.status != ApprovalStatus.PENDING_REVIEW:
            raise ApprovalTransitionError(
                f"Cannot reject {approval_id}: current state is '{record.status.value}'."
            )
        now = _utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE approvals
                SET status = ?, updated_at = ?, decided_by = ?, decision_note = ?
                WHERE approval_id = ?
                """,
                (
                    ApprovalStatus.REJECTED.value,
                    now,
                    f"{actor_name} ({actor_id})",
                    note or "Rejected in Teams",
                    approval_id,
                ),
            )
            self._append_event(
                conn,
                approval_id=approval_id,
                event_type="REJECTED",
                actor_id=actor_id,
                actor_name=actor_name,
                revision=record.revision,
                note=note or "Rejected via Adaptive Card; outbound send blocked.",
                created_at=now,
            )
        return self.get_approval(approval_id)

    def dispatch_approved(
        self,
        approval_id: str,
        dispatcher: Callable[[ApprovalRecord], str],
        *,
        actor_id: str = "system",
        actor_name: str = "outbound-gate",
    ) -> tuple[ApprovalRecord, str]:
        """Execute outbound delivery ONLY if approval status is APPROVED (never twice)."""
        record = self.get_approval(approval_id)
        now = _utc_now()
        if record.status != ApprovalStatus.APPROVED:
            with self._connect() as conn:
                self._append_event(
                    conn,
                    approval_id=approval_id,
                    event_type="BLOCKED_DISPATCH",
                    actor_id=actor_id,
                    actor_name=actor_name,
                    revision=record.revision,
                    note=f"Blocked outbound dispatch from state '{record.status.value}'.",
                    created_at=now,
                )
            raise ApprovalTransitionError(
                f"Outbound blocked: approval {approval_id} is '{record.status.value}', not 'approved'."
            )

        receipt = dispatcher(record)
        with self._connect() as conn:
            conn.execute(
                "UPDATE approvals SET status = ?, updated_at = ? WHERE approval_id = ?",
                (ApprovalStatus.DISPATCHED.value, now, approval_id),
            )
            self._append_event(
                conn,
                approval_id=approval_id,
                event_type="DISPATCHED",
                actor_id=actor_id,
                actor_name=actor_name,
                revision=record.revision,
                note=f"Dispatched after approval. Receipt: {receipt}",
                created_at=now,
            )
        return self.get_approval(approval_id), receipt

    @staticmethod
    def _append_event(
        conn: sqlite3.Connection,
        *,
        approval_id: str,
        event_type: str,
        actor_id: str,
        actor_name: str,
        revision: int,
        note: str,
        created_at: str,
    ) -> None:
        conn.execute(
            """
            INSERT INTO audit_events (
                approval_id, event_type, actor_id, actor_name, revision, note, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (approval_id, event_type, actor_id, actor_name, revision, note, created_at),
        )

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> ApprovalRecord:
        summary = json.loads(row["memo_summary_json"] or "{}")
        return ApprovalRecord(
            approval_id=row["approval_id"],
            job_id=row["job_id"],
            deal_name=row["deal_name"],
            recipient_group=row["recipient_group"],
            subject=row["subject"],
            draft_body=row["draft_body"],
            status=ApprovalStatus(row["status"]),
            revision=int(row["revision"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            decided_by=row["decided_by"],
            decision_note=row["decision_note"],
            memo_summary=summary,
            gateway_approval_id=row["gateway_approval_id"],
        )
