from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from systems.common import connect, database_path
from systems.itdesk.main import app

it = TestClient(app)


def test_recent_old_and_upcoming_asset_cases(seeded):
    assets = {row["asset_tag"]: row for row in it.get("/assets").json()}
    recent = seeded["A"]
    assert all(
        (assets[row["asset_tag"]]["asset_type"], assets[row["asset_tag"]]["status"]) == ("laptop", "assigned")
        for row in recent["assigned_laptops"]
    )
    phone = recent["returned_laptop_assigned_phone"]
    assert assets[phone["laptop_tag"]]["status"] == "returned"
    assert assets[phone["phone_tag"]]["status"] == "assigned"
    assert assets[phone["phone_tag"]]["asset_type"] == "phone"
    assert all(assets[tag]["status"] == "returned" for tag in recent["returned_everything"]["asset_tags"])
    assert assets[recent["lost_laptop"]["asset_tag"]]["status"] == "lost"
    assert assets[seeded["B"]["asset_tag"]]["status"] == "assigned"
    assert all(
        any(assets[tag]["asset_type"] == "laptop" and assets[tag]["status"] == "assigned" for tag in row["asset_tags"])
        for row in seeded["C"]
    )
    for case in (seeded["D"], seeded["E"]):
        assert assets[case["asset_tag"]]["owner_email"] == case["email"]
    for case in seeded["F"].values():
        assert assets[case["asset_tag"]]["owner_email"] == case["it_email"]
        by_normalized_email = it.get("/assets", params={"owner_email": case["it_email"].strip().lower()}).json()
        assert [row["asset_tag"] for row in by_normalized_email] == [case["asset_tag"]]
    assert seeded["F"]["alias"]["it_email"].strip().lower() != seeded["F"]["alias"]["email"]
    assert seeded["F"]["case_whitespace"]["it_email"].strip().lower() == seeded["F"]["case_whitespace"]["email"]


def test_open_ticket_signal_and_noise(seeded):
    tickets = {row["ticket_id"]: row for row in it.get("/tickets", params={"status": "open"}).json()}
    case = seeded["G"]
    assert set(tickets) == {*(row["ticket_id"] for row in case["leavers"]), case["on_notice"]["ticket_id"], case["active"]["ticket_id"]}
    assert {tickets[row["ticket_id"]]["category"] for row in case["leavers"]} == {"access", "hardware"}
    contractor = it.get("/tickets", params={"requester_email": seeded["E"]["email"]}).json()
    assert contractor[0]["ticket_id"] == seeded["E"]["ticket_id"]


def test_access_seed_keeps_dates_and_employment_cases_distinct(seeded):
    with connect(database_path("itdesk")) as connection:
        grants = {row["grant_id"]: dict(row) for row in connection.execute("SELECT * FROM access_grants")}
    with connect(database_path("hrms")) as connection:
        employees = {row["employee_id"]: dict(row) for row in connection.execute("SELECT * FROM employees")}
    case = seeded["H"]
    assert len(case["leavers"]) == 4
    after_departure = []
    for item in case["leavers"]:
        grant = grants[item["grant_id"]]
        employee = employees[item["employee_id"]]
        assert employee["status"] == "exited"
        assert grant["status"] == "active"
        assert grant["system"] in {"github", "aws", "vpn"}
        if grant["last_used_on"] and grant["last_used_on"] > employee["last_working_day"]:
            after_departure.append(grant["grant_id"])
    assert after_departure == case["after_departure"]
    assert len(after_departure) >= 2
    assert all(grants[item["grant_id"]]["status"] == "active" for item in case["on_notice"])
    assert grants[case["rehire_grant"]]["email"] == seeded["D"]["email"]
    assert grants[case["contractor_grant"]]["email"] == seeded["E"]["email"]
    assert grants[case["rehire_grant"]]["status"] == grants[case["contractor_grant"]]["status"] == "active"


def test_create_ticket_persists_and_is_audited(seeded):
    created = it.post("/tickets", json={
        "requester_email": "  MAYA.CHEN@ACME.EXAMPLE  ",
        "category": "revoke-access",
        "subject": "Review test access",
        "description": "Windows and Linux fixture",
    })
    assert created.status_code == 201
    ticket = created.json()
    assert ticket["requester_email"] == "maya.chen@acme.example"
    assert ticket["priority"] == "medium"
    assert ticket["status"] == "open"
    assert ticket["created_on"] == ticket["updated_on"] == "2031-01-02"
    assert it.get("/tickets", params={"requester_email": "MAYA.CHEN@acme.example ", "category": "revoke-access"}).json() == [ticket]
    with connect(database_path("itdesk")) as connection:
        row = connection.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket["ticket_id"],)).fetchone()
    assert row["description"] == "Windows and Linux fixture"
    assert it.get("/admin/audit-log").json()[0]["ticket_id"] == ticket["ticket_id"]


def test_parallel_ticket_writes_keep_distinct_ids(seeded):
    def create(index):
        response = it.post("/tickets", json={
            "requester_email": "noise@acme.example", "category": "other", "subject": f"Concurrent {index}",
        })
        assert response.status_code == 201
        return response.json()["ticket_id"]

    with ThreadPoolExecutor(max_workers=4) as workers:
        ids = set(workers.map(create, range(8)))
    assert len(ids) == 8
    assert len(it.get("/admin/audit-log").json()) == 8
