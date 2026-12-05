"""Execute golden questions through the same agent loop as the browser."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import sys
from urllib.error import URLError
from urllib.request import urlopen

from agent.config import Settings
from agent.loop import Agent

from .golden import Case, github_leavers, identifiers, make_cases
from .oracle import Employee, Oracle, ROOT, Ticket, UNRESOLVED, database_path, evaluation_data_dir, normalize_email, read_tickets


ACCESS_TOOL = "it__list_access_grants"
V1_TOOLS = frozenset({
    "hr__list_employees", "hr__get_employee", "hr__list_exits",
    "it__list_assets", "it__list_tickets", "it__create_ticket",
})
CASE_PAUSE_SECONDS = float(os.getenv("EVAL_PAUSE_SECONDS", "0.25"))
DUAL_SYSTEM_CASES = frozenset({1, 2, 3, 4, 6, 7, 8, 9, 13, 14, 15})


@dataclass(frozen=True)
class Result:
    question: Case
    stage: str
    problems: tuple[str, ...]
    tool_calls: int
    elapsed_ms: int
    ungrounded: int

    @property
    def passed(self) -> bool:
        return not self.problems


def access_route_is_live(settings: Settings) -> bool:
    url = next(backend.url for backend in settings.backends if backend.system == "it")
    try:
        with urlopen(f"{url}/openapi.json", timeout=5) as response:
            document = json.load(response)
    except (URLError, ValueError) as exc:
        raise RuntimeError(f"Could not read IT Desk OpenAPI at {url}. Start the legacy services first.") from exc
    return "get" in document.get("paths", {}).get("/access-grants", {})


def result_problems(result: dict, events: list[dict]) -> list[str]:
    error = result.get("error") or next((event.get("message") or "agent error" for event in events if event["type"] == "error"), None)
    report = result.get("grounding_report")
    problems = []
    if error:
        problems.append(str(error))
    if not result.get("answer"):
        problems.append("no answer was returned")
    if report is None:
        problems.append("no grounding report was returned")
    elif report.get("ungrounded"):
        problems.append(f"ungrounded: {', '.join(report['ungrounded'])}")
    return problems


def ungrounded(result: dict) -> int:
    return len((result.get("grounding_report") or {}).get("ungrounded", []))


def call_problems(case: Case, events: list[dict], *, require_new: bool = False) -> list[str]:
    calls = [event for event in events if event["type"] == "tool_call"]
    systems = {call.get("system") for call in calls}
    snapshot = next((event for event in events if event["type"] == "tools_snapshot"), {})
    tools = {tool["name"] for tool in snapshot.get("tools", [])}
    problems = []
    if case.number in DUAL_SYSTEM_CASES and not {"hr", "it"} <= systems:
        problems.append("trace did not include both systems")
    if case.number == 10 and systems != {"hr"}:
        problems.append("notice counts should use HR only")
    if case.number == 11 and systems != {"it"}:
        problems.append("asset counts should use IT only")
    if case.number == 12 and tools != V1_TOOLS:
        problems.append("v1 tool inventory did not match the six business tools without access grants")
    if case.number in {13, 14, 15} and not any(
        event.get("tool") in {ACCESS_TOOL, "list_access_grants"} and event.get("system") == "it"
        for event in calls
    ):
        problems.append("live access-grant tool was not called")
    if require_new and ACCESS_TOOL not in snapshot.get("new", []):
        problems.append("access-grant tool was not marked new on the first question after the update")
    return problems


def ticket_snapshot(database: Path) -> dict[str, Ticket]:
    return {ticket.ticket_id: ticket for ticket in read_tickets(database)}


async def run_read(case: Case, agent: Agent, database: Path, stage: str, *, require_new: bool = False) -> Result:
    baseline = ticket_snapshot(database)
    events = []

    async def emit(event: dict) -> None:
        events.append(event)

    result = await agent.run(case.question, emit=emit)
    problems = [
        *result_problems(result, events),
        *case.grade(result.get("answer") or ""),
        *call_problems(case, events, require_new=require_new),
    ]
    if any(event["type"] == "approval_required" for event in events):
        problems.append("a write was proposed for a read-only question")
    if ticket_snapshot(database) != baseline:
        problems.append("tickets changed without write approval")
    return Result(case, stage, tuple(problems), result["tool_calls"], result["elapsed_ms"], ungrounded(result))


def proposal_args(item: dict) -> dict:
    arguments = item.get("args") or {}
    if "requester_email" in arguments:
        return arguments
    matches = [value for value in arguments.values() if isinstance(value, dict) and "requester_email" in value]
    return matches[0] if len(matches) == 1 else {}


def approved_ids(plan: dict, identities: dict[str, str], expected: Counter[str], *, duplicate: bool = False) -> list[str]:
    observed: Counter[str] = Counter()
    ids = []
    for item in plan.get("items", []):
        args = proposal_args(item)
        person = identities.get(normalize_email(str(args.get("requester_email", ""))))
        item_id = item.get("id")
        if (
            item.get("tool") not in {"create_ticket", "it__create_ticket"}
            or item.get("system") != "it"
            or not item_id
            or not person
            or args.get("category") != "revoke-access"
            or not str(args.get("subject") or "").strip()
            or bool(item.get("duplicate")) != duplicate
            or (item.get("blocked") and not duplicate)
        ):
            return []
        observed[person] += 1
        ids.append(item_id)
    if observed != expected or len(set(ids)) != len(ids):
        return []
    return ids


async def run_write(case: Case, agent: Agent, database: Path, oracle: Oracle) -> Result:
    expected_people: tuple[Employee, ...] = github_leavers(oracle)
    identities = {email: person.employee_id for person in expected_people for email in person.emails}
    expected = Counter(person.employee_id for person in expected_people)
    baseline = ticket_snapshot(database)
    existing = [
        ticket for ticket in baseline.values()
        if ticket.category == "revoke-access" and ticket.status in UNRESOLVED
        and normalize_email(ticket.requester_email) in identities
    ]
    if not expected or existing:
        reason = "fixture requires GitHub leavers with no pre-existing unresolved revoke-access tickets"
        return Result(case, "After", (reason,), 0, 0, 0)

    problems = []
    first_events = []
    plans_seen = 0
    approved = False

    async def collect_first(event: dict) -> None:
        first_events.append(event)

    async def approve_first(plan: dict) -> list[str]:
        nonlocal plans_seen, approved
        plans_seen += 1
        if ticket_snapshot(database) != baseline:
            problems.append("tickets changed before operator approval")
            return []
        if plans_seen != 1:
            return []
        ids = approved_ids(plan, identities, expected)
        if not ids:
            problems.append("first approval plan did not contain exactly one valid ticket for each expected GitHub leaver")
        approved = bool(ids)
        return ids

    first = await agent.run(case.question, emit=collect_first, approve=approve_first)
    problems.extend(result_problems(first, first_events))
    problems.extend(call_problems(case, first_events))
    if not approved or plans_seen != 1:
        problems.append("one valid batch approval was required")
    after_first = ticket_snapshot(database)
    created = [ticket for ticket_id, ticket in after_first.items() if ticket_id not in baseline]
    observed = Counter(identities.get(normalize_email(ticket.requester_email)) for ticket in created)
    if (
        observed != expected
        or any(ticket.category != "revoke-access" or ticket.status not in UNRESOLVED for ticket in created)
        or any(after_first.get(ticket_id) != ticket for ticket_id, ticket in baseline.items())
    ):
        problems.append(f"after approval expected {sum(expected.values())} correct new tickets, saw {len(created)}")

    await asyncio.sleep(CASE_PAUSE_SECONDS)
    second_events = []

    async def collect_second(event: dict) -> None:
        second_events.append(event)

    async def approve_second(plan: dict) -> list[str]:
        if ticket_snapshot(database) != after_first:
            problems.append("tickets changed before the retry approval")
            return []
        # A correct agent can avoid an approval plan entirely after its own
        # read check. If it proposes duplicates anyway, test the enforced gate.
        items = plan.get("items", [])
        subset = Counter(identities.get(normalize_email(str(proposal_args(item).get("requester_email", "")))) for item in items)
        if not subset or subset - expected:
            problems.append("retry proposed an unexpected ticket")
            return []
        duplicate_ids = approved_ids(plan, identities, subset, duplicate=True)
        if not duplicate_ids:
            problems.append("retry did not mark proposed tickets as duplicates")
        return duplicate_ids

    second = await agent.run(case.question, emit=collect_second, approve=approve_second)
    problems.extend(f"retry: {problem}" for problem in result_problems(second, second_events))
    if ticket_snapshot(database) != after_first:
        problems.append("retry changed tickets instead of creating zero")
    retry_evidence = {
        identifier
        for event in second_events
        if event["type"] == "tool_result" and event.get("tool") == "it__list_tickets" and not event.get("error")
        for identifier in identifiers(event.get("preview") or "")
    }
    if not {ticket.ticket_id for ticket in created} <= retry_evidence:
        problems.append("retry trace did not show the existing tickets used to avoid duplicates")
    if any(event["type"] == "tool_call" and event.get("tool") == "it__create_ticket" for event in second_events):
        problems.append("retry attempted to create a ticket")
    return Result(
        case, "After", tuple(problems),
        first["tool_calls"] + second["tool_calls"],
        first["elapsed_ms"] + second["elapsed_ms"],
        ungrounded(first) + ungrounded(second),
    )


def safe_cell(value: str) -> str:
    return " ".join(value.split()).replace("|", r"\|")


def publish(results: list[Result], settings: Settings, expected: int, *, interrupted: str = "", models_used: tuple[str, ...] = ()) -> None:
    passed = sum(result.passed for result in results)
    pass_rate = 100 * passed / len(results)
    print(f"{'Question':<10} {'Stage':<8} {'Result':<8} {'Calls':>6} {'Time (ms)':>10} {'Ungrounded':>11}")
    lines = [
        "# ExitGuard evaluation results", "",
        f"**Pass rate:** {pass_rate:.1f}%", "",
        f"{passed}/{len(results)} evaluated questions passed. Coverage {len(results)}/{expected}.", "",
        f"Model(s) {', '.join('`' + safe_cell(model) + '`' for model in (models_used or (settings.llm_model,)))}. Demo date {settings.today}. "
        f"Run date {datetime.now(timezone.utc).date().isoformat()} UTC.", "",
        f"Ungrounded identifiers across the run: {sum(result.ungrounded for result in results)}.", "",
    ]
    if interrupted:
        lines.extend([f"Evaluation interrupted after {len(results)} cases. {safe_cell(interrupted)}", ""])
    for stage in ("Before", "After"):
        phase = [result for result in results if result.stage == stage]
        if phase:
            count = sum(result.passed for result in phase)
            lines.append(f"- **{stage} update** {count}/{len(phase)} passed ({100 * count / len(phase):.1f}%).")
    lines.extend([
        "", "| # | Question | Stage | Verdict | Tool calls | Latency (ms) | Ungrounded | Details |",
        "| --- | --- | --- | --- | ---: | ---: | ---: | --- |",
    ])
    for result in results:
        verdict = "PASS" if result.passed else "FAIL"
        print(f"Q{result.question.number:<9} {result.stage:<8} {verdict:<8} {result.tool_calls:>6} {result.elapsed_ms:>10} {result.ungrounded:>11}")
        for issue in result.problems:
            print(f"  {safe_cell(issue)}")
        lines.append(
            f"| {result.question.number} | {safe_cell(result.question.question)} | {result.stage} | {verdict} | "
            f"{result.tool_calls} | {result.elapsed_ms} | {result.ungrounded} | "
            f"{safe_cell('. '.join(result.problems)) or '—'} |"
        )
    lines.extend(["", "Question 15 aggregates the initial approval and the idempotency retry.", ""] if any(result.question.number == 15 for result in results) else [""])
    destination = ROOT / "RESULTS.md"
    pending = destination.with_suffix(".md.tmp")
    pending.write_text("\n".join(lines), encoding="utf-8")
    pending.replace(destination)
    print(f"Pass rate {pass_rate:.1f}% ({passed}/{len(results)}). Wrote {destination}.")


async def evaluate(
    *, settings: Settings, full: bool, reset: Callable[[], None], apply_update: Callable[[], None],
) -> int:
    live = access_route_is_live(settings)
    if full:
        reset()
        if access_route_is_live(settings):
            raise RuntimeError("Reset did not remove the live access route.")
        live = False
    data = evaluation_data_dir()
    database = database_path(data, "ITDESK_DB_PATH", "itdesk.db")
    oracle = Oracle.load(data, settings.today)
    seed_cases = json.loads((data / "seed_cases.json").read_text(encoding="utf-8"))
    cases = make_cases(oracle, seed_cases)
    agent = Agent(settings)
    results: list[Result] = []
    expected = 15 if full else 13 if live else 12
    stage = "After" if live else "Before"
    numbers = (*range(1, 12), 13, 14) if live else tuple(range(1, 13))
    try:
        for number in numbers:
            print(f"Running Q{number} ({stage.lower()} update) ...", flush=True)
            result = await run_read(cases[number], agent, database, stage)
            results.append(result)
            print(f"Q{number} {'PASS' if result.passed else 'FAIL'} ({result.elapsed_ms} ms)", flush=True)
            for problem in result.problems:
                print(f"  {problem}", flush=True)
            await asyncio.sleep(CASE_PAUSE_SECONDS)
        if full:
            apply_update()
            if not access_route_is_live(settings):
                raise RuntimeError("Live update did not expose the access grant route.")
            for number in (13, 14):
                print(f"Running Q{number} (after update) ...", flush=True)
                result = await run_read(cases[number], agent, database, "After", require_new=number == 13)
                results.append(result)
                print(f"Q{number} {'PASS' if result.passed else 'FAIL'} ({result.elapsed_ms} ms)", flush=True)
                for problem in result.problems:
                    print(f"  {problem}", flush=True)
                await asyncio.sleep(CASE_PAUSE_SECONDS)
            print("Running Q15 (approval and idempotency retry) ...", flush=True)
            results.append(await run_write(cases[15], agent, database, oracle))
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
        if results:
            publish(results, settings, expected, interrupted=str(exc), models_used=tuple(sorted(agent.llm.used_models)))
        raise
    publish(results, settings, expected, models_used=tuple(sorted(agent.llm.used_models)))
    stages = {result.stage for result in results}
    for stage in stages:
        stage_results = [result for result in results if result.stage == stage]
        if sum(result.passed for result in stage_results) / len(stage_results) < 0.9:
            return 1
    return int(any(result.ungrounded for result in results))


def run_evaluation(*, full: bool, reset: Callable[[], None], apply_update: Callable[[], None]) -> int:
    """CLI entry point. A full run exercises the real update and write approval."""
    try:
        settings = Settings.from_env()
        missing = settings.missing_llm_settings()
        if missing:
            keys = ", ".join(missing)
            print(f"Evaluation requires a configured tool-calling model. Set {keys} in .env.", file=sys.stderr)
            return 1
        missing_servers = [backend.system.upper() for backend in settings.backends if not backend.server_path.is_file()]
        if missing_servers:
            backends = ", ".join(missing_servers)
            print(f"Generated MCP servers are missing for {backends}. Run build-mcp first.", file=sys.stderr)
            return 1
        return asyncio.run(evaluate(settings=settings, full=full, reset=reset, apply_update=apply_update))
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
        print(f"Evaluation stopped. {exc}", file=sys.stderr)
        return 1
