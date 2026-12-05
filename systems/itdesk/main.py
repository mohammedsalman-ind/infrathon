from datetime import date
from typing import Literal

import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from systems.itdesk import db, seed

app = FastAPI(title="ExitGuard IT Desk")


class Asset(BaseModel):
    asset_tag: str
    asset_type: Literal["laptop", "phone", "badge", "monitor"]
    model: str
    owner_email: str
    owner_name: str
    status: Literal["assigned", "returned", "lost"]
    assigned_on: date
    returned_on: date | None


class Ticket(BaseModel):
    ticket_id: str
    requester_email: str
    category: Literal["access", "hardware", "asset-return", "revoke-access", "other"]
    subject: str
    status: Literal["open", "in_progress", "resolved", "closed"]
    priority: str
    created_on: date
    updated_on: date


class NewTicket(BaseModel):
    requester_email: str = Field(min_length=1)
    category: Literal["access", "hardware", "asset-return", "revoke-access", "other"]
    subject: str = Field(min_length=1)
    description: str | None = None
    priority: str = "medium"


@app.get("/assets")
def list_assets(
    owner_email: str | None = None,
    status: str | None = None,
    asset_type: str | None = None,
    limit: int = 200,
) -> list[Asset]:
    """List asset tags, types, owner names, raw IT owner emails and return status. Filter by an IT owner email ignoring case and surrounding spaces, status (assigned, returned or lost), and asset type (laptop, phone, badge or monitor). A lost asset isn't listed as assigned. Use HR aliases to match alternate spellings of an email. Limit caps the number of records returned."""
    if limit < 1:
        raise HTTPException(422, "limit must be positive")
    return db.filtered(
        "assets", "asset_tag",
        (("owner_email", owner_email), ("status", status), ("asset_type", asset_type)),
        limit,
    )


@app.get("/tickets")
def list_tickets(
    requester_email: str | None = None,
    status: str | None = None,
    category: str | None = None,
    limit: int = 200,
) -> list[Ticket]:
    """List ticket IDs, requester emails, subjects and statuses. Filter by requester email ignoring case and surrounding spaces, exact status (open, in_progress, resolved or closed), or category (access, hardware, asset-return, revoke-access or other). Limit caps the number of records returned."""
    if limit < 1:
        raise HTTPException(422, "limit must be positive")
    return db.filtered(
        "tickets", "ticket_id",
        (("requester_email", requester_email), ("status", status), ("category", category)),
        limit,
    )


@app.post("/tickets", status_code=201)
def create_ticket(ticket: NewTicket) -> Ticket:
    """SIDE EFFECT: creates one open IT ticket and returns its ticket ID and fields. Supply the confirmed requester email, a category (access, hardware, asset-return, revoke-access or other), and a subject. Description is optional and priority defaults to medium. Check for an existing open ticket with the same requester and category before creating another one."""
    requester_email = ticket.requester_email.strip().lower()
    if not requester_email or not ticket.subject.strip():
        raise HTTPException(422, "Requester email and subject must not be blank")
    fields = ticket.model_dump()
    fields["requester_email"] = requester_email
    return db.open_ticket(fields)


@app.get("/health")
def get_health() -> dict:
    """Return the IT Desk process health for local operators."""
    return {"status": "ok", "service": "itdesk"}


@app.post("/admin/reset")
def reset_demo_data() -> dict:
    """SIDE EFFECT: replaces the IT demo database with synthetic assets, tickets and access records."""
    seed.seed()
    return {"status": "reset"}


@app.get("/admin/audit-log")
def get_audit_log() -> list[dict]:
    """Return IT Desk's synthetic ticket mutation history for local operators."""
    return db.filtered("audit_log", "id", ())


# <<LIVE_UPDATE_ROUTES>>


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8002)
