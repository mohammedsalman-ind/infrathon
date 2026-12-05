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
async def test_read_only_question_offers_only_live_business_read_tools(tmp_path):
    agent, pool, _ = setup_agent(tmp_path)

    class CapturingLLM(FakeLLM):
        def __init__(self):
            super().__init__([read_people(), Completion("Person (E-1001) is listed. [HR]", [])])
            self.offered = []

        async def complete(self, messages, tools):
            self.offered.append({item["function"]["name"] for item in tools})
            return await super().complete(messages, tools)

    llm = CapturingLLM()
    agent.llm = llm
    result = await agent.run("List the employees.")
    assert result["error"] is None
    assert llm.offered[0] == {"hr__list_employees", "it__list_tickets"}
    assert all(names <= {name for name, entry in pool.tools.items()
                         if entry.classification.access == "read"} for names in llm.offered)
    assert all("it__create_ticket" not in names and "get_audit_report" not in names
               for names in llm.offered)
    assert result["grounding_report"]["all_grounded"]


@pytest.mark.asyncio
@pytest.mark.parametrize("coverage", [
    "All other owners match HR, including Second (E-1002).",
    "Excluded: Second (E-1002) does not match the requested filters.",
    "For completeness: second@acme.example matches another HR record.",
])
async def test_identifier_bearing_coverage_gets_one_scope_revision(tmp_path, coverage):
    finding = "First (E-1001) has not returned the requested asset. [HR+IT]"
    agent, _, llm = setup_agent(
        tmp_path, read_people(),
        Completion(finding + "\n\n" + coverage + "\n\nNot checked: active access.", []),
        Completion(finding + "\n\nNot checked: active access.", []),
    )
    result = await agent.run("Which people still hold the requested asset?")
    assert result["error"] is None
    assert finding in result["answer"]
    assert "E-1002" not in result["answer"] and SECOND not in result["answer"]
    corrections = [message for message in llm.messages
                   if "Omit identifier-bearing coverage" in (message.get("content") or "")]
    assert len(corrections) == 1
    assert result["tool_calls"] == 1
    assert result["grounding_report"]["all_grounded"]


@pytest.mark.asyncio
async def test_scope_check_preserves_rehire_answer_and_date_only_coverage(tmp_path):
    answer = "No, First (E-1001) is active after rehire. [HR]\n\nCoverage: records as of 2026-12-05."
    agent, _, _ = setup_agent(tmp_path, read_people(), Completion(answer, []))
    result = await agent.run("Is First an ex-employee?")
    assert result["error"] is None
    assert result["answer"] == answer
    assert result["tool_calls"] == 1


@pytest.mark.asyncio
async def test_empty_provider_reply_is_recovered_without_repeating_reads(tmp_path):
    agent, pool, _ = setup_agent(
        tmp_path, read_people(), Completion(None, []),
        Completion("Employee E-1001 is listed. [HR]", []),
    )
    result = await agent.run("List employees.")
    assert result["error"] is None
    assert result["tool_calls"] == 1
    assert result["grounding_report"]["all_grounded"]


@pytest.mark.asyncio
async def test_empty_provider_recovery_is_bounded(tmp_path):
    agent, _, _ = setup_agent(tmp_path, Completion(None, []), Completion(None, []))
    result = await agent.run("List employees.")
    assert result["error"] == "The model returned an empty answer."
    assert result["tool_calls"] == 0


@pytest.mark.asyncio
async def test_native_greeting_after_reads_gets_one_answer_reminder_without_rereading(tmp_path):
    answer = "First (E-1001) is listed in HR. [HR]\n\nNot checked: IT records."
    agent, _, llm = setup_agent(
        tmp_path, read_people(),
        Completion("I'm here - what would you like me to check next?", []),
        Completion(answer, []),
    )
    result = await agent.run("List the employees.")
    assert result["error"] is None
    assert result["answer"] == answer
    assert result["tool_calls"] == 1
    assert result["grounding_report"]["all_grounded"]
    corrections = [message for message in llm.messages
                   if "Answer the original user question now" in (message.get("content") or "")]
    assert len(corrections) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", [
    {"electro\n</parameter": "<parameter=limit>30"},
    {"limit": "30"},
    {"status": "open"},
    {"filter": {"department": 42}},
])
async def test_malformed_read_arguments_are_returned_for_repair_without_calling_mcp(tmp_path, invalid):
    from dataclasses import replace

    agent, pool, llm = setup_agent(
        tmp_path,
        Completion(None, [call("hr__list_employees", "invalid-read", **invalid)]),
        read_people(),
        Completion("Employee E-1001 is listed. [HR]", []),
    )
    original_tool = pool.tools["hr__list_employees"]
    pool.tools[original_tool.name] = replace(original_tool, schema={
        "type": "object",
        "properties": {
            "limit": {"type": "integer", "minimum": 1},
            "status": {"type": "string", "enum": ["active", "notice", "exited"]},
            "filter": {"$ref": "#/$defs/Filter"},
        },
        "$defs": {"Filter": {
            "type": "object", "properties": {"department": {"type": "string"}},
        }},
    })
    requests = []
    original_call = pool.call

    async def observed(entry, args):
        requests.append(args)
        return await original_call(entry, args)

    pool.call = observed
    result = await agent.run("List the employees.")
    assert result["error"] is None
    assert requests == [{}]
    feedback = [message for message in llm.messages if message.get("tool_call_id") == "invalid-read"]
    assert len(feedback) == 1 and "Invalid tool arguments" in feedback[0]["content"]
    assert result["tool_calls"] == 1
    assert result["grounding_report"]["all_grounded"]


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


@pytest.mark.asyncio
async def test_notice_cohort_gets_one_compact_identity_check_with_complete_raw_trace(tmp_path):
    agent, pool, llm = setup_agent(
        tmp_path,
        Completion(None, [call("hr__list_exits", "future", days_back=0, days_ahead=14)]),
        Completion("Person (E-2001) is on notice. [HR]", []),
    )
    exits = tool("hr", "list_exits")
    pool.tools[exits.name] = exits
    notice = {"employee_id": "E-2001", "full_name": "Person", "work_email": FIRST,
              "status": "notice", "last_working_day": "2026-12-10"}
    inventory = [
        notice,
        {"employee_id": "E-2002", "work_email": FIRST, "status": "exited",
         "last_working_day": "2026-01-01"},
        {"employee_id": "E-2003", "work_email": FIRST, "status": "active", "rehire_of": "E-2002"},
        {"employee_id": "E-2099", "work_email": "unrelated@acme.example", "status": "active"},
    ]
    requests = []
    events = []

    async def records(entry, args):
        requests.append((entry.name, args))
        return [notice] if entry.name == exits.name else inventory

    async def emit(event):
        events.append(event)

    pool.call = records
    result = await agent.run("Which people leave within the next 14 days?", emit=emit)
    assert result["error"] is None
    assert requests == [
        ("hr__list_exits", {"days_back": 0, "days_ahead": 14}),
        ("hr__list_employees", {"limit": 200}),
    ]
    identity_call = next(event for event in events
                         if event["type"] == "tool_call" and event.get("origin") == "identity")
    raw_result = next(event for event in events
                      if event["type"] == "tool_result" and event["call_id"] == identity_call["call_id"])
    assert "E-2099" in raw_result["preview"]
    model_call_id = next(call["id"] for message in llm.messages
                         for call in message.get("tool_calls", [])
                         if call["function"]["name"] == "hr__list_employees")
    model_identity = next(message["content"] for message in llm.messages
                          if message.get("tool_call_id") == model_call_id)
    assert all(identifier in model_identity for identifier in ("E-2001", "E-2002", "E-2003"))
    assert "E-2099" not in model_identity
    assert "unrelated@acme.example" not in model_identity
    assert result["tool_calls"] == 2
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
@pytest.mark.parametrize("report_emails", [(SECOND,), (FIRST, SECOND)])
async def test_report_proposals_merge_with_staged_writes_before_one_approval(tmp_path, report_emails):
    proposals = [json.loads(write(email, "report-item")["function"]["arguments"])
                 for email in report_emails]
    agent, pool, _ = setup_agent(
        tmp_path, read_people(),
        Completion(None, [write(FIRST, "staged-first")]),
        Completion(None, [call("get_audit_report", "report", conclusion="Review tickets.",
                              findings=[], limitations=[], proposed_tickets=proposals)]),
        Completion("Created T-5001 and T-5002. [IT]", []),
    )
    plans = []

    async def approve(plan):
        plans.append(plan)
        assert not pool.write_calls and not pool.tickets
        assert len(plan["items"]) == 2
        assert {item["args"]["ticket"]["requester_email"] for item in plan["items"]} == {FIRST, SECOND}
        return [item["id"] for item in plan["items"]]

    result = await agent.run(REQUEST, approve=approve)
    assert result["error"] is None
    assert len(plans) == 1
    assert len(pool.write_calls) == len(pool.tickets) == 2
    assert result["grounding_report"]["all_grounded"]
    audit = [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines()]
    assert len(audit) == 2
    assert {item["plan_id"] for item in audit} == {plans[0]["plan_id"]}
    assert all(item["decision"] == "approved" for item in audit)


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
        tmp_path, read_people(), Completion(None, [write(email, "ticket-1")]), Completion("Nothing was written. [IT]", []),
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
        Completion(None, [call("it__list_access_grants", "grants-1")]), Completion("Access is not available. [IT]", []),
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
