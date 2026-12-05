import json
from pathlib import Path

from systems.common import connect, database_path

SCHEMA = """
CREATE TABLE IF NOT EXISTS employees (
    employee_id TEXT PRIMARY KEY,
    full_name TEXT NOT NULL,
    work_email TEXT NOT NULL,
    email_aliases TEXT NOT NULL,
    department TEXT NOT NULL,
    manager_id TEXT,
    status TEXT NOT NULL CHECK (status IN ('active', 'notice', 'exited')),
    hire_date TEXT NOT NULL,
    notice_date TEXT,
    last_working_day TEXT,
    exit_type TEXT,
    rehire_of TEXT
)
"""


def employees(where: str = "1", values: tuple = (), limit: int = -1) -> list[dict]:
    with connect(database_path("hrms")) as connection:
        rows = connection.execute(
            f"SELECT * FROM employees WHERE {where} ORDER BY employee_id LIMIT ?",
            (*values, limit),
        ).fetchall()
    return [dict(row, email_aliases=json.loads(row["email_aliases"])) for row in rows]


def replace_all(path: Path, rows: list[dict]) -> None:
    with connect(path, create=True) as connection:
        connection.execute(SCHEMA)
        connection.execute("DELETE FROM employees")
        connection.executemany(
            """INSERT INTO employees VALUES (
                :employee_id, :full_name, :work_email, :email_aliases, :department,
                :manager_id, :status, :hire_date, :notice_date, :last_working_day,
                :exit_type, :rehire_of
            )""",
            (dict(row, email_aliases=json.dumps(row["email_aliases"])) for row in rows),
        )
