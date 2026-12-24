"""Tests for the async background job runner and dataroom-redflags integration."""

from __future__ import annotations

from pathlib import Path
import pytest

from teams_deal_agent.audit import ApprovalStatus, AuditStore
from teams_deal_agent.config import Settings
from teams_deal_agent.jobs import BackgroundJobRunner, JobProgress, JobStatus
from teams_deal_agent.llm import GatewayLLMClient


SYNTHETIC_DATAROOM = Path(__file__).resolve().parent.parent / "examples" / "synthetic-dataroom"


@pytest.mark.asyncio
async def test_background_job_runs_dataroom_redflags_and_emits_progress(tmp_path):
    settings = Settings(llm_mode="mock", audit_db_path=tmp_path / "audit.db")
    store = AuditStore(settings.audit_db_path)
    llm = GatewayLLMClient(settings)
    runner = BackgroundJobRunner(audit_store=store, llm_client=llm)

    progress_events: list[JobProgress] = []
    ready_calls: list[tuple[str, str, int]] = []

    async def on_progress(p: JobProgress) -> None:
        progress_events.append(p)

    async def on_ready(job, approval, memo) -> None:
        ready_calls.append((job.job_id, approval.approval_id, len(memo.flags)))

    await runner.start()
    try:
        job = await runner.submit(
            deal_name="Project Meridian",
            dataroom_path=SYNTHETIC_DATAROOM,
            requested_by_id="u1",
            requested_by_name="Analyst",
            on_progress=on_progress,
            on_approval_ready=on_ready,
        )
        assert job.job_id.startswith("job-")
        await runner.wait_until_idle()

        assert job.status == JobStatus.AWAITING_APPROVAL
        assert job.approval_id is not None
        assert [p.percent for p in progress_events] == [20, 55, 85, 100]
        assert len(ready_calls) == 1
        assert ready_calls[0][2] >= 2  # Verified flags from synthetic Project Meridian

        approval = store.get_approval(job.approval_id)
        assert approval.status == ApprovalStatus.PENDING_REVIEW
        assert "Project Meridian" in approval.subject
    finally:
        await runner.stop()


@pytest.mark.asyncio
async def test_background_job_reports_error_on_missing_dataroom(tmp_path):
    settings = Settings(llm_mode="mock", audit_db_path=tmp_path / "audit.db")
    store = AuditStore(settings.audit_db_path)
    llm = GatewayLLMClient(settings)
    runner = BackgroundJobRunner(audit_store=store, llm_client=llm)

    errors: list[Exception] = []

    async def on_error(_job, exc: Exception) -> None:
        errors.append(exc)

    await runner.start()
    try:
        job = await runner.submit(
            deal_name="Missing Deal",
            dataroom_path=tmp_path / "does-not-exist",
            requested_by_id="u1",
            requested_by_name="Analyst",
            on_error=on_error,
        )
        await runner.wait_until_idle()
        assert job.status == JobStatus.FAILED
        assert job.error is not None
        assert len(errors) == 1
    finally:
        await runner.stop()
