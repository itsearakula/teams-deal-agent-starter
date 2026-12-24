"""aiohttp server exposing POST /api/messages for Teams & M365 Agents Playground."""

from __future__ import annotations

from dataclasses import asdict

from aiohttp import web
from dotenv import load_dotenv
from microsoft_agents.hosting.aiohttp import start_agent_process

from teams_deal_agent.agent import DealAgentBundle, build_deal_agent
from teams_deal_agent.config import Settings


def create_web_app(settings: Settings | None = None) -> tuple[web.Application, DealAgentBundle]:
    cfg = settings or Settings.from_env()
    bundle = build_deal_agent(cfg)

    web_app = web.Application()

    async def messages(req: web.Request) -> web.StreamResponse:
        resp = await start_agent_process(req, bundle.app, bundle.adapter)
        return resp if resp is not None else web.Response(status=200)

    async def health(_req: web.Request) -> web.Response:
        return web.json_response(
            {
                "status": "ok",
                "llm_mode": cfg.llm_mode,
                "llm_base_url": cfg.llm_base_url,
                "llm_model": cfg.llm_model,
                "jobs_tracked": len(bundle.job_runner.jobs),
            }
        )

    async def audit_list(_req: web.Request) -> web.Response:
        approvals = bundle.audit_store.list_approvals(limit=25)
        payload = [
            {
                **asdict(a),
                "status": a.status.value,
                "events": [asdict(e) for e in bundle.audit_store.get_audit_events(a.approval_id)],
            }
            for a in approvals
        ]
        return web.json_response({"approvals": payload})

    async def on_startup(_app: web.Application) -> None:
        await bundle.job_runner.start()

    async def on_cleanup(_app: web.Application) -> None:
        await bundle.job_runner.stop()

    web_app.router.add_post("/api/messages", messages)
    web_app.router.add_get("/health", health)
    web_app.router.add_get("/api/audit", audit_list)
    web_app.on_startup.append(on_startup)
    web_app.on_cleanup.append(on_cleanup)
    return web_app, bundle


def main() -> None:
    load_dotenv()
    cfg = Settings.from_env()
    web_app, _ = create_web_app(cfg)
    web.run_app(web_app, host=cfg.host, port=cfg.port)


if __name__ == "__main__":
    main()
