# teams-deal-agent-starter

**A Microsoft Teams deal-diligence agent starter running on open models — with instant acknowledgement, background `dataroom-redflags` scans, proactive progress cards, `private-llm-gateway` integration, and an Adaptive Card human approval gate.**

[![CI](https://github.com/itsearakula/teams-deal-agent-starter/actions/workflows/ci.yml/badge.svg)](https://github.com/itsearakula/teams-deal-agent-starter/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![M365 Agents SDK](https://img.shields.io/badge/M365%20Agents%20SDK-1.11-5B5FC7.svg)](https://github.com/microsoft/Agents-for-python)
[![GitHub stars](https://img.shields.io/github/stars/itsearakula/teams-deal-agent-starter?style=flat)](https://github.com/itsearakula/teams-deal-agent-starter/stargazers)

![teams-deal-agent-starter demo](assets/demo.gif)

---

## Why this exists

Most Microsoft Teams AI bot tutorials break in two places the moment you put them in front of a real M&A, PE, or credit deal team:
1. **Webhook timeouts:** Teams expects `POST /api/messages` to respond in seconds, while reading a data room takes 30 seconds to several minutes.
2. **Uncontrolled outbound actions & cloud LLM leaks:** Confidential deal memos cannot be sent to public APIs or emailed out without an auditable human sign-off.

This starter solves both out of the box:
- **Instant acknowledgement (<100ms):** Replies immediately with a queued Job Card, then runs diligence on an `asyncio.Queue` worker pool.
- **Proactive progress cards:** Streams stage updates (`20% -> 55% -> 85% -> 100%`) back to Teams while [`dataroom-redflags`](https://github.com/itsearakula/dataroom-redflags) ingests documents, runs cross-document tie-outs, and verifies every verbatim citation.
- **Adaptive Card approval gate (Approve / Edit / Reject):** Nothing leaves the system unless a reviewer clicks **Approve & Send** on the Adaptive Card. Every creation, edit revision, approval, rejection, dispatch, and blocked-send attempt is recorded in SQLite — and optionally synced with [`private-llm-gateway`](https://github.com/itsearakula/private-llm-gateway)'s `/v1/approvals` API.
- **Zero-retention open-model routing:** All LLM calls go through a configurable OpenAI-compatible `/v1/chat/completions` base URL with per-user bearer keys, designed for `private-llm-gateway` (vLLM / Ollama / VPC Bedrock / Azure OpenAI). Includes an offline `mock` mode for tests and CI.

---

## Architecture & Flow

```mermaid
sequenceDiagram
    actor Analyst as Deal Analyst (Teams)
    participant Bot as M365 Agents SDK (/api/messages)
    participant Queue as Background Worker (asyncio.Queue)
    participant DR as dataroom-redflags
    participant GW as private-llm-gateway (/v1)
    participant Audit as SQLite Audit & Outbox

    Analyst->>Bot: /diligence Project Meridian
    Bot-->>Analyst: Instant Ack Card (job_id, 0%)
    Bot->>Queue: Enqueue diligence job

    Queue-->>Analyst: Proactive Progress Card (20% Ingesting)
    Queue->>DR: analyze_dataroom(path, llm_config)
    DR->>GW: POST /v1/chat/completions (Bearer plg_token)
    GW-->>DR: Extracted flags (zero retention)
    DR-->>Queue: Citation-verified Memo

    Queue-->>Analyst: Proactive Progress Card (85% Drafting IC email)
    Queue->>GW: POST /v1/chat/completions (draft cover email)
    opt GATEWAY_APPROVALS_ENABLED=true
        Queue->>GW: POST /v1/approvals (tool_name=send_email)
        GW-->>Queue: 201 { approval_id }
    end
    Queue->>Audit: Create ApprovalRecord (PENDING_REVIEW)
    Queue-->>Analyst: Adaptive Card (Approve / Edit / Reject)

    alt Reviewer clicks Edit Draft
        Analyst->>Bot: Action.Submit (action=edit, edited_body)
        Bot->>Audit: Increment revision + log EDITED
        Bot-->>Analyst: Updated Approval Card (Rev N+1)
    else Reviewer clicks Approve & Send
        Analyst->>Bot: Action.Submit (action=approve)
        opt GATEWAY_APPROVALS_ENABLED=true
            Bot->>GW: POST /v1/approvals/{id}/approve (X-Admin-Key)
        end
        Bot->>Audit: APPROVED -> dispatch once -> DISPATCHED
        Bot-->>Analyst: Decision Receipt Card + Audit Trail
    else Reviewer clicks Reject
        Analyst->>Bot: Action.Submit (action=reject)
        opt GATEWAY_APPROVALS_ENABLED=true
            Bot->>GW: POST /v1/approvals/{id}/deny (X-Admin-Key)
        end
        Bot->>Audit: REJECTED (outbound blocked)
        Bot-->>Analyst: Rejection Receipt Card
    end
```

### Approval Adaptive Card

![Approval Adaptive Card](assets/approval-card.png)

---

## Why Microsoft 365 Agents SDK (Python)?

- **M365 Agents SDK (`microsoft-agents-hosting-core` / `aiohttp` v1.11.0 GA)** is Microsoft's current successor to the legacy Bot Framework SDK v4 (`botbuilder-core`, now in maintenance/retirement path). It natively supports `AgentApplication`, `CloudAdapter`, proactive continuations, Adaptive Cards v1.5, and the local **Microsoft 365 Agents Playground**.
- **Why Python over TypeScript here:** Both the Python (`v1.11.0`) and JS/TS (`v1.10.2`) M365 Agents SDKs are GA. We chose Python because `dataroom-redflags` and most on-prem open-model finance pipelines (vLLM, Ollama, PDF/XLSX parsers) run in Python, letting the background worker call `analyze_dataroom()` directly in-process with zero cross-runtime glue while still serving the standard Teams `POST /api/messages` HTTP contract.

---

## Quickstart (30 Seconds, No Azure Tenant Needed)

### 1. Run the Local Teams Activity Harness

Simulates a full Teams conversation (user command -> instant ack -> background `dataroom-redflags` scan on the bundled synthetic 5-file **Project Meridian** data room -> proactive progress -> Edit -> Approve & Send -> outbox receipt & SQLite audit trail):

```bash
git clone https://github.com/itsearakula/teams-deal-agent-starter.git
cd teams-deal-agent-starter
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

python -m teams_deal_agent.harness
```

### 2. Run Interactively in Microsoft 365 Agents Playground

```bash
cp .env.example .env
teams-deal-agent
# In a second terminal:
npx @microsoft/m365agentsplayground -e http://localhost:3978/api/messages -c msteams
```

Send `/diligence Project Meridian` in the Playground chat to interact with the live Adaptive Cards.

### 3. Wire to `private-llm-gateway` (VPC / Docker Compose)

This starter is wired to [`private-llm-gateway`](https://github.com/itsearakula/private-llm-gateway)'s exact OpenAI-compatible + explicit approval API:
- **Chat completions:** `POST ${LLM_BASE_URL}/chat/completions` with `Authorization: Bearer plg_<token>` and `X-User-Id`.
- **Explicit outbound approvals (behind `GATEWAY_APPROVALS_ENABLED=true`):**
  1. On draft creation: `POST /v1/approvals` with `{"tool_name": "send_email", ...}` -> stores `gateway_approval_id`.
  2. On Teams **Approve & Send** / **Reject**: `POST /v1/approvals/{id}/approve` or `/deny` with `X-Admin-Key: <PLG_ADMIN_KEY>` and `{"resolved_by": "<teams-user>", "note": "..."}`.

```bash
LLM_MODE=gateway \
LLM_BASE_URL=http://localhost:8080/v1 \
LLM_API_KEY=plg_your_user_token \
LLM_MODEL=qwen2.5:14b \
GATEWAY_APPROVALS_ENABLED=true \
PLG_ADMIN_KEY=your_plg_admin_key \
teams-deal-agent
```

Or run with Docker Compose:

```bash
docker compose up --build
```

### 4. Deploy to a Real Microsoft Teams Tenant

See [`docs/azure-bot-setup.md`](docs/azure-bot-setup.md) and the ready-to-fill Teams App Manifest template in [`teams-manifest/manifest.json`](teams-manifest/manifest.json).

---

## Configuration

| Variable | Default | Description |
|---|---|---|
| `LLM_MODE` | `mock` | `mock` (offline/CI), `gateway` (`private-llm-gateway` / vLLM / Ollama), or `openrouter` (`:free` enforced) |
| `LLM_BASE_URL` | `http://localhost:8080/v1` | OpenAI-compatible base URL (`http://gateway:8080/v1` in Docker Compose) |
| `LLM_API_KEY` | `""` | Per-user bearer token (e.g. `plg_<token>`) |
| `LLM_MODEL` | `qwen2.5:14b` | Model ID routed by the gateway (or `:free` model on OpenRouter) |
| `FREE_ONLY` | `true` | Refuses paid OpenRouter models when `LLM_MODE=openrouter` |
| `GATEWAY_APPROVALS_ENABLED` | `false` | When `true`, syncs Teams approval cards with `private-llm-gateway` `/v1/approvals` |
| `PLG_ADMIN_KEY` | `""` | Admin key sent as `X-Admin-Key` to resolve `/v1/approvals/{id}/approve\|deny` |
| `AUDIT_DB_PATH` | `data/deal_agent.db` | SQLite path for approval records and immutable decision events |
| `OUTBOX_DIR` | `outbox` | Local JSON outbox for the safe default dispatcher (never sends real email) |
| `PORT` | `3978` | HTTP port for `POST /api/messages`, `GET /health`, and `GET /api/audit` |

---

## Tests

```bash
pytest -v
```

Covers Adaptive Card v1.5 schemas, the SQLite approval state machine (including double-dispatch and unapproved-send blocking), the `asyncio.Queue` background worker running `dataroom-redflags` on the synthetic data room, M365 Agents SDK message & card-submit handlers, `private-llm-gateway` `/v1/approvals` sync, and the `aiohttp` server endpoints.

---

## License

MIT — see [LICENSE](LICENSE). All included deal documents in `examples/synthetic-dataroom/` are 100% synthetic.

## Related repos

Private, auditable AI agents for finance and deal teams, by [Srinal Earakula](https://github.com/itsearakula).

**Safety rails**

- [agent-pay-guard](https://github.com/itsearakula/agent-pay-guard): Spend caps, approval holds, idempotency ledger and signed receipts for AI agents that move money.
- [dealroom-injection-bench](https://github.com/itsearakula/dealroom-injection-bench): Benchmark of whether AI models follow harmless hidden instructions planted in synthetic deal documents.
- [private-llm-gateway](https://github.com/itsearakula/private-llm-gateway): OpenAI-compatible proxy for private or client-owned models, with PII redaction, audit log, caps and approval hooks.

**Diligence**

- [deal-model-audit](https://github.com/itsearakula/deal-model-audit): One-command audit of Excel deal models: hardcoded cells, broken formulas, circular refs and balance sheets that don't balance.
- [dataroom-redflags](https://github.com/itsearakula/dataroom-redflags): Local open-model diligence agent that writes a red-flag memo with every flag cited to a source page.
- [india-dataroom-parser](https://github.com/itsearakula/india-dataroom-parser): Turns Indian deal-room files (GST, ITR, MCA, Tally, bank statements) into cited JSON/CSV with cross-checks.

**Infra**

- [box-sizer](https://github.com/itsearakula/box-sizer): Estimates how many finance users one DGX Spark, Mac Studio or rented GPU can serve, and the cost per seat.
- [teams-deal-agent-starter](https://github.com/itsearakula/teams-deal-agent-starter) (this repo): Starter kit for a Microsoft Teams deal agent on open models, with progress updates and approval cards.
