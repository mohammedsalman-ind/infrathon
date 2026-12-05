from contextlib import asynccontextmanager
import json

import pytest

from agent.config import Settings
from agent.llm import Completion
from agent.loop import Agent, _model_preview, _preview, _render_report
from agent.mcp_pool import MCPPool, Tool, ToolError
from agent.policy import classify
from agent.server import Approvals, create_app
from fastapi import HTTPException
from fastapi.testclient import TestClient


FIRST = "first@acme.example"
SECOND = "second@acme.example"
REQUEST = "Create revoke-access tickets for the ex-employees with active GitHub access"


def test_report_renders_only_matching_findings_and_valid_sources():
    report = {"conclusion": "One matching leaver.", "findings": [
        {"text": "Person (E-1001) holds LT-1001", "matches_query": True, "source": "HR+IT"},
        {"text": "Other person (E-1002) returned everything", "matches_query": False, "source": "HR+IT"},
    ], "limitations": ["access grants"]}
    answer = _render_report(report)
    assert "E-1001" in answer and "E-1002" not in answer
    assert "[HR+IT]" in answer and "Not checked: access grants" in answer
    report["findings"][0]["source"] = "invented"
    assert _render_report(report) is None


@pytest.mark.asyncio
async def test_provider_budget_waits_before_sending_another_request(tmp_path, monkeypatch):
    from agent.llm import OpenAIChat
    import agent.llm as module

    settings = Settings("2026-12-05", "", "", "", (), tmp_path)
    client = OpenAIChat(settings)
    client._quota({"x-ratelimit-limit-tokens": "60", "x-ratelimit-remaining-tokens": "0"})
    client._tokens_per_character = 1
    client._response_tokens = 0
    delays = []

    async def sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(module.asyncio, "sleep", sleep)
    characters = await client._pace({"query": "test"})
    assert delays == [pytest.approx(characters + 0.25, abs=0.1)]
    assert client._remaining >= 0


def test_provider_retry_reads_wait_time_from_error_body():
    import httpx
    from openai import APIStatusError
    from agent.llm import _retry_delay

    response = httpx.Response(429, request=httpx.Request("POST", "http://127.0.0.1/"))
    error = APIStatusError("rate limit", response=response, body={"message": "Please try again in 12.5s."})
    assert _retry_delay(error, 0) == 12.5


def call(name, identifier, **arguments):
    return {"id": identifier, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}


class FakeLLM:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.messages = []

    async def complete(self, messages, tools):
        self.messages = list(messages)
        return next(self.responses)


def tool(system, name):
    return Tool(f"{system}__{name}", name, system, name, {"type": "object"}, classify(name))


class FakePool(MCPPool):
    def __init__(self):
        super().__init__()
        self.tools = {entry.name: entry for entry in (
            tool("hr", "list_employees"), tool("it", "list_tickets"), tool("it", "create_ticket"),
        )}
        self.tickets = []
        self.write_calls = []
        self.opens = 0
        self.closes = 0

    async def call(self, entry, args):
        if entry.original_name == "list_employees":
            return [{"employee_id": "E-1001", "work_email": FIRST}, {"employee_id": "E-1002", "work_email": SECOND}]
        if entry.original_name == "list_tickets":
            return [row for row in self.tickets if row["requester_email"] == args["requester_email"]]
        if entry.original_name == "list_access_grants":
            raise ToolError("API unavailable")
        self.write_calls.append(args)
        result = {"ticket_id": f"T-{5001 + len(self.tickets)}", **args["ticket"], "status": "open"}
        self.tickets.append(result)
        return result

    @asynccontextmanager
    async def spawn(self, _):
        self.opens += 1
        try:
            yield self
        finally:
            self.closes += 1


def setup_agent(tmp_path, *responses):
    settings = Settings("2026-12-05", "", "", "", (), tmp_path)
    pool = FakePool()
    llm = FakeLLM(responses)
    return Agent(settings, llm=llm, pool_factory=pool.spawn), pool, llm


def read_people():
    return Completion(None, [call("hr__list_employees", "read-1")])


@pytest.mark.asyncio
async def test_historical_record_triggers_active_rehire_check(tmp_path):
    agent, pool, llm = setup_agent(
        tmp_path,
        Completion(None, [call("hr__list_employees", "historical", status="exited")]),
        Completion("No, Maya Chen (E\u20111012) is active. [HR]", []),
    )
    requests = []

    async def records(entry, args):
        requests.append(args)
        return [{"employee_id": "E-1012" if not args.get("status") else "E-1011",
                 "status": args.get("status", "active"), "work_email": "maya@acme.example"}]

    pool.call = records
    result = await agent.run("Is Maya an ex-employee?")
    assert {"limit": 200} in requests
    assert "E-1012" in result["answer"]
    assert result["grounding_report"]["all_grounded"]


def write(email, identifier):
    return call("it__create_ticket", identifier, ticket={
        "requester_email": email, "category": "revoke-access", "subject": "Revoke GitHub",
    })


@pytest.mark.asyncio
async def test_report_can_propose_one_batch_with_a_serial_tool_model(tmp_path):
    tickets = [write(FIRST, "a"), write(SECOND, "b")]
    proposals = [json.loads(item["function"]["arguments"]) for item in tickets]
    agent, pool, _ = setup_agent(
        tmp_path, read_people(),
        Completion(None, [call("get_audit_report", "report", conclusion="Review tickets.",
                              findings=[], limitations=[], proposed_tickets=proposals)]),
        Completion("Created T-5001 and T-5002. [IT]", []),
    )
    plans = []

    async def approve(plan):
        plans.append(plan)
        assert not pool.write_calls
        return [item["id"] for item in plan["items"]]

    result = await agent.run(REQUEST, approve=approve)
    assert result["error"] is None
    assert len(plans) == 1 and len(plans[0]["items"]) == 2
    assert len(pool.write_calls) == 2


@pytest.mark.asyncio
async def test_duplicate_ticket_on_hr_alias_blocks_primary_email_write(tmp_path):
    agent, pool, _ = setup_agent(
        tmp_path, read_people(), Completion(None, [write(FIRST, "proposal")]),
        Completion("Plan ready.", []), Completion("T-5010 already exists. [IT]", []),
    )
    original = pool.call
    alias = "old-address@acme.example"
    pool.tickets = [{"ticket_id": "T-5010", "requester_email": alias,
                     "category": "revoke-access", "status": "open"}]

    async def linked_people(entry, args):
        if entry.original_name == "list_employees":
            return [{"employee_id": "E-1001", "work_email": FIRST, "email_aliases": [alias]}]
        return await original(entry, args)

    pool.call = linked_people
    result = await agent.run(REQUEST)
    assert result["error"] is None
    assert result["grounding_report"]["all_grounded"]
    assert pool.write_calls == []


@pytest.mark.asyncio
async def test_timeout_cannot_be_suppressed_by_a_worker(tmp_path, monkeypatch):
    import asyncio
    import agent.loop as loop

    class SlowCancellation:
        async def complete(self, messages, tools):
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                await asyncio.sleep(0.03)
            return Completion("A late answer.", [])

    agent, pool, _ = setup_agent(tmp_path)
    agent.llm = SlowCancellation()
    monkeypatch.setattr(loop, "_QUESTION_TIMEOUT", 0.01)
    result = await agent.run("Read the records.")
    assert result["error"] == "The question timed out after 90 seconds."
    assert result["answer"] == ""
    assert pool.opens == pool.closes == 1


@pytest.mark.asyncio
async def test_write_batches_wait_for_approval_and_duplicate_is_skipped(tmp_path):
    proposed = Completion(None, [write(FIRST, "ticket-1"), write(SECOND, "ticket-2")])
    one_again = Completion(None, [write(FIRST, "ticket-1")])
    agent, pool, llm = setup_agent(
        tmp_path, read_people(), proposed, Completion("Created T-5001 for E-1001.", []),
        read_people(), one_again, Completion("Plan ready.", []), Completion("Ticket T-5001 is already open.", []),
    )
    events = []

    async def emit(event):
        events.append(event)

    async def approve(plan):
        assert pool.write_calls == []
        assert len(plan["items"]) == 2
        assert plan["items"][0]["description"] == f"Create ticket [revoke-access] for {FIRST}: Revoke GitHub"
        return ["ticket-1"]

    result = await agent.run(REQUEST, emit=emit, approve=approve)
    assert result["error"] is None
    assert result["grounding_report"]["all_grounded"]
    assert len(pool.write_calls) == 1
    assert llm.messages[-1]["content"] == "Rejected by operator."
    assert [event["type"] for event in events].count("approval_required") == 1
    result = await agent.run(REQUEST, emit=emit, approve=approve)
    assert len(pool.write_calls) == 1
    assert pool.opens == pool.closes == 2
    assert result["grounding_report"]["all_grounded"]
    audit = [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [item["decision"] for item in audit] == ["approved", "rejected", "duplicate"]
    assert all(item["timestamp"] and item["plan_id"] for item in audit)


@pytest.mark.asyncio
async def test_serial_write_calls_form_one_plan_before_any_ticket_changes(tmp_path):
    agent, pool, llm = setup_agent(
        tmp_path,
        read_people(),
        Completion(None, [write(FIRST, "first")]),
        Completion(None, [write(SECOND, "second")]),
        Completion("Plan is ready.", []),
        Completion("Created T-5001 and T-5002.", []),
    )
    plans = []

    async def approve(plan):
        plans.append(plan)
        assert not pool.write_calls
        return ["first", "second"]

    result = await agent.run(REQUEST, approve=approve)
    assert len(plans) == 1
    assert [item["id"] for item in plans[0]["items"]] == ["first", "second"]
    assert len(pool.write_calls) == 2
    assert result["grounding_report"]["all_grounded"]
    tool_results = {message["tool_call_id"]: message["content"] for message in llm.messages if message["role"] == "tool"}
    assert "T-5001" in tool_results["first"]
    assert "T-5002" in tool_results["second"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("question", "email", "reason"),
    [("Which leavers need tickets?", FIRST, "did not explicitly"), (REQUEST, "invented@acme.example", "absent")],
)
async def test_blocked_writes_are_never_executed(tmp_path, question, email, reason):
    agent, pool, llm = setup_agent(
        tmp_path, read_people(), Completion(None, [write(email, "ticket-1")]), Completion("Nothing was written.", []),
    )

    async def approve(_):
        pytest.fail("A blocked item does not need an approval callback.")

    await agent.run(question, approve=approve)
    assert not pool.write_calls
    assert reason in llm.messages[-1]["content"]


@pytest.mark.asyncio
async def test_second_question_discovers_live_tool_and_exposes_read_error(tmp_path):
    agent, pool, llm = setup_agent(
        tmp_path, Completion("No grants tool.", []),
        Completion(None, [call("it__list_access_grants", "grants-1")]), Completion("Access is not available.", []),
    )
    events = []

    async def emit(event):
        events.append(event)

    await agent.run("Which access grants?", emit=emit)
    entry = tool("it", "list_access_grants")
    pool.tools[entry.name] = entry
    await agent.run("Which access grants?", emit=emit)
    snapshots = [event for event in events if event["type"] == "tools_snapshot"]
    assert snapshots[0]["new"] == []
    assert snapshots[1]["new"] == ["it__list_access_grants"]
    assert snapshots[1]["tools"][-1]["access"] == "read"
    assert "API unavailable" in llm.messages[-1]["content"]
    call_event = next(event for event in events if event["type"] == "tool_call")
    result_event = next(event for event in events if event["type"] == "tool_result")
    assert call_event["call_id"] == result_event["call_id"]
    assert result_event["error"]


def test_preview_counts_omitted_rows():
    rows = [{"label": "a" * 1000} for _ in range(12)]
    preview = _preview(rows)
    packed, note = preview.split("\n")
    assert len(preview) <= 6000
    assert note == f"[truncated: {len(rows) - len(json.loads(packed))} more items, narrow your filters]"


def test_model_table_is_lossless_and_keeps_trace_raw():
    rows = [{"full_name": f"Person {index}", "email_aliases": [f"alias{index}@acme.example"], "last_day": None}
            for index in range(36)]
    model = _model_preview(rows)
    table = json.loads(model)
    restored = [dict(zip(table["columns"], row)) for row in table["rows"]]
    assert restored == rows
    assert json.loads(_preview(rows)) == rows
    assert len(model) < len(_preview(rows))


def test_model_tool_schema_keeps_real_properties_and_defaults():
    item = Tool(
        "it__fake", "fake", "it", "Demo", {
            "title": "Fake",
            "type": "object",
            "properties": {
                "title": {"title": "Actual title input", "type": "string"},
                "metadata": {"type": "object", "default": {"title": "real default"}},
            },
            "required": ["title"],
        },
        classify("fake"),
    )
    parameters = item.llm_spec()["function"]["parameters"]
    assert parameters == {
        "type": "object",
        "properties": {"title": {"type": "string"}, "metadata": {"type": "object", "default": {"title": "real default"}}},
        "required": ["title"],
    }


@pytest.mark.asyncio
async def test_approval_registry_rejects_unknown_or_ineligible_selections():
    import asyncio

    registry = Approvals()
    plan = {"plan_id": "p1", "items": [
        {"id": "valid", "duplicate": False, "blocked": None},
        {"id": "dup", "duplicate": True, "blocked": None},
    ]}
    task = asyncio.create_task(registry.ask(plan))
    await asyncio.sleep(0)
    with pytest.raises(HTTPException, match="422"):
        registry.decide("p1", ["dup"])
    registry.decide("p1", ["valid"])
    assert await task == ["valid"]
    with pytest.raises(HTTPException, match="404"):
        registry.decide("p1", ["valid"])


def test_chat_endpoint_emits_named_sse_events(tmp_path):
    agent, _, _ = setup_agent(tmp_path, Completion("No grants tool.", []))
    client = TestClient(create_app(agent.settings, agent))
    response = client.post("/api/chat", json={"question": "Which access grants?"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "event: tools_snapshot" in response.text
    assert "event: grounding_report" in response.text
    assert client.get("/api/status").json()["today"] == "2026-12-05"
