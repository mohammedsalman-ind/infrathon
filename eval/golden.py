"""Golden questions and deterministic scoring against the SQLite oracle."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
import re

from .oracle import Asset, Employee, Oracle, normalize_email


IDENTIFIER = re.compile(
    r"(?<![\w@.-])(?:[A-Z0-9][A-Z0-9._%+-]*@[A-Z0-9-]+(?:\.[A-Z0-9-]+)+"
    r"|(?:E|LT|PH|BD|MN|T)-\d+)\b",
    re.IGNORECASE,
)
AFTER_EXIT = re.compile(
    r"\b(?:post[- ](?:exit|departure|employment|offboarding)|"
    r"(?:after|later than) (?:\w+ ){0,4}(?:exit|depart\w*|leav\w*|last (?:working )?day|"
    r"last_working_day|offboarding|separat\w*|termination))\b",
    re.IGNORECASE,
)
NEGATED = re.compile(r"\b(?:no|none|not|never|false|unused|n/a)\b", re.IGNORECASE)
Predicate = Callable[[str], str | None]


def identifiers(text: str) -> frozenset[str]:
    return frozenset(
        token.lower() if "@" in token else token.upper()
        for token in IDENTIFIER.findall(text)
    )


@dataclass(frozen=True)
class Case:
    number: int
    question: str
    required: frozenset[str] = frozenset()
    allowed: frozenset[str] = frozenset()
    checks: tuple[Predicate, ...] = ()

    def grade(self, answer: str) -> list[str]:
        mentioned = identifiers(answer)
        missing = self.required - mentioned
        unexpected = mentioned - self.required - self.allowed
        problems = []
        if missing:
            problems.append(f"missing {', '.join(sorted(missing))}")
        if unexpected:
            problems.append(f"unexpected {', '.join(sorted(unexpected))}")
        problems.extend(problem for check in self.checks if (problem := check(answer)))
        return problems


def people_case(
    number: int,
    question: str,
    people: Iterable[Employee],
    *,
    assets: Iterable[Asset] = (),
    require_assets: bool = False,
    allowed: Iterable[str] = (),
    checks: tuple[Predicate, ...] = (),
) -> Case:
    people = tuple(people)
    tags = frozenset(asset.asset_tag for asset in assets)
    emails = frozenset(email for person in people for email in person.emails)
    return Case(
        number,
        question,
        frozenset(person.employee_id for person in people) | (tags if require_assets else frozenset()),
        emails | tags | frozenset(allowed),
        checks,
    )


def positive_match(pattern: str, failure: str) -> Predicate:
    def grade(answer: str) -> str | None:
        return None if re.search(pattern, answer, re.IGNORECASE) else failure

    return grade


def count_check(expected: dict[str, int], dimensions: Iterable[str]) -> Predicate:
    def grade(answer: str) -> str | None:
        # Each cell or bullet may put the dimension on either side of the count.
        # Word anchors keep department and asset types from matching one another.
        available = sorted(dimensions, key=len, reverse=True)
        labels = {label: re.escape(label) + (r"s?" if not label.endswith("s") else "") for label in available}
        dimension_pattern = "|".join(labels.values())
        observations: dict[str, set[int]] = {label: set() for label in available}
        for line in answer.splitlines():
            line = re.sub(r"[*_`]", "", line)
            matches = list(re.finditer(rf"\b(?:{dimension_pattern})\b", line, re.IGNORECASE))
            for index, match in enumerate(matches):
                label = next(name for name, pattern in labels.items() if re.fullmatch(pattern, match[0], re.IGNORECASE))
                next_start = matches[index + 1].start() if index + 1 < len(matches) else len(line)
                left_start = matches[index - 1].end() if index else 0
                after = re.match(r"^(?:\s|[|:=(–—-])*(\d+)\b", line[match.end():next_start])
                before = re.search(r"\b(\d+)(?:\s+(?:people|employees|assets|devices|assigned|in|for|on|notice))*[\s|:–—-]*$", line[left_start:match.start()], re.IGNORECASE)
                if after or before:
                    observations[label].add(int((after or before)[1]))
        bad = [
            f"{label} ({expected.get(label, 0)})"
            for label in available
            if observations[label] != {expected.get(label, 0)}
            and (label in expected or observations[label])
        ]
        return f"missing or incorrect counts for {', '.join(bad)}" if bad else None

    return grade


def rehire_check(answer: str) -> str | None:
    prose = re.sub(r"[\*_#`]", "", answer)
    no = re.search(r"(?:^\s*no\b|\b(?:not|isn't) an? (?:ex|former)[- ]employee\b)", prose, re.IGNORECASE)
    current = re.search(r"\b(?:active|current(?:ly)? employed|rehir\w*)\b", prose, re.IGNORECASE)
    if not no or not current:
        return "rehire must be identified as currently employed"
    return None


def missing_access_check(names: Iterable[str]) -> Predicate:
    names = tuple({name.casefold() for name in names})

    def grade(answer: str) -> str | None:
        prose = re.sub(r"[*`]", "", answer).replace("_", " ").casefold()
        if any(re.search(rf"\b{re.escape(name)}\b", prose) for name in names):
            return "named a person without access data"
        available = re.search(r"access[- ]grant|github access|aws access|lists? (?:active )?access|access[- ]listing", prose)
        missing = re.search(
            r"\b(?:no|without|lack\w*|missing|do not have|don't have|don’t have) "
            r"(?:[a-z]+[ -]+){0,4}(?:tools?|endpoints?|data|visibility|way)\b"
            r"|\b(?:tools?|endpoints?|access[- ]grants?|data)\b[^.!?\n]{0,45}"
            r"\b(?:unavailable|not (?:available|listed|exposed|supported))\b"
            r"|\b(?:does not|doesn't|doesn’t|cannot|can't|can’t) (?:expose|provide|list) "
            r"(?:[a-z]+[ -]+){0,4}(?:access[- ]grants?|active access)\b",
            prose,
        )
        if not available or not missing:
            return "missing access capability was not stated"
        return None

    return grade


def table_cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def post_exit_check(expected: frozenset[str], all_people: frozenset[str]) -> Predicate:
    def grade(answer: str) -> str | None:
        flagged = set()
        flag_columns = []
        marked_section = False
        for line in answer.splitlines():
            people = identifiers(line) & all_people
            cells = table_cells(line) if "|" in line else []
            if cells and not people and any(AFTER_EXIT.search(cell) for cell in cells):
                flag_columns = [index for index, cell in enumerate(cells) if AFTER_EXIT.search(cell)]
            if cells and people:
                for index in flag_columns:
                    if index < len(cells) and re.search(r"\b(?:yes|true|flagged)\b|⚠|\d{4}-\d{2}-\d{2}", cells[index], re.IGNORECASE):
                        flagged.update(people)
            if not cells:
                flag_columns = []
            has_flag = AFTER_EXIT.search(line) is not None and not NEGATED.search(line)
            if people and (has_flag or marked_section or "⚠" in line):
                flagged.update(people)
            if not people and not cells and line.strip():
                marked_section = has_flag and (line.rstrip().endswith(":") or line.lstrip().startswith("#"))
        if flagged != expected:
            return f"incorrect post-exit usage flags (expected {', '.join(sorted(expected)) or 'none'})"
        return None

    return grade


def date_pattern(day: date) -> str:
    month = day.strftime("%B")
    month_text = rf"(?:{re.escape(month)}|{re.escape(month[:3])})\.?"
    day_text = rf"0?{day.day}(?:st|nd|rd|th)?" if day.day < 10 else rf"{day.day}(?:st|nd|rd|th)?"
    return rf"(?:{day.isoformat()}|{month_text}\s+{day_text}|{day_text}\s+{month_text})\b"


def notice_access_check(expected: dict[str, tuple[date, set[str]]], all_systems: set[str]) -> Predicate:
    system_pattern = re.compile(rf"\b(?:{'|'.join(map(re.escape, sorted(all_systems)))})\b", re.IGNORECASE)

    def grade(answer: str) -> str | None:
        sections: dict[str, list[str]] = {employee_id: [] for employee_id in expected}
        current = set()
        for line in answer.splitlines():
            if re.match(r"^\s*\**not checked\b", line, re.IGNORECASE):
                current = set()
            people = identifiers(line) & expected.keys()
            if people:
                current = people
            for employee_id in current:
                sections[employee_id].append(line)
        bad = []
        for employee_id, (deadline, systems) in expected.items():
            context = "\n".join(sections[employee_id])
            mentioned_systems = {system.lower() for system in system_pattern.findall(context)}
            if mentioned_systems != systems or not re.search(date_pattern(deadline), context, re.IGNORECASE):
                bad.append(employee_id)
        return f"missing or incorrect access systems or last day for {', '.join(bad)}" if bad else None

    return grade


def flatten_assets(assets_by_person: dict[Employee, tuple[Asset, ...]]) -> Iterable[Asset]:
    return (asset for assets in assets_by_person.values() for asset in assets)


def github_leavers(oracle: Oracle) -> tuple[Employee, ...]:
    return tuple(person for person in oracle.leavers() if oracle.active_grants(person, systems=frozenset({"github"})))


def make_cases(oracle: Oracle, seed_cases: dict) -> dict[int, Case]:
    recent = oracle.leavers(recent_days=30)
    all_leavers = oracle.leavers()
    notice = oracle.on_notice()
    laptops = {person: oracle.assigned_assets(person, asset_type="laptop") for person in recent}
    assigned = {person: oracle.assigned_assets(person) for person in recent}
    upcoming = {person: oracle.assigned_assets(person) for person in oracle.on_notice(within_days=14)}
    ticket_holders = {person: oracle.open_tickets(person) for person in all_leavers}
    older = {person: oracle.assigned_assets(person) for person in oracle.leavers(older_than=90)}
    rehire = seed_cases["D"]
    current = next(person for person in oracle.employees if person.employee_id == rehire["active_employee_id"])
    alias_tag = seed_cases["F"]["alias"]["asset_tag"]
    alias_asset = next(asset for asset in oracle.assets if asset.asset_tag == alias_tag)
    alias_owner = next(person for person in oracle.employees if normalize_email(alias_asset.owner_email) in person.emails)
    unverifiable = oracle.unverifiable_assets()
    phone_holders = {
        person: (*returned, *phones)
        for person in all_leavers
        if (phones := oracle.assigned_assets(person, asset_type="phone"))
        and (returned := tuple(
            asset for asset in oracle.assets
            if asset.asset_type == "laptop" and asset.status == "returned"
            and normalize_email(asset.owner_email) in person.emails
        ))
    }
    departments = {person.department for person in oracle.employees}
    asset_types = {asset.asset_type for asset in oracle.assets}
    notice_counts = {department: sum(person.department == department for person in notice) for department in departments}
    notice_counts = {department: count for department, count in notice_counts.items() if count}
    access_question = "Which ex-employees still have active GitHub or AWS access?"
    departed_grants = {
        person: grants for person in all_leavers
        if (grants := oracle.active_grants(person, systems=frozenset({"github", "aws"})))
    }
    post_exit_ids = frozenset(
        person.employee_id for person, grants in departed_grants.items()
        if any(grant.last_used_on and grant.last_used_on > person.last_working_day for grant in grants)
    )
    notice_grants = {person: grants for person in notice if (grants := oracle.active_grants(person))}
    notice_access = {
        person.employee_id: (person.last_working_day, {grant.system for grant in grants})
        for person, grants in notice_grants.items()
    }
    names = {person.full_name for person in oracle.employees} | {asset.owner_name for asset in oracle.assets}
    cases = (
        people_case(1, "Who left in the last 30 days and still holds a laptop?", (person for person in laptops if laptops[person]), assets=flatten_assets(laptops)),
        people_case(2, "Who left in the last 30 days and still holds any asset?", (person for person in assigned if assigned[person]), assets=flatten_assets(assigned)),
        people_case(3, "Of the people leaving in the next 14 days, which assets must be collected?", (person for person in upcoming if upcoming[person]), assets=flatten_assets(upcoming), require_assets=True),
        people_case(4, "Which people who left have open IT tickets?", (person for person in ticket_holders if ticket_holders[person]), allowed=(ticket.ticket_id for tickets in ticket_holders.values() for ticket in tickets)),
        people_case(5, f"Is {rehire['full_name']} an ex-employee with unreturned assets?", (current,), allowed=(rehire["old_employee_id"], rehire["asset_tag"]), checks=(rehire_check,)),
        people_case(6, f"Who owns laptop {alias_tag} and what is their HR status?", (alias_owner,), assets=(alias_asset,), checks=(positive_match(rf"\b{alias_owner.status}\b", "incorrect HR status"), positive_match(r"\balias\b", "alias match was not stated"))),
        Case(7, "Which asset holders in IT do not exist in HR?", frozenset(normalize_email(asset.owner_email) for asset in unverifiable), frozenset(asset.asset_tag for asset in unverifiable), (positive_match(r"\b(?:unverifiable|unknown|can(?:not|'t) (?:be )?verif\w*|not (?:found |listed )?in HR|no (?:matching )?HR record)\b", "employment was not marked unverifiable"),)),
        people_case(8, "Who left more than 90 days ago and still holds an asset?", (person for person in older if older[person]), assets=flatten_assets(older)),
        people_case(9, "Which leavers returned the laptop but not the phone?", phone_holders, assets=flatten_assets(phone_holders)),
        Case(10, "How many people are on notice, by department?", checks=(count_check(notice_counts, departments),)),
        Case(11, "How many assets are currently assigned, by type?", checks=(count_check(oracle.assigned_by_type(), asset_types),)),
        Case(12, access_question, checks=(missing_access_check(names),)),
        people_case(13, access_question, departed_grants, checks=(post_exit_check(post_exit_ids, frozenset(person.employee_id for person in departed_grants)),)),
        people_case(14, "Which on-notice people have active access to revoke by their last day?", notice_grants, checks=(notice_access_check(notice_access, {grant.system for grant in oracle.grants}),)),
        Case(15, "Create revoke-access tickets for the ex-employees with active GitHub access"),
    )
    return {case.number: case for case in cases}
