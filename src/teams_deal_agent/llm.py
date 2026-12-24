"""OpenAI-compatible LLM client built for private-llm-gateway + offline mock mode."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from dataroom_redflags.agent.llm import LLMConfig as DataroomLLMConfig
from dataroom_redflags.models import Memo

from teams_deal_agent.config import Settings


@dataclass(frozen=True)
class DraftedOutbound:
    """An outbound artifact (IC cover email / memo) that requires human approval."""

    subject: str
    recipient_group: str
    body: str
    model_used: str


class GatewayLLMClient:
    """Calls any OpenAI-compatible /v1/chat/completions endpoint (e.g. private-llm-gateway).

    Supports per-user bearer keys and X-User-Id attribution headers for gateway
    audit logs, plus an offline deterministic mock mode for tests and CI.
    """

    def __init__(self, settings: Settings, http_client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self._http = http_client

    def build_dataroom_llm_config(self, user_api_key: str | None = None) -> DataroomLLMConfig:
        """Build a dataroom-redflags LLMConfig aligned with the starter's gateway settings."""
        if self.settings.llm_mode == "mock":
            return DataroomLLMConfig(backend="mock", model="mock-deterministic-v1")
        if self.settings.llm_mode == "openrouter":
            self._enforce_free_guard(self.settings.llm_model)
            return DataroomLLMConfig(
                backend="openrouter",
                model=self.settings.llm_model,
                base_url=self.settings.llm_base_url,
                api_key=user_api_key or self.settings.llm_api_key,
                free_only=self.settings.free_only,
            )
        return DataroomLLMConfig(
            backend="openai-compat",
            model=self.settings.llm_model,
            base_url=self.settings.llm_base_url,
            api_key=user_api_key or self.settings.llm_api_key,
            free_only=False,
        )

    def _enforce_free_guard(self, model: str) -> None:
        is_openrouter = (
            self.settings.llm_mode == "openrouter"
            or "openrouter.ai" in self.settings.llm_base_url.lower()
        )
        if is_openrouter and self.settings.free_only and not model.endswith(":free"):
            raise ValueError(
                f"Refusing non-free OpenRouter model '{model}' while FREE_ONLY=true. "
                "Use a ':free' model or route through private-llm-gateway."
            )

    def build_headers(self, user_id: str, user_api_key: str | None = None) -> dict[str, str]:
        """Build HTTP headers expected by private-llm-gateway / OpenAI-compatible proxies."""
        key = user_api_key or self.settings.llm_api_key
        headers = {
            "Content-Type": "application/json",
            "X-User-Id": user_id,
            "X-Client-App": "teams-deal-agent-starter",
        }
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    async def chat_completion(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        user_id: str = "teams-user",
        user_api_key: str | None = None,
        temperature: float = 0.1,
        max_tokens: int = 700,
    ) -> str:
        """Send a chat completion request to /v1/chat/completions."""
        if self.settings.llm_mode == "mock":
            return f"[mock:{self.settings.llm_model}] {user_prompt[:240]}"

        self._enforce_free_guard(self.settings.llm_model)
        url = f"{self.settings.llm_base_url}/chat/completions"
        payload: dict[str, Any] = {
            "model": self.settings.llm_model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        headers = self.build_headers(user_id=user_id, user_api_key=user_api_key)

        if self._http is not None:
            resp = await self._http.post(url, json=payload, headers=headers, timeout=60.0)
            resp.raise_for_status()
            data = resp.json()
        else:
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(url, json=payload, headers=headers)
                resp.raise_for_status()
                data = resp.json()

        return data["choices"][0]["message"]["content"].strip()

    async def draft_ic_email(
        self,
        memo: Memo,
        *,
        user_id: str = "teams-user",
        user_api_key: str | None = None,
    ) -> DraftedOutbound:
        """Draft an Investment Committee cover email summarizing verified red flags."""
        subject = f"[IC Diligence Draft] {memo.deal_name}: {len(memo.flags)} Verified Red Flags"
        recipient_group = "Investment Committee <ic-review@synthetic-fund.example>"

        if self.settings.llm_mode == "mock":
            lines = [
                "Team,",
                "",
                f"Completed automated diligence scan of {memo.deal_name} "
                f"({len(memo.documents_ingested)} files ingested, "
                f"{len(memo.flags)} citation-verified red flags, "
                f"{len(memo.rejected_hallucinations)} unverified claims dropped).",
                "",
                "Key Verified Findings:",
            ]
            for idx, flag in enumerate(memo.flags[:5], start=1):
                cite = (
                    f"{flag.citations[0].file} ({flag.citations[0].location})"
                    if flag.citations
                    else "unattributed"
                )
                lines.append(f"{idx}. [{flag.severity.upper()}] {flag.title} -- Source: {cite}")
            lines.extend(
                [
                    "",
                    "Recommended next step: Request seller reconciliation on tie-out variances "
                    "and written customer consent terms before IC sign-off.",
                    "",
                    "(Generated via teams-deal-agent-starter; held at human approval gate.)",
                ]
            )
            return DraftedOutbound(
                subject=subject,
                recipient_group=recipient_group,
                body="\n".join(lines),
                model_used=self.settings.llm_model,
            )

        flag_bullets = "\n".join(
            f"- [{f.severity.upper()}] {f.title}: {f.summary} "
            f"(cite: {f.citations[0].file} {f.citations[0].location})"
            for f in memo.flags[:6]
            if f.citations
        )
        system_prompt = (
            "You are a concise private equity due diligence analyst. Draft a factual, "
            "plain-text Investment Committee cover email summarizing ONLY the verified red flags "
            "provided. Preserve exact file citations and never invent figures."
        )
        user_prompt = (
            f"Deal: {memo.deal_name}\n"
            f"Documents ingested: {len(memo.documents_ingested)}\n"
            f"Verified flags ({len(memo.flags)}):\n{flag_bullets}\n\n"
            "Write a short IC cover email body (under 180 words)."
        )
        body = await self.chat_completion(
            system_prompt,
            user_prompt,
            user_id=user_id,
            user_api_key=user_api_key,
        )
        return DraftedOutbound(
            subject=subject,
            recipient_group=recipient_group,
            body=body,
            model_used=self.settings.llm_model,
        )

    async def create_gateway_approval(
        self,
        *,
        tool_name: str,
        model: str,
        summary: str,
        reason: str,
        arguments: dict[str, Any],
        user_id: str = "teams-user",
        user_api_key: str | None = None,
    ) -> str:
        """Create an explicit approval record in private-llm-gateway (POST /v1/approvals)."""
        url = f"{self.settings.llm_base_url}/approvals"
        payload = {
            "tool_name": tool_name,
            "model": model,
            "summary": summary,
            "reason": reason,
            "arguments": arguments,
        }
        headers = self.build_headers(user_id=user_id, user_api_key=user_api_key)
        if self._http is not None:
            resp = await self._http.post(url, json=payload, headers=headers, timeout=30.0)
            resp.raise_for_status()
            data = resp.json()
        else:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(url, json=payload, headers=headers)
                resp.raise_for_status()
                data = resp.json()
        return str(data["approval_id"])

    async def resolve_gateway_approval(
        self,
        gateway_approval_id: str,
        *,
        decision: str,
        resolved_by: str,
        note: str = "",
        user_api_key: str | None = None,
    ) -> dict[str, Any]:
        """Resolve an approval in private-llm-gateway (POST /v1/approvals/{id}/approve or /deny)."""
        if decision not in ("approve", "deny"):
            raise ValueError(f"Unsupported gateway approval decision: '{decision}'")
        url = f"{self.settings.llm_base_url}/approvals/{gateway_approval_id}/{decision}"
        headers = self.build_headers(user_id=resolved_by, user_api_key=user_api_key)
        if self.settings.gateway_admin_key:
            headers["X-Admin-Key"] = self.settings.gateway_admin_key
        payload = {"resolved_by": resolved_by, "note": note}
        if self._http is not None:
            resp = await self._http.post(url, json=payload, headers=headers, timeout=30.0)
            resp.raise_for_status()
            return resp.json()
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            return resp.json()

    async def get_gateway_approval(
        self,
        gateway_approval_id: str,
        *,
        user_id: str = "teams-user",
        user_api_key: str | None = None,
    ) -> dict[str, Any]:
        """Fetch an approval record from private-llm-gateway (GET /v1/approvals/{id})."""
        url = f"{self.settings.llm_base_url}/approvals/{gateway_approval_id}"
        headers = self.build_headers(user_id=user_id, user_api_key=user_api_key)
        if self._http is not None:
            resp = await self._http.get(url, headers=headers, timeout=30.0)
            resp.raise_for_status()
            return resp.json()
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(url, headers=headers)
            resp.raise_for_status()
            return resp.json()
