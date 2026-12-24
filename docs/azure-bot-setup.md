# Azure Bot Registration & Local Playground Guide

You do **not** need an Azure subscription or Microsoft 365 tenant to run the local harness or M365 Agents Playground. When you are ready to deploy to a real Microsoft Teams tenant, follow these steps.

## Option A: Local Testing with Microsoft 365 Agents Playground (No Tenant Required)

1. Start the agent locally on port `3978`:
   ```bash
   cp .env.example .env
   teams-deal-agent
   ```
2. Install and launch the [Microsoft 365 Agents Playground](https://learn.microsoft.com/en-us/microsoft-365/agents-sdk/test-with-toolkit-project) (formerly Teams App Test Tool):
   ```bash
   npx @microsoft/m365agentsplayground -e http://localhost:3978/api/messages -c msteams
   ```
3. Send `/diligence Project Meridian` in the Playground chat. You will receive the instant acknowledgement card, proactive progress updates, and the interactive Adaptive Card with **Approve & Send**, **Edit Draft**, and **Reject**.

> Bot Framework Emulator also works by opening `http://localhost:3978/api/messages` with blank App ID and App Password.

---

## Option B: Deploy to Microsoft Teams via Azure Bot Service

1. **Create an Azure Bot resource** in the Azure Portal:
   - Choose **Single Tenant** (recommended for internal finance/PE deal teams) or **User-Assigned Managed Identity**.
   - Note the generated **Microsoft App ID**, **Tenant ID**, and create a client secret (or federated credential).
2. **Expose `POST /api/messages` over HTTPS**:
   - Deploy the included `Dockerfile` inside your VPC / Azure Container Apps / AKS behind an HTTPS ingress pointing to `https://<your-bot-domain>/api/messages`.
   - Set that URL as the **Messaging endpoint** under **Azure Bot -> Configuration**.
3. **Enable the Microsoft Teams channel**:
   - Under **Azure Bot -> Channels**, click **Microsoft Teams** and enable it.
4. **Configure production MSAL authentication**:
   - Install `microsoft-agents-authentication-msal` and replace the local `AnonymousTokenProvider` in `src/teams_deal_agent/agent.py` with `MsalConnectionManager` using `MICROSOFT_APP_ID`, `MICROSOFT_APP_PASSWORD`, and `MICROSOFT_APP_TENANT_ID`.
   - Enable `jwt_authorization_middleware` from `microsoft_agents.hosting.aiohttp` on `/api/messages` so only signed Microsoft Bot Framework tokens are accepted.
5. **Wire `private-llm-gateway`**:
   - Set `LLM_MODE=gateway`, `LLM_BASE_URL=http://private-llm-gateway:8080/v1`, and `LLM_API_KEY=<per-user-key>` so confidential deal-room text stays inside your VPC on vLLM/Ollama or zero-retention Bedrock/Azure OpenAI.
6. **Package and sideload the Teams App**:
   - Copy `teams-manifest/manifest.json`, replace `{{TEAMS_APP_GUID}}`, `{{MICROSOFT_APP_ID}}`, and `{{BOT_DOMAIN}}`.
   - Zip `manifest.json`, `color.png`, and `outline.png` into `teams-deal-agent.zip`.
   - In Microsoft Teams, go to **Apps -> Manage your apps -> Upload a custom app** (or upload via Teams Admin Center).
