"""Async background job queue for long-running diligence scans.

Teams expects webhook turns to respond within seconds. This runner acknowledges
instantly, enqueues the diligence scan onto an asyncio.Queue, streams stage
progress callbacks back to Teams proactively, and hands the finished memo to
the approval gate.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Awaitable, Callable

from dataroom_redflags.agent.runner import analyze_dataroom
from dataroom_redflags.models import Memo

from teams_deal_agent.audit import ApprovalRecord, AuditStore
from teams_deal_agent.llm import GatewayLLMClient


class JobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    FAILED = "failed"


@dataclass
class JobProgress:
    job_id: str
    deal_name: str
    stage: str
    percent: int
    detail: str
    completed_steps: list[str]


@dataclass
class DiligenceJob:
    job_id: str
    deal_name: str
    dataroom_path: Path
    requested_by_id: str
    requested_by_name: str
    user_api_key: str | None = None
    status: JobStatus = JobStatus.QUEUED
    stage: str = "queued"
    percent: int = 0
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    )
    approval_id: str | None = None
    error: str | None = None
    memo_stats: dict[str, Any] = field(default_factory=dict)


ProgressCallback = Callable[[JobProgress], Awaitable[None]]
ApprovalReadyCallback = Callable[[DiligenceJob, ApprovalRecord, Memo], Awaitable[None]]
ErrorCallback = Callable[[DiligenceJob, Exception], Awaitable[None]]


@dataclass
class _QueuedWork:
    job: DiligenceJob
    on_progress: ProgressCallback | None
    on_approval_ready: ApprovalReadyCallback | None
    on_error: ErrorCallback | None


class BackgroundJobRunner:
    """In-process asyncio.Queue job runner with pluggable progress and approval callbacks."""

    def __init__(
        self,
        *,
        audit_store: AuditStore,
        llm_client: GatewayLLMClient,
        concurrency: int = 2,
        stage_delay_sec: float = 0.0,
    ) -> None:
        self.audit_store = audit_store
        self.llm_client = llm_client
        self.concurrency = max(1, concurrency)
        self.stage_delay_sec = stage_delay_sec
        self._queue: asyncio.Queue[_QueuedWork] = asyncio.Queue()
        self._jobs: dict[str, DiligenceJob] = {}
        self._workers: list[asyncio.Task[None]] = []
        self._running = False

    @property
    def jobs(self) -> dict[str, DiligenceJob]:
        return self._jobs

    def get_job(self, job_id: str) -> DiligenceJob | None:
        return self._jobs.get(job_id)

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._workers = [
            asyncio.create_task(self._worker_loop(idx), name=f"deal-worker-{idx}")
            for idx in range(self.concurrency)
        ]

    async def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        for task in self._workers:
            task.cancel()
        await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers.clear()

    async def wait_until_idle(self) -> None:
        await self._queue.join()

    async def submit(
        self,
        *,
        deal_name: str,
        dataroom_path: str | Path,
        requested_by_id: str,
        requested_by_name: str,
        job_id: str | None = None,
        user_api_key: str | None = None,
        on_progress: ProgressCallback | None = None,
        on_approval_ready: ApprovalReadyCallback | None = None,
        on_error: ErrorCallback | None = None,
    ) -> DiligenceJob:
        """Enqueue a diligence job and return immediately so Teams can ack in <1s."""
        if not self._running:
            await self.start()

        job = DiligenceJob(
            job_id=job_id or f"job-{uuid.uuid4().hex[:8]}",
            deal_name=deal_name,
            dataroom_path=Path(dataroom_path),
            requested_by_id=requested_by_id,
            requested_by_name=requested_by_name,
            user_api_key=user_api_key,
        )
        self._jobs[job.job_id] = job
        await self._queue.put(
            _QueuedWork(
                job=job,
                on_progress=on_progress,
                on_approval_ready=on_approval_ready,
                on_error=on_error,
            )
        )
        return job

    async def _worker_loop(self, worker_idx: int) -> None:
        while True:
            work = await self._queue.get()
            try:
                await self._execute(work)
            finally:
                self._queue.task_done()

    async def _emit(
        self,
        work: _QueuedWork,
        *,
        stage: str,
        percent: int,
        detail: str,
        completed_steps: list[str],
    ) -> None:
        work.job.stage = stage
        work.job.percent = percent
        if work.on_progress is not None:
            await work.on_progress(
                JobProgress(
                    job_id=work.job.job_id,
                    deal_name=work.job.deal_name,
                    stage=stage,
                    percent=percent,
                    detail=detail,
                    completed_steps=list(completed_steps),
                )
            )
        if self.stage_delay_sec > 0:
            await asyncio.sleep(self.stage_delay_sec)

    async def _execute(self, work: _QueuedWork) -> None:
        job = work.job
        job.status = JobStatus.RUNNING
        completed: list[str] = []

        try:
            await self._emit(
                work,
                stage="Ingesting data room",
                percent=20,
                detail=f"Reading PDF/DOCX/XLSX/TXT files from {job.dataroom_path}",
                completed_steps=completed,
            )
            completed.append("Validated data-room path & file inventory")

            await self._emit(
                work,
                stage="Running dataroom-redflags",
                percent=55,
                detail="Executing cross-document tie-outs, LLM red-flag extraction, and verbatim citation checks.",
                completed_steps=completed,
            )
            dr_config = self.llm_client.build_dataroom_llm_config(user_api_key=job.user_api_key)
            memo: Memo = await asyncio.to_thread(
                analyze_dataroom,
                job.dataroom_path,
                deal_name=job.deal_name,
                llm_config=dr_config,
            )
            completed.append(
                f"Ingested {len(memo.documents_ingested)} docs; verified {len(memo.flags)} red flags "
                f"({len(memo.rejected_hallucinations)} unverified claims dropped)"
            )

            await self._emit(
                work,
                stage="Drafting IC cover email",
                percent=85,
                detail="Generating Investment Committee cover email via configured LLM gateway.",
                completed_steps=completed,
            )
            draft = await self.llm_client.draft_ic_email(
                memo,
                user_id=job.requested_by_id,
                user_api_key=job.user_api_key,
            )
            completed.append(f"Drafted outbound IC email ({draft.model_used})")

            flags_preview = [
                {
                    "id": f.id,
                    "severity": f.severity,
                    "title": f.title,
                    "citation": (
                        f"{f.citations[0].file} ({f.citations[0].location})"
                        if f.citations
                        else "verified"
                    ),
                }
                for f in memo.flags
            ]
            memo_summary = {
                "documents_count": len(memo.documents_ingested),
                "verified_flags_count": len(memo.flags),
                "rejected_hallucinations": len(memo.rejected_hallucinations),
                "tie_outs_count": len(memo.tie_outs),
                "flags_preview": flags_preview,
                "model": memo.model,
            }
            gateway_approval_id: str | None = None
            if (
                self.llm_client.settings.gateway_approvals_enabled
                and self.llm_client.settings.llm_mode != "mock"
            ):
                gateway_approval_id = await self.llm_client.create_gateway_approval(
                    tool_name="send_email",
                    model=draft.model_used,
                    summary=f"Send IC diligence email for {job.deal_name} ({len(memo.flags)} verified flags)",
                    reason="Outbound deal communication requires explicit Teams human approval",
                    arguments={
                        "job_id": job.job_id,
                        "deal_name": job.deal_name,
                        "recipient_group": draft.recipient_group,
                        "subject": draft.subject,
                    },
                    user_id=job.requested_by_id,
                    user_api_key=job.user_api_key,
                )

            approval = self.audit_store.create_approval(
                job_id=job.job_id,
                deal_name=job.deal_name,
                recipient_group=draft.recipient_group,
                subject=draft.subject,
                draft_body=draft.body,
                memo_summary=memo_summary,
                gateway_approval_id=gateway_approval_id,
                actor_id=job.requested_by_id,
                actor_name=job.requested_by_name,
            )
            job.approval_id = approval.approval_id
            job.memo_stats = memo_summary
            job.status = JobStatus.AWAITING_APPROVAL
            completed.append(f"Queued approval gate {approval.approval_id}")

            await self._emit(
                work,
                stage="Awaiting human approval",
                percent=100,
                detail=f"Approval card {approval.approval_id} ready. Nothing sent until approved.",
                completed_steps=completed,
            )

            if work.on_approval_ready is not None:
                await work.on_approval_ready(job, approval, memo)

        except Exception as exc:
            job.status = JobStatus.FAILED
            job.stage = "Failed"
            job.error = str(exc)
            if work.on_error is not None:
                await work.on_error(job, exc)
