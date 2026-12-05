"""Shared tool-calling loop for the chat UI and the evaluation runner."""

import asyncio
from collections.abc import Awaitable, Callable, Collection
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
import time
from typing import Any
from uuid import uuid4

from jsonschema import Draft202012Validator

from .config import Settings
from .guards import Grounding, normalized_email, requested_write, ticket_description, ticket_fields, validate_ticket
from .llm import LLMError, OpenAIChat
from .mcp_pool import MCPPool, Tool, open_pool


_LOG = logging.getLogger(__name__)
_PROMPT = (Path(__file__).parent / "prompts/system.md").read_text(encoding="utf-8").rstrip()
_TOOL_LIMIT = 6000
_MAX_ITERATIONS = 10
_QUESTION_TIMEOUT = 90
_DASHES = str.maketrans({character: "-" for character in "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"})
_REPORT_NAME = "get_audit_report"
_REPORT_SPEC = {
    "type": "function", "function": {
        "name": _REPORT_NAME,
        "description": "Finish the audit after reading the necessary tools. Mark matches_query true only for findings that satisfy every user filter. Excluded people and negative examples must be false. Counts and direct yes/no answers are matching findings. This only formats an answer and changes no company records.",
        "parameters": {"type": "object", "properties": {
            "conclusion": {"type": "string"},
            "findings": {"type": "array", "items": {"type": "object", "properties": {
                "text": {"type": "string", "description": "Full Name (employee_id), relevant identifiers, ISO dates, and the finding. Explicitly describe alias matches and post-departure use where applicable."},
                "matches_query": {"type": "boolean"},
                "source": {"type": "string", "enum": ["HR", "IT", "HR+IT"]},
            }, "required": ["text", "matches_query", "source"], "additionalProperties": False}},
            "limitations": {"type": "array", "items": {"type": "string"},
                            "description": "Unchecked capabilities or coverage only, without personal names, IDs, or emails."},
        }, "required": ["conclusion", "findings", "limitations"], "additionalProperties": False},
    },
}
_QUEUED = (
    "Ticket proposal queued for one human approval plan. No ticket was created. "
    "If another distinct ticket is requested, call create_ticket for that person now. "
    "When all intended proposals are queued, respond that the plan is ready."
)

Emit = Callable[[dict], Awaitable[None]]
Approve = Callable[[dict], Awaitable[Collection[str]]]


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _append(path: Path, event: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).isoformat()
    with path.open("a", encoding="utf-8") as log:
        log.write(_json({"timestamp": timestamp, **event}) + "\n")


def _preview(payload: Any) -> str:
    packed = payload if isinstance(payload, str) else _json(payload)
    if len(packed) <= _TOOL_LIMIT:
        return packed
    if isinstance(payload, list):
        return _row_preview(payload)
    return packed[:_TOOL_LIMIT - 75] + "\n[truncated: 1 more items, narrow your filters]"


def _row_preview(rows: list, prefix: str = "[", suffix: str = "]") -> str:
    encoded = [_json(row) for row in rows]
    packed = prefix + ",".join(encoded) + suffix
    if len(packed) <= _TOOL_LIMIT:
        return packed
    used = len(prefix) + len(suffix)
    for index, row in enumerate(encoded):
        if used + len(row) > _TOOL_LIMIT - 75:
            remaining = len(rows) - index
            return prefix + ",".join(encoded[:index]) + suffix + f"\n[truncated: {remaining} more items, narrow your filters]"
        used += len(row) + 1
    return packed


def _model_preview(payload: Any) -> str:
    if isinstance(payload, list) and len(payload) >= 3 and isinstance(payload[0], dict):
        columns = list(payload[0])
        if columns and all(isinstance(row, dict) and row.keys() == payload[0].keys() for row in payload):
            rows = [[row[column] for column in columns] for row in payload]
            return _row_preview(rows, prefix='{"columns":' + _json(columns) + ',"rows":[', suffix="]}")
    return _preview(payload)


def _arguments(raw: Any) -> dict | None:
    try:
        value = json.loads(raw, parse_constant=_invalid_constant)
        return value if isinstance(value, dict) else None
    except (TypeError, ValueError):
        return None


def _invalid_constant(value: str):
    raise ValueError(f"Unsupported JSON number {value}")


def _read_arguments_error(tool: Tool, args: dict) -> str | None:
    # FastMCP ignores unknown keyword arguments by default. A misspelled filter
    # must reach the model as an error instead of silently querying defaults.
    schema = tool.schema
    if "properties" in schema:
        schema = {**schema, "additionalProperties": False}
    error = next(Draft202012Validator(schema).iter_errors(args), None)
    if error is None:
        return None
    location = ".".join(map(str, error.absolute_path)) or "arguments"
    return f"Invalid tool arguments at {location}: {error.message}"[:500]


def _render_report(report: dict) -> str | None:
    if not isinstance(report.get("conclusion"), str) or not isinstance(report.get("findings"), list):
        return None
    lines = [report["conclusion"].strip(), ""]
    for finding in report["findings"]:
        if not isinstance(finding, dict) or not isinstance(finding.get("matches_query"), bool):
            return None
        if finding["matches_query"]:
            source = str(finding.get("source", "")).strip("[] ").upper()
            if not isinstance(finding.get("text"), str) or source not in {"HR", "IT", "HR+IT"}:
                return None
            lines.append(f"- {finding['text'].strip()} [{source}]")
    limitations = report.get("limitations")
    if not isinstance(limitations, list) or any(not isinstance(item, str) for item in limitations):
        return None
    coverage = "; ".join(limitations) or "records outside the queries shown in the trace"
    if re.search(r"@|\b(?:E|LT|PH|BD|MN|T)[-\u2010-\u2015]\d+", coverage, re.IGNORECASE):
        coverage = "records outside the queries shown in the trace"
    lines.extend(["", "Not checked: " + coverage])
    return "\n".join(lines).strip().translate(_DASHES)


def _proposal_key(tool: Tool, args: dict | None) -> tuple[str, str, str] | None:
    if args is None:
        return None
    ticket = ticket_fields(args)
    email = ticket.get("requester_email")
    category = ticket.get("category")
    if isinstance(email, str) and isinstance(category, str):
        return tool.name, normalized_email(email), category
    return None


@dataclass
class _Question:
    settings: Settings
    callback: Emit | None
    id: str = field(default_factory=lambda: uuid4().hex)
    evidence: Grounding = field(default_factory=Grounding)
    tool_calls: int = 0
    plans: int = 0
    existing_filtered_ticket: bool = False
    expired: bool = False

    async def event(self, kind: str, **data: Any) -> None:
        if self.expired and kind != "error":
            return
        event = {"type": kind, "question_id": self.id, **data}
        _append(self.settings.logs_dir / "agent.jsonl", event)
        if self.callback:
            await self.callback(event)

    async def call(self, pool: MCPPool, tool: Tool, args: dict, origin: str = "model") -> tuple[Any, str | None]:
        if self.expired:
            raise asyncio.CancelledError
        call_id = uuid4().hex
        self.tool_calls += 1
        start = time.perf_counter()
        await self.event("tool_call", call_id=call_id, system=tool.system, tool=tool.name, args=args, origin=origin)
        try:
            payload = await pool.call(tool, args)
            self.evidence.observe(payload)
            if tool.name == "it__list_tickets" and args.get("category") and isinstance(payload, list):
                self.existing_filtered_ticket |= any(
                    isinstance(row, dict) and row.get("category") == args["category"]
                    and row.get("status") in {"open", "in_progress"} for row in payload
                )
        except Exception as exc:
            error = f"MCP tool error: {str(exc) or type(exc).__name__}"[:_TOOL_LIMIT]
            await self.event(
                "tool_result", call_id=call_id, system=tool.system, tool=tool.name,
                summary="Tool error", preview=error, ms=round((time.perf_counter() - start) * 1000), error=True,
            )
            return None, error

        summary = f"{len(payload)} item{'s' if len(payload) != 1 else ''}" if isinstance(payload, list) else "Returned"
        await self.event(
            "tool_result", call_id=call_id, system=tool.system, tool=tool.name,
            summary=summary, preview=_preview(payload), ms=round((time.perf_counter() - start) * 1000), error=False,
        )
        return payload, None


class Agent:
    def __init__(self, settings: Settings, *, llm=None, pool_factory=open_pool):
        self.settings = settings
        self.llm = llm if llm is not None else OpenAIChat(settings)
        self.pool_factory = pool_factory
        self._last_tools: set[str] | None = None
        self._write_lock = asyncio.Lock()

    async def run(self, question: str, *, emit: Emit | None = None, approve: Approve | None = None) -> dict:
        state = _Question(self.settings, emit)
        start = time.perf_counter()
        answer = ""
        error = None
        report = state.evidence.report(answer)
        worker = None

        async def execute():
            async with self.pool_factory(self.settings) as pool:
                await self._snapshot(state, pool)
                return await self._chat(question, state, pool, approve)

        try:
            await state.event("question", text=question)
            worker = asyncio.create_task(execute())
            done, _ = await asyncio.wait({worker}, timeout=_QUESTION_TIMEOUT)
            if not done:
                raise TimeoutError
            answer = worker.result().translate(_DASHES)
            report = state.evidence.report(answer)
            await state.event("answer", text=answer)
            await state.event("grounding_report", **report)
        except TimeoutError:
            error = "The question timed out after 90 seconds."
        except LLMError as exc:
            error = str(exc)
        except Exception:
            _LOG.exception("Agent question %s failed", state.id)
            error = "The agent could not complete this question. Check the local agent log."
        finally:
            if worker is not None and not worker.done():
                state.expired = True
                worker.cancel()
                finished, _ = await asyncio.wait({worker}, timeout=5)
                if not finished:
                    worker.cancel()
                    worker.add_done_callback(lambda task: None if task.cancelled() else task.exception())
        if error:
            await state.event("error", message=error)
        return {
            "answer": answer,
            "grounding_report": report,
            "tool_calls": state.tool_calls,
            "elapsed_ms": round((time.perf_counter() - start) * 1000),
            "error": error,
        }

    async def _snapshot(self, state: _Question, pool: MCPPool) -> None:
        names = set(pool.tools)
        new = names - self._last_tools if self._last_tools is not None else set()
        self._last_tools = names
        tools = [
            {
                "name": tool.name, "system": tool.system, "description": tool.description,
                "is_new": tool.name in new, "access": tool.classification.access,
            }
            for tool in pool.tools.values()
        ]
        await state.event(
            "tools_snapshot", tools=tools,
            counts={system: sum(tool.system == system for tool in pool.tools.values()) for system in ("hr", "it")},
            new=sorted(new), problems=pool.problems,
        )

    async def _chat(self, question: str, state: _Question, pool: MCPPool, approve: Approve | None) -> str:
        messages = [
            {"role": "system", "content": _PROMPT.format(today=self.settings.today)},
            {"role": "system", "content": (
                "Report only the requested cohort; omit unrelated names/IDs, including in Not checked. "
                "For group audits, join bulk HR/IT inventories across aliases. Named HR lookups must "
                "include all statuses. An active rehire supersedes an old exit; reuse automatic identity "
                "verification instead of repeating active checks. Future notice needs no rehire check. "
                "Say 'alias match' and 'not in HR, employment unverifiable' where applicable. "
                "Compare last_used_on to last_working_day and flag post-exit use. Use ISO dates and "
                "[HR]/[IT]/[HR+IT] tags. For aggregate questions give counts only, without person rows. "
                "Finish once necessary evidence is complete."
            )},
            {"role": "user", "content": question},
        ]
        allow_write = requested_write(question)
        report_spec = deepcopy(_REPORT_SPEC)
        creation = pool.tools.get("it__create_ticket")
        if creation and allow_write:
            report_spec["function"]["parameters"]["properties"]["proposed_tickets"] = {
                "type": "array", "items": creation.llm_spec()["function"]["parameters"],
                "description": "For an explicit ticket-creation request, submit ALL requested tickets together here for one human approval. This submits proposals only. After the plan is processed, send an empty array. Use an empty array for read-only questions and existing duplicates.",
            }
            report_spec["function"]["parameters"]["required"].append("proposed_tickets")
        specs = [tool.llm_spec() for tool in pool.tools.values()
                 if allow_write or tool.classification.access == "read"]
        if allow_write:
            specs.append(report_spec)
        batch_request = allow_write and bool(re.search(r"\btickets\b", question, re.IGNORECASE))
        staged: list[tuple[str, Tool, dict | None]] = []
        proposals: dict[tuple[str, str, str], str] = {}
        waiting: list[tuple[dict, str]] = []
        checked_active: set[str] = set()
        complete_hr = False
        revised_scope = False
        reminded_write = False
        empty_replies = 0
        reminded_answer = False

        async def finalize_staged() -> dict[str, str]:
            results = await self._plan(state, pool, staged, allow_write, approve)
            for message, primary_id in waiting:
                message["content"] = results[primary_id]
            staged.clear()
            waiting.clear()
            proposals.clear()
            return results

        for iteration in range(_MAX_ITERATIONS):
            available_specs = [spec for spec in specs if not complete_hr or spec["function"]["name"] not in {
                "hr__list_employees", "hr__get_employee", "hr__list_exits",
            }]
            reply = await self.llm.complete(messages, available_specs)
            reports = [call for call in reply.calls if call["function"]["name"] == _REPORT_NAME]
            if len(reply.calls) == 1 and reports:
                report = _arguments(reports[0]["function"]["arguments"])
                tickets = (report or {}).get("proposed_tickets", [])
                if creation and isinstance(tickets, list) and tickets:
                    for item in tickets:
                        args = item if isinstance(item, dict) else None
                        key = _proposal_key(creation, args)
                        if key is not None and key in proposals:
                            continue
                        call_id = uuid4().hex
                        if key is not None:
                            proposals[key] = call_id
                        staged.append((call_id, creation, args))
                if staged:
                    outcomes = await finalize_staged()
                    messages[:] = [*messages[:3],
                        {"role": "assistant", "content": None, "tool_calls": reports},
                        {"role": "tool", "tool_call_id": reports[0]["id"], "content": _json({
                            "outcomes": outcomes,
                            "instruction": "The proposal plan is processed. Report these outcomes with proposed_tickets empty. Do not submit the same tickets again.",
                        })},
                    ]
                    continue
                rendered = _render_report(report or {})
                if rendered is None:
                    messages.extend([
                        {"role": "assistant", "content": None, "tool_calls": reports},
                        {"role": "tool", "tool_call_id": reports[0]["id"], "content": (
                            "Invalid report. Supply a conclusion string, findings array with text, "
                            "a boolean matches_query and HR/IT/HR+IT source per row, and a limitations array."
                        )},
                    ])
                    continue
                if rendered:
                    unsupported = state.evidence.report(rendered)["ungrounded"]
                    if unsupported:
                        messages.append({"role": "system", "content": (
                            "The proposed report contains identifiers absent from tool results: "
                            + ", ".join(unsupported)
                            + ". Correct the report from the observed tool results before finishing."
                        )})
                        continue
                    if allow_write and not state.plans and not state.existing_filtered_ticket and not reminded_write:
                        reminded_write = True
                        messages.append({"role": "system", "content": (
                            "The user requested ticket creation. A report does not submit proposals "
                            "for approval. Call create_ticket for each requested matching person with "
                            "their grounded email, unless a read proves an existing duplicate. "
                            "All proposals will be reviewed together before execution."
                        )})
                        continue
                    return rendered
            if not reply.calls:
                if staged:
                    await finalize_staged()
                    continue
                if not reply.content or not reply.content.strip():
                    empty_replies += 1
                    if empty_replies > 1:
                        raise LLMError("The model returned an empty answer.")
                    messages.append({"role": "system", "content": (
                        "Your last response contained no answer or tool calls. Continue the audit: "
                        "finish any missing cohort reads, then return a concise grounded answer "
                        "using the available tools as needed. Do not stop with an empty response."
                    )})
                    continue
                if state.tool_calls and not allow_write and not reminded_answer and not re.search(
                    r"\[(?:HR|IT|HR\+IT)\]", reply.content, re.IGNORECASE,
                ):
                    reminded_answer = True
                    messages.extend([
                        {"role": "assistant", "content": reply.content},
                        {"role": "system", "content": (
                            "Answer the original user question now from the tool evidence already read. "
                            "A greeting, progress statement or offer to help is not a completed audit. "
                            "Use source tags for findings and a Not checked section for limitations. "
                            "If more evidence is essential, call the appropriate listed read tool."
                        )},
                    ])
                    continue
                limitations = re.split(r"(?i)\*{0,2}Not checked\*{0,2}\s*:", reply.content, maxsplit=1)
                identifier_pattern = r"@|\b(?:E|LT|PH|BD|MN|T)[-\u2010-\u2015]\d+"
                identifying_coverage = any(
                    re.match(
                        r"^\s*(?:#{1,6}\s+|[-*+]\s+)?(?:\*\*|__)?"
                        r"(?:All\s+other\b|Excluded\b|For\s+completeness\b|Coverage\b)",
                        paragraph, re.IGNORECASE,
                    ) and re.search(identifier_pattern, paragraph, re.IGNORECASE)
                    for paragraph in re.split(r"\n\s*\n", reply.content)
                )
                identifying_limitations = len(limitations) == 2 and re.search(
                    identifier_pattern, limitations[1], re.IGNORECASE,
                )
                if not revised_scope and (identifying_limitations or identifying_coverage):
                    revised_scope = True
                    messages.extend([
                        {"role": "assistant", "content": reply.content},
                        {"role": "system", "content": (
                            "Revise the answer to keep findings within the requested result set. "
                            "The Not checked section must describe unchecked capabilities or query "
                            "coverage without names, emails or identifiers of unrelated people. "
                            "Omit identifier-bearing coverage paragraphs and negative examples that "
                            "fall outside the requested filters. Preserve all requested findings, "
                            "including direct answers about named people and rehires. "
                            "If a requested cohort member still needs an asset lookup, complete that "
                            "lookup before answering. Preserve supported findings and source tags."
                        )},
                    ])
                    continue
                return reply.content.strip()
            messages.append({"role": "assistant", "content": reply.content, "tool_calls": reply.calls})

            outputs = {}
            reads = []
            writes = []
            for call in reply.calls:
                call_id = call["id"]
                tool = pool.tools.get(call["function"]["name"])
                args = _arguments(call["function"]["arguments"])
                if tool is None:
                    outputs[call_id] = "Tool unavailable in this question's live inventory."
                elif tool.classification.access == "read":
                    if args is None:
                        outputs[call_id] = "Tool arguments must be a valid JSON object."
                    elif argument_error := _read_arguments_error(tool, args):
                        outputs[call_id] = argument_error
                    else:
                        reads.append((call_id, tool, args))
                else:
                    writes.append((call_id, tool, args))

            results = await asyncio.gather(*(state.call(pool, tool, args) for _, tool, args in reads))
            cohort_emails = set()
            for (call_id, tool, args), (payload, error) in zip(reads, results):
                outputs[call_id] = error if error else _model_preview(payload)
                if tool.system == "hr" and not error:
                    records = payload if isinstance(payload, list) else [payload]
                    if tool.original_name == "list_employees" and not any(
                        args.get(key) for key in ("status", "department", "email")
                    ) and len(records) < args.get("limit", 100):
                        complete_hr = True
                    if args.get("status") == "active" and args.get("email"):
                        checked_active.add(normalized_email(args["email"]))
                    cohort_emails.update(
                        normalized_email(row["work_email"]) for row in records
                        if isinstance(row, dict) and row.get("status") in {"exited", "notice"}
                        and isinstance(row.get("work_email"), str)
                    )

            queued = {}
            repeated = False
            if writes:
                first = writes[0]
                stage_single = (
                    batch_request and len(writes) == 1 and first[1].name == "it__create_ticket"
                    and first[2] is not None and validate_ticket(first[2], state.evidence) is None
                    and iteration < _MAX_ITERATIONS - 2
                )
                if staged or stage_single:
                    for call_id, tool, args in writes:
                        key = _proposal_key(tool, args)
                        if key is not None and key in proposals:
                            queued[call_id] = proposals[key]
                            repeated = True
                            continue
                        if key is not None:
                            proposals[key] = call_id
                        staged.append((call_id, tool, args))
                        queued[call_id] = call_id
                else:
                    outputs.update(await self._plan(state, pool, writes, allow_write, approve))
            for call in reply.calls:
                call_id = call["id"]
                message = {"role": "tool", "tool_call_id": call_id, "content": outputs.get(call_id, _QUEUED)}
                messages.append(message)
                if call_id in queued:
                    waiting.append((message, queued[call_id]))
            lookup = pool.tools.get("hr__list_employees")
            if cohort_emails and not complete_hr and lookup and lookup.classification.access == "read":
                checks = [(uuid4().hex, {"limit": 200})] if cohort_emails - checked_active else []
                if checks:
                    messages.append({"role": "assistant", "content": None, "tool_calls": [
                        {"id": call_id, "type": "function", "function": {
                            "name": lookup.name, "arguments": _json(args),
                        }} for call_id, args in checks
                    ]})
                    verified = await asyncio.gather(*(
                        state.call(pool, lookup, args, origin="identity") for _, args in checks
                    ))
                    for (call_id, args), (payload, error) in zip(checks, verified):
                        if not error and isinstance(payload, list) and len(payload) < args["limit"]:
                            complete_hr = True
                            active_emails = {
                                normalized_email(row["work_email"]) for row in payload
                                if isinstance(row, dict) and row.get("status") == "active"
                                and isinstance(row.get("work_email"), str)
                            }
                            inventory_size = len(payload)
                            identities = [{**{key: row.get(key) for key in (
                                "employee_id", "full_name", "work_email", "email_aliases",
                                "department", "status", "last_working_day", "rehire_of",
                            )}, "is_leaver": (
                                row.get("status") == "exited" and bool(row.get("last_working_day"))
                                and row["last_working_day"] <= self.settings.today
                                and normalized_email(row.get("work_email", "")) not in active_emails
                            )} for row in payload if isinstance(row, dict) and (
                                normalized_email(row.get("work_email", "")) in cohort_emails
                                or any(normalized_email(alias) in cohort_emails for alias in row.get("email_aliases", []))
                            )]
                            payload = {
                                "identity_verification": f"Checked all {inventory_size} HR records for current or historical matches to the previous cohort. Only matching identities are included below; no further active-record checks are needed for this cohort.",
                                "matching_records": identities,
                            }
                        messages.append({"role": "tool", "tool_call_id": call_id,
                                         "content": error or _model_preview(payload)})
            if staged and (repeated or iteration >= _MAX_ITERATIONS - 2):
                await finalize_staged()

        raise LLMError(f"The model reached the {_MAX_ITERATIONS}-iteration tool limit.")

    async def _duplicate(self, state: _Question, pool: MCPPool, args: dict) -> tuple[bool, str | None]:
        lookup = pool.tools.get("it__list_tickets")
        if lookup is None or lookup.classification.access != "read":
            return False, "An identified read tool is required to check for duplicate tickets."
        ticket = ticket_fields(args)
        email = normalized_email(ticket["requester_email"])
        category = ticket["category"]
        for identity_email in sorted(state.evidence.identity_emails.get(email, {email})):
            for status in ("open", "in_progress"):
                payload, error = await state.call(
                    pool, lookup, {"requester_email": identity_email, "category": category, "status": status, "limit": 1},
                    origin="idempotency",
                )
                if error:
                    return False, "The duplicate check failed."
                if isinstance(payload, dict) and "ticket_id" in payload:
                    payload = [payload]
                if not isinstance(payload, list) or any(not isinstance(item, dict) for item in payload):
                    return False, "The duplicate check returned an unexpected result."
                if any(
                    isinstance(item.get("requester_email"), str)
                    and normalized_email(item["requester_email"]) == identity_email
                    and item.get("category") == category and item.get("status") == status
                    for item in payload
                ):
                    return True, None
        return False, None

    async def _plan(self, state: _Question, pool: MCPPool, writes: list, allow_write: bool, approve: Approve | None):
        if state.expired:
            raise asyncio.CancelledError
        state.plans += 1
        async def prepare(call_id: str, tool: Tool, args: dict | None) -> dict:
            is_ticket = tool.name == "it__create_ticket"
            if not allow_write:
                blocked = "The question did not explicitly request a ticket change."
            elif not is_ticket:
                blocked = "This write tool is outside ExitGuard's ticket-creation policy."
            elif args is None:
                blocked = "Tool arguments must be a valid JSON object."
            else:
                blocked = validate_ticket(args, state.evidence)
            duplicate = False
            if not blocked:
                duplicate, blocked = await self._duplicate(state, pool, args)
            return {
                "id": call_id, "tool": tool.name, "system": tool.system, "args": args or {},
                "description": ticket_description(args or {}) if is_ticket else f"Run {tool.name}",
                "duplicate": duplicate, "blocked": blocked,
            }

        items = await asyncio.gather(*(prepare(call_id, tool, args) for call_id, tool, args in writes))
        plan_id = uuid4().hex
        plan = {"plan_id": plan_id, "items": items}
        outcomes = {}
        selected = set()
        eligible = {item["id"] for item in items if not item["blocked"] and not item["duplicate"]}

        try:
            await state.event("approval_required", **plan)
            if approve and eligible:
                selected = eligible.intersection(await approve(plan))
            for item in items:
                item_id = item["id"]
                if item["blocked"]:
                    outcomes[item_id] = ("blocked", item["blocked"])
                elif item["duplicate"]:
                    outcomes[item_id] = ("duplicate", "Duplicate open ticket, skipped.")
                elif item_id not in selected:
                    outcomes[item_id] = ("rejected", "Rejected by operator.")
                else:
                    async with self._write_lock:
                        duplicate, blocked = await self._duplicate(state, pool, item["args"])
                        if blocked:
                            outcomes[item_id] = ("blocked", blocked)
                        elif duplicate:
                            outcomes[item_id] = ("duplicate", "Duplicate open ticket, skipped.")
                        else:
                            outcomes[item_id] = ("approved", "Write started. Outcome was not confirmed.")
                            payload, error = await state.call(pool, pool.tools[item["tool"]], item["args"], origin="approval")
                            outcomes[item_id] = ("approved", error if error else _preview(payload))
        finally:
            results = []
            for item in items:
                item_id = item["id"]
                if item_id in outcomes:
                    decision, result = outcomes[item_id]
                elif item_id in selected:
                    decision, result = "approved", "Write was not attempted before the question ended."
                else:
                    decision, result = "rejected", "No operator approval recorded."
                _append(self.settings.logs_dir / "audit.jsonl", {
                    "question_id": state.id, "plan_id": plan_id, "tool": item["tool"],
                    "args": item["args"], "decision": decision, "result": result,
                })
                results.append({"id": item_id, "decision": decision, "result": result})
        await state.event("approval_result", plan_id=plan_id, items=results)
        return {item["id"]: item["result"] for item in results}
