"""Read-only ground truth derived directly from the two legacy databases."""

from __future__ import annotations

from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import date, timedelta
import json
import os
from pathlib import Path
import sqlite3


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TODAY = "2026-12-05"
UNRESOLVED = frozenset({"open", "in_progress"})


def normalize_email(email: str) -> str:
    return email.strip().lower()


def read_rows(database: Path, statement: str) -> list[sqlite3.Row]:
    with closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        return connection.execute(statement).fetchall()


@dataclass(frozen=True)
class Employee:
    employee_id: str
    full_name: str
    work_email: str
    email_aliases: tuple[str, ...]
    department: str
    status: str
    last_working_day: date | None

    @property
    def emails(self) -> frozenset[str]:
        return frozenset(map(normalize_email, (self.work_email, *self.email_aliases)))


@dataclass(frozen=True)
class Asset:
    asset_tag: str
    asset_type: str
    owner_email: str
    owner_name: str
    status: str


@dataclass(frozen=True)
class Ticket:
    ticket_id: str
    requester_email: str
    status: str
    category: str
    subject: str


@dataclass(frozen=True)
class Grant:
    grant_id: str
    email: str
    system: str
    status: str
    last_used_on: date | None


def optional_date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


@dataclass(frozen=True)
class Oracle:
    today: date
    employees: tuple[Employee, ...]
    assets: tuple[Asset, ...]
    tickets: tuple[Ticket, ...]
    grants: tuple[Grant, ...]

    @classmethod
    def load(cls, data_dir: Path, today: str | date) -> Oracle:
        hrms = database_path(data_dir, "HRMS_DB_PATH", "hrms.db")
        itdesk = database_path(data_dir, "ITDESK_DB_PATH", "itdesk.db")
        employees = read_rows(
            hrms,
            """SELECT employee_id, full_name, work_email, email_aliases,
                      department, status, last_working_day FROM employees""",
        )
        assets = read_rows(itdesk, "SELECT asset_tag, asset_type, owner_email, owner_name, status FROM assets")
        grants = read_rows(itdesk, "SELECT grant_id, email, system, status, last_used_on FROM access_grants")
        return cls(
            today=date.fromisoformat(today) if isinstance(today, str) else today,
            employees=tuple(
                Employee(
                    row["employee_id"], row["full_name"], row["work_email"],
                    tuple(json.loads(row["email_aliases"])), row["department"],
                    row["status"], optional_date(row["last_working_day"]),
                )
                for row in employees
            ),
            assets=tuple(Asset(**dict(row)) for row in assets),
            tickets=read_tickets(itdesk),
            grants=tuple(
                Grant(row["grant_id"], row["email"], row["system"], row["status"], optional_date(row["last_used_on"]))
                for row in grants
            ),
        )

    def leavers(self, *, recent_days: int | None = None, older_than: int | None = None) -> tuple[Employee, ...]:
        active_emails = {normalize_email(person.work_email) for person in self.employees if person.status == "active"}
        return tuple(
            person for person in self.employees
            if person.status == "exited"
            and person.last_working_day is not None
            and person.last_working_day <= self.today
            and normalize_email(person.work_email) not in active_emails
            and (recent_days is None or person.last_working_day >= self.today - timedelta(days=recent_days))
            and (older_than is None or person.last_working_day < self.today - timedelta(days=older_than))
        )

    def on_notice(self, *, within_days: int | None = None) -> tuple[Employee, ...]:
        return tuple(
            person for person in self.employees
            if person.last_working_day is not None
            and person.last_working_day > self.today
            and (within_days is None or person.last_working_day <= self.today + timedelta(days=within_days))
        )

    def assigned_assets(self, person: Employee, *, asset_type: str | None = None) -> tuple[Asset, ...]:
        return tuple(
            asset for asset in self.assets
            if asset.status == "assigned"
            and normalize_email(asset.owner_email) in person.emails
            and (asset_type is None or asset.asset_type == asset_type)
        )

    def open_tickets(self, person: Employee) -> tuple[Ticket, ...]:
        return tuple(
            ticket for ticket in self.tickets
            if ticket.status in UNRESOLVED and normalize_email(ticket.requester_email) in person.emails
        )

    def active_grants(self, person: Employee, *, systems: frozenset[str] | None = None) -> tuple[Grant, ...]:
        return tuple(
            grant for grant in self.grants
            if grant.status == "active"
            and normalize_email(grant.email) in person.emails
            and (systems is None or grant.system in systems)
        )

    def unverifiable_assets(self) -> tuple[Asset, ...]:
        known_emails = {email for person in self.employees for email in person.emails}
        return tuple(
            asset for asset in self.assets
            if asset.status == "assigned" and normalize_email(asset.owner_email) not in known_emails
        )

    def assigned_by_type(self) -> Counter[str]:
        return Counter(asset.asset_type for asset in self.assets if asset.status == "assigned")


def read_tickets(database: Path) -> tuple[Ticket, ...]:
    rows = read_rows(database, "SELECT ticket_id, requester_email, status, category, subject FROM tickets")
    return tuple(Ticket(**dict(row)) for row in rows)


def evaluation_data_dir() -> Path:
    return (ROOT / os.environ.get("EXITGUARD_DATA_DIR", "data")).resolve()


def database_path(data_dir: Path, environment_key: str, default_name: str) -> Path:
    override = os.environ.get(environment_key)
    return (ROOT / override).resolve() if override else data_dir / default_name
