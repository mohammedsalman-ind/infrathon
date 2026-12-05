import ast
from pathlib import Path

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from systems.hrms.main import app as hrms_app
from systems.itdesk.main import app as itdesk_app

hr = TestClient(hrms_app)


def test_direct_http_handlers_have_descriptions_and_read_names():
    for app in (hrms_app, itdesk_app):
        for route in app.routes:
            if not isinstance(route, APIRoute):
                continue
            assert route.description
            read_name = route.endpoint.__name__.startswith(("get_", "list_"))
            assert read_name is ("GET" in route.methods)
            if not read_name:
                assert route.description.startswith("SIDE EFFECT:")


def test_legacy_services_do_not_import_mcp_or_synapse():
    systems = Path(__file__).resolve().parents[2]
    sources = [*systems.glob("*.py"), *systems.glob("hrms/*.py"), *systems.glob("itdesk/*.py")]
    for source in sources:
        if source.stem.startswith("synapse_"):
            continue
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            else:
                continue
            assert not any(module.split(".")[0] in {"mcp", "synapse"} for module in modules), source


def test_default_exit_window_returns_exactly_case_a(seeded):
    recent = seeded["A"]
    records = hr.get("/exits").json()
    assert {record["employee_id"] for record in records} == {
        *(item["employee_id"] for item in recent["assigned_laptops"]),
        recent["returned_laptop_assigned_phone"]["employee_id"],
        recent["returned_everything"]["employee_id"],
        recent["lost_laptop"]["employee_id"],
    }
    assert {record["status"] for record in records} == {"exited"}
    assert all(record["employee_id"] != seeded["B"]["employee_id"] for record in records)


def test_inclusive_exit_windows_respect_demo_today(seeded):
    assert hr.get("/exits", params={"days_back": 0}).json() == []
    past = hr.get("/exits", params={"days_back": 120}).json()
    assert len(past) == 7
    assert next(row for row in past if row["employee_id"] == seeded["B"]["employee_id"])[
        "last_working_day"
    ] == "2030-09-04"
    future = hr.get("/exits", params={"days_back": 0, "days_ahead": 14}).json()
    assert [row["employee_id"] for row in future] == [row["employee_id"] for row in seeded["C"]]
    assert future[-1]["last_working_day"] == "2031-01-16"
    assert len(hr.get("/exits", params={"days_back": 0, "days_ahead": 13}).json()) == 2
    assert hr.get("/exits", params={"days_back": -1}).status_code == 422


def test_hr_lookups_link_rehire_and_alias_and_exclude_contractor(seeded):
    assert len(hr.get("/employees").json()) == 40
    rehire = seeded["D"]
    same_email = hr.get("/employees", params={"email": rehire["email"]}).json()
    assert [(row["employee_id"], row["status"]) for row in same_email] == [
        (rehire["old_employee_id"], "exited"), (rehire["active_employee_id"], "active"),
    ]
    active = hr.get("/employees", params={"email": rehire["email"], "status": "active"}).json()
    assert active[0]["rehire_of"] == rehire["old_employee_id"]
    alias = seeded["F"]["alias"]
    by_alias = hr.get("/employees", params={"email": alias["it_email"]}).json()
    assert [row["employee_id"] for row in by_alias] == [alias["employee_id"]]
    assert hr.get(f"/employees/{alias['employee_id']}").json() == by_alias[0]
    assert hr.get("/employees", params={"email": seeded["E"]["email"]}).json() == []
    assert hr.get("/employees/E-9999").status_code == 404
