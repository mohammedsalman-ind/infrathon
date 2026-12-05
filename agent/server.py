"""Local web UI, SSE question endpoint and human approval API."""

import asyncio
from contextlib import suppress
import json
from pathlib import Path
import re

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from .config import ROOT, Settings
from .loop import Agent


_STATIC = Path(__file__).parent / "static"
_PASS_RATE = re.compile(r"^\*\*Pass rate:\*\*\s*(\d+(?:\.\d+)?)%", re.MULTILINE | re.IGNORECASE)


class QuestionRequest(BaseModel):
    question: str = Field(min_length=1, max_length=5000)


class ApprovalRequest(BaseModel):
    approved: list[str] = Field(max_length=100)


class Approvals:
    def __init__(self):
        self.pending: dict[str, tuple[asyncio.Future, set[str]]] = {}

    async def ask(self, plan: dict) -> list[str]:
        future = asyncio.get_running_loop().create_future()
        plan_id = plan["plan_id"]
        eligible = {item["id"] for item in plan["items"] if not item["duplicate"] and not item["blocked"]}
        self.pending[plan_id] = (future, eligible)
        try:
            return await future
        finally:
            self.pending.pop(plan_id, None)

    def decide(self, plan_id: str, approved: list[str]) -> None:
        pending = self.pending.get(plan_id)
        if pending is None or pending[0].done():
            raise HTTPException(404, "This plan is no longer pending.")
        future, eligible = pending
        if not set(approved) <= eligible:
            raise HTTPException(422, "Every selected item must be eligible for approval.")
        future.set_result(approved)


def create_app(settings: Settings | None = None, agent: Agent | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    agent = agent or Agent(settings)
    approvals = Approvals()
    app = FastAPI(title="ExitGuard")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(_STATIC / "index.html")

    @app.get("/api/status")
    def status():
        pass_rate = None
        try:
            content = (ROOT / "RESULTS.md").read_text(encoding="utf-8-sig")
            match = _PASS_RATE.search(content)
            if match:
                pass_rate = float(match.group(1))
        except OSError:
            pass
        return {"today": settings.today, "pass_rate": pass_rate}

    @app.post("/api/approvals/{plan_id}")
    async def approve(plan_id: str, body: ApprovalRequest):
        approvals.decide(plan_id, body.approved)
        return {"accepted": True}

    @app.post("/api/chat")
    async def chat(body: QuestionRequest):
        question = body.question.strip()
        if not question:
            raise HTTPException(422, "Enter a question first.")

        async def stream():
            messages: asyncio.Queue[dict | None] = asyncio.Queue()

            async def run():
                try:
                    await agent.run(question, emit=messages.put, approve=approvals.ask)
                finally:
                    messages.put_nowait(None)

            task = asyncio.create_task(run())
            try:
                while True:
                    try:
                        message = await asyncio.wait_for(messages.get(), timeout=12)
                    except TimeoutError:
                        yield ": keep-alive\n\n"
                        continue
                    if message is None:
                        break
                    yield f"event: {message['type']}\ndata: {json.dumps(message, ensure_ascii=False)}\n\n"
            finally:
                if not task.done():
                    task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

        return StreamingResponse(
            stream(), media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app


app = create_app()
