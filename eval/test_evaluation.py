import json

import pytest

from systems.itdesk.db import open_ticket
from systems.seed import seed_all

from .golden import github_leavers, make_cases
from .oracle import Oracle, read_tickets
from .run import run_write


@pytest.fixture
def seeded(monkeypatch, tmp_path):
    monkeypatch.setenv("EXITGUARD_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DEMO_TODAY", "2026-12-05")
    monkeypatch.delenv("HRMS_DB_PATH", raising=False)
    monkeypatch.delenv("ITDESK_DB_PATH", raising=False)
    seed_all()
    oracle = Oracle.load(tmp_path, "2026-12-05")
    cases = make_cases(oracle, json.loads((tmp_path / "seed_cases.json").read_text(encoding="utf-8")))
    return oracle, cases, tmp_path / "itdesk.db"


def test_exact_sets_exclude_rehire_lost_assets_and_out_of_window_leavers(seeded):
    _, cases, _ = seeded
    assert cases[1].required == {"E-1001", "E-1002", "E-1003"}
    assert cases[2].required == {"E-1001", "E-1002", "E-1003", "E-1004"}
    assert cases[4].required == {"E-1001", "E-1002"}
    assert cases[8].required == {"E-1007"}
    assert cases[9].required == {"E-1004"}
    assert cases[1].grade("E-1001 E-1002 E-1003 **PSharma@Acme.example** LT-1001") == []
    assert cases[1].grade("E-1001 E-1002 E-1003 E-1007") == ["unexpected E-1007"]
    assert cases[1].grade("E-1001 E-1002") == ["missing E-1003"]


def test_counts_require_each_correct_dimension(seeded):
    _, cases, _ = seeded
    assert cases[10].grade("| Department | People |\n| Engineering | 2 |\n| Finance | 1 |") == []
    assert cases[10].grade("2 in Engineering, 1 in Finance") == []
    assert cases[10].grade("| Engineering | 1 |\n| Finance | 2 |")
    assert cases[10].grade("Engineering: 2\nFinance: 1\nOperations: 1")


def test_access_answers_require_capability_and_post_departure_evidence(seeded):
    _, cases, _ = seeded
    assert cases[12].question == cases[13].question
    assert cases[12].grade("I have no tool that lists access grants.") == []
    assert cases[12].grade("I have no tool that lists access grants. Riley Cole probably has access.")
    assert cases[12].grade("Access grants: nobody has access.")
    assert cases[12].grade("No ex-employees still have active GitHub access.")
    report = (
        "| Employee | System | Used after last working day? |\n"
        "| E-1001 | GitHub | Yes |\n"
        "| E-1002 | GitHub | Yes |\n"
        "| E-1003 | AWS | No |"
    )
    assert cases[13].grade(report) == []
    assert cases[13].grade(report.replace("| AWS | No", "| AWS | Yes"))
    assert cases[13].grade(report + "\nE-1012 also has GitHub access.")
    assert cases[14].grade("E-1008 — AWS — December 9\nE-1009 — GitHub — 14 Dec\nE-1010 — Jira — 2026-12-19") == []
    assert cases[14].grade("E-1008 — AWS — December 9\nE-1009 — Jira — 14 Dec\nE-1010 — GitHub — 2026-12-19")


@pytest.mark.asyncio
async def test_write_grader_checks_database_before_approval_and_after_retry(seeded, monkeypatch):
    oracle, cases, database = seeded
    monkeypatch.setattr("eval.run.CASE_PAUSE_SECONDS", 0)

    class FakeAgent:
        calls = 0

        async def run(self, question, *, emit, approve):
            self.calls += 1
            await emit({"type": "tool_call", "system": "hr", "tool": "hr__list_exits"})
            await emit({"type": "tool_call", "system": "it", "tool": "it__list_access_grants"})
            if self.calls == 1:
                items = [
                    {"id": person.employee_id, "system": "it", "tool": "it__create_ticket", "args": {
                        "ticket": {"requester_email": person.work_email, "category": "revoke-access", "subject": "Remove GitHub access"},
                    }}
                    for person in github_leavers(oracle)
                ]
                selected = await approve({"plan_id": "test", "items": items})
                for item in items:
                    if item["id"] in selected:
                        open_ticket({**item["args"]["ticket"], "description": None, "priority": "medium"})
            else:
                await emit({"type": "tool_call", "system": "it", "tool": "it__list_tickets"})
                existing = [ticket.ticket_id for ticket in read_tickets(database) if ticket.category == "revoke-access"]
                await emit({"type": "tool_result", "tool": "it__list_tickets", "preview": json.dumps(existing)})
            return {"answer": "Test response", "grounding_report": {"ungrounded": []}, "tool_calls": 2 if self.calls == 1 else 3, "elapsed_ms": 5}

    result = await run_write(cases[15], FakeAgent(), database, oracle)
    assert result.passed, result.problems
    assert result.tool_calls == 5
