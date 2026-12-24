"""Runtime configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    """Configuration for teams-deal-agent-starter.

    LLM calls default to an OpenAI-compatible base URL designed for
    private-llm-gateway (/v1/chat/completions with per-user bearer keys).
    """

    llm_mode: str = "mock"  # "mock" | "gateway" | "openrouter"
    llm_base_url: str = "http://localhost:8080/v1"
    llm_api_key: str = ""
    llm_model: str = "qwen2.5:14b"
    free_only: bool = True
    gateway_approvals_enabled: bool = False
    gateway_admin_key: str = ""

    microsoft_app_id: str = ""
    microsoft_app_password: str = ""
    microsoft_app_tenant_id: str = ""

    host: str = "0.0.0.0"
    port: int = 3978

    audit_db_path: Path = Path("data/deal_agent.db")
    outbox_dir: Path = Path("outbox")
    default_dataroom_path: Path = Path("examples/synthetic-dataroom")

    @classmethod
    def from_env(cls) -> "Settings":
        mode = os.environ.get("LLM_MODE", "mock").strip().lower()
        base_url = os.environ.get("LLM_BASE_URL", "http://localhost:8080/v1").strip()
        api_key = os.environ.get("LLM_API_KEY", "").strip()
        if mode == "openrouter" and not api_key:
            api_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
            if base_url == "http://localhost:8080/v1":
                base_url = "https://openrouter.ai/api/v1"

        default_model = (
            "google/gemma-4-31b-it:free"
            if mode == "openrouter"
            else ("mock-deal-agent-v1" if mode == "mock" else "qwen2.5:14b")
        )
        model = os.environ.get("LLM_MODEL", default_model).strip()
        free_only = os.environ.get("FREE_ONLY", "true").strip().lower() not in ("0", "false", "no")
        gateway_approvals_enabled = os.environ.get("GATEWAY_APPROVALS_ENABLED", "false").strip().lower() in (
            "1",
            "true",
            "yes",
        )
        gateway_admin_key = os.environ.get("PLG_ADMIN_KEY", "").strip()

        return cls(
            llm_mode=mode,
            llm_base_url=base_url.rstrip("/"),
            llm_api_key=api_key,
            llm_model=model,
            free_only=free_only,
            gateway_approvals_enabled=gateway_approvals_enabled,
            gateway_admin_key=gateway_admin_key,
            microsoft_app_id=os.environ.get("MICROSOFT_APP_ID", "").strip(),
            microsoft_app_password=os.environ.get("MICROSOFT_APP_PASSWORD", "").strip(),
            microsoft_app_tenant_id=os.environ.get("MICROSOFT_APP_TENANT_ID", "").strip(),
            host=os.environ.get("HOST", "0.0.0.0").strip(),
            port=int(os.environ.get("PORT", "3978")),
            audit_db_path=Path(os.environ.get("AUDIT_DB_PATH", "data/deal_agent.db")),
            outbox_dir=Path(os.environ.get("OUTBOX_DIR", "outbox")),
            default_dataroom_path=Path(
                os.environ.get("DATAROOM_PATH", "examples/synthetic-dataroom")
            ),
        )
