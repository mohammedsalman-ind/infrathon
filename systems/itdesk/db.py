from pathlib import Path

from systems.common import connect, database_path, demo_today

SCHEMA = """
CREATE TABLE IF NOT EXISTS assets (
    asset_tag TEXT PRIMARY KEY,
    asset_type TEXT NOT NULL,
    model TEXT NOT NULL,
    owner_email TEXT NOT NULL,
    owner_name TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('assigned', 'returned', 'lost')),
    assigned_on TEXT NOT NULL,
    returned_on TEXT
);
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id TEXT PRIMARY KEY,
    requester_email TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN ('access', 'hardware', 'asset-return', 'revoke-access', 'other')),
    subject TEXT NOT NULL,
    description TEXT,
    status TEXT NOT NULL CHECK (status IN ('open', 'in_progress', 'resolved', 'closed')),
    priority TEXT NOT NULL,
    created_on TEXT NOT NULL,
    updated_on TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS access_grants (
    grant_id TEXT PRIMARY KEY,
    email TEXT NOT NULL,
    system TEXT NOT NULL CHECK (system IN ('github', 'aws', 'slack', 'gworkspace', 'vpn', 'jira')),
    role TEXT NOT NULL,
    granted_on TEXT NOT NULL,
    last_used_on TEXT,
    status TEXT NOT NULL CHECK (status IN ('active', 'revoked'))
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY,
    action TEXT NOT NULL,
    ticket_id TEXT NOT NULL,
    recorded_on TEXT NOT NULL
);
"""


def filtered(
    table: str, key: str, filters: tuple[tuple[str, str | None], ...], limit: int = -1
) -> list[dict]:
    clauses = []
    values = []
    for column, value in filters:
        if value is not None:
            clauses.append(f"lower(trim({column})) = lower(trim(?))")
            values.append(value)
    where = " AND ".join(clauses) or "1"
    with connect(database_path("itdesk")) as connection:
        rows = connection.execute(
            f"SELECT * FROM {table} WHERE {where} ORDER BY {key} LIMIT ?",
            (*values, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def open_ticket(values: dict) -> dict:
    with connect(database_path("itdesk")) as connection:
        connection.execute("BEGIN IMMEDIATE")
        next_number = connection.execute(
            "SELECT coalesce(MAX(CAST(substr(ticket_id, 3) AS INTEGER)), 5000) + 1 FROM tickets"
        ).fetchone()[0]
        today = demo_today().isoformat()
        record = dict(
            values,
            ticket_id=f"T-{next_number}",
            status="open",
            created_on=today,
            updated_on=today,
        )
        connection.execute(
            """INSERT INTO tickets VALUES (
                :ticket_id, :requester_email, :category, :subject, :description,
                :status, :priority, :created_on, :updated_on
            )""",
            record,
        )
        connection.execute(
            "INSERT INTO audit_log (action, ticket_id, recorded_on) VALUES (?, ?, ?)",
            ("create_ticket", record["ticket_id"], today),
        )
    return record


def replace_all(path: Path, assets: list[dict], tickets: list[dict], grants: list[dict]) -> None:
    with connect(path, create=True) as connection:
        connection.executescript(SCHEMA)
        for table in ("assets", "tickets", "access_grants", "audit_log"):
            connection.execute(f"DELETE FROM {table}")
        connection.executemany(
            """INSERT INTO assets VALUES (
                :asset_tag, :asset_type, :model, :owner_email, :owner_name,
                :status, :assigned_on, :returned_on
            )""",
            assets,
        )
        connection.executemany(
            """INSERT INTO tickets VALUES (
                :ticket_id, :requester_email, :category, :subject, :description,
                :status, :priority, :created_on, :updated_on
            )""",
            tickets,
        )
        connection.executemany(
            """INSERT INTO access_grants VALUES (
                :grant_id, :email, :system, :role, :granted_on, :last_used_on, :status
            )""",
            grants,
        )
