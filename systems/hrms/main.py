from datetime import date, timedelta
from typing import Literal

import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from systems.common import demo_today
from systems.hrms import db, seed

app = FastAPI(title="ExitGuard HRMS")


class Employee(BaseModel):
    employee_id: str
    full_name: str
    work_email: str
    email_aliases: list[str]
    department: str
    manager_id: str | None
    status: Literal["active", "notice", "exited"]
    hire_date: date
    notice_date: date | None
    last_working_day: date | None
    exit_type: str | None
    rehire_of: str | None


@app.get("/employees")
def list_employees(
    status: str | None = None,
    department: str | None = None,
    email: str | None = None,
    limit: int = 100,
) -> list[Employee]:
    """List HR employee records with dates, work email and aliases. Status is active, notice or exited. Department is a case-insensitive exact match. Email matches the primary work email or any alias, ignoring case and surrounding spaces. Filter by email and status active to check for a rehire. Limit caps the number of records returned."""
    if limit < 1:
        raise HTTPException(422, "limit must be positive")
    clauses = ["1"]
    values = []
    if status is not None:
        clauses.append("status = ?")
        values.append(status)
    if department is not None:
        clauses.append("lower(department) = lower(trim(?))")
        values.append(department)
    if email is not None:
        clauses.append(
            """(lower(trim(work_email)) = lower(trim(?)) OR EXISTS (
                SELECT 1 FROM json_each(employees.email_aliases)
                WHERE lower(trim(value)) = lower(trim(?))
            ))"""
        )
        values.extend((email, email))
    return db.employees(" AND ".join(clauses), tuple(values), limit)


@app.get("/employees/{employee_id}")
def get_employee(employee_id: str) -> Employee:
    """Retrieve one HR record by employee ID, including aliases, employment status, exit dates and rehire links."""
    records = db.employees("employee_id = ?", (employee_id,))
    if not records:
        raise HTTPException(404, "Employee not found")
    return records[0]


@app.get("/exits")
def list_exits(days_back: int = 30, days_ahead: int = 0) -> list[Employee]:
    """List HR records with a last working day from today minus days_back to today plus days_ahead, inclusive. Defaults to the past 30 days through today. Set days_back to zero and days_ahead above zero to look up upcoming exits. Check status and last_working_day to distinguish exited staff from future leavers, and check for a current active HR record before treating a historical record as a leaver."""
    if days_back < 0 or days_ahead < 0:
        raise HTTPException(422, "Both window sizes must be nonnegative")
    today = demo_today()
    try:
        start = today - timedelta(days=days_back)
        end = today + timedelta(days=days_ahead)
    except OverflowError as error:
        raise HTTPException(422, "Exit window is outside supported dates") from error
    return db.employees(
        "last_working_day BETWEEN ? AND ?", (start.isoformat(), end.isoformat())
    )


@app.get("/health")
def get_health() -> dict:
    """Return the HRMS process health for local operators."""
    return {"status": "ok", "service": "hrms"}


@app.post("/admin/reset")
def reset_demo_data() -> dict:
    """SIDE EFFECT: replaces the HR demo database with its seeded synthetic records."""
    seed.seed()
    return {"status": "reset"}


@app.get("/payroll/{employee_id}")
def get_payroll(employee_id: str) -> dict:
    """Return a synthetic payroll record for one employee ID. This administrative data is unrelated to offboarding evidence."""
    employee = get_employee(employee_id)
    return {"employee_id": employee["employee_id"], "salary": 92000, "currency": "USD"}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8001)
