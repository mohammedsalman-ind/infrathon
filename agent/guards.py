"""Deterministic grounding and request checks for proposed ticket writes."""

from dataclasses import dataclass, field
import json
import re
from typing import Any


_EMAIL = r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,}"
_IDENTIFIER = re.compile(rf"{_EMAIL}|\b(?:E|LT|PH|BD|MN|T)-\d+\b", re.IGNORECASE | re.ASCII)
_CATEGORIES = {"access", "hardware", "asset-return", "revoke-access", "other"}
_EMAIL_FIELDS = {"work_email", "owner_email", "requester_email", "email", "email_aliases"}
_WRITE_REQUEST = re.compile(
    r"(?:^|[.!?;]\s+|\band\s+(?:then\s+)?)"
    r"(?:\s*please\s+)?"
    r"(?:(?:can|could|would|will)\s+you\s+|i\s+(?:(?:need|want)\s+you\s+to|"
    r"would\s+like\s+you\s+to)\s+|i['’]d\s+like\s+you\s+to\s+)?"
    r"(?:please\s+)?(?:create|open|file|raise|submit|add)\b[^.!?;\n]*\btickets?\b",
    re.IGNORECASE,
)
_NEGATED_WRITE = re.compile(
    r"\b(?:do\s+not|don't|don’t|never|must\s+not|without)\s+"
    r"(?:actually\s+)?(?:create|open|file|raise|submit|add)\b",
    re.IGNORECASE,
)


def normalized_email(value: str) -> str:
    return value.strip().lower()


def _literals(text: str) -> dict[str, str]:
    text = re.sub(r"(\*\*|\*|__|`)(.+?)\1", r"\2", text)
    return {match.group().lower(): match.group() for match in _IDENTIFIER.finditer(text)}


def _record_emails(value: Any):
    if isinstance(value, list):
        for child in value:
            yield from _record_emails(child)
    elif isinstance(value, dict):
        for key, child in value.items():
            if key in _EMAIL_FIELDS:
                values = child if isinstance(child, list) else [child]
                for email in values:
                    if isinstance(email, str):
                        normalized = normalized_email(email)
                        if re.fullmatch(_EMAIL, normalized, re.ASCII):
                            yield normalized
            else:
                yield from _record_emails(child)


def _record_identities(value: Any):
    if isinstance(value, list):
        for child in value:
            yield from _record_identities(child)
    elif isinstance(value, dict):
        primary = value.get("work_email")
        aliases = value.get("email_aliases", [])
        if isinstance(primary, str) and isinstance(aliases, list):
            yield {normalized_email(email) for email in [primary, *aliases]
                   if isinstance(email, str) and re.fullmatch(_EMAIL, normalized_email(email), re.ASCII)}
        for child in value.values():
            yield from _record_identities(child)


@dataclass
class Grounding:
    identifiers: set[str] = field(default_factory=set)
    emails: set[str] = field(default_factory=set)
    identity_emails: dict[str, set[str]] = field(default_factory=dict)

    def observe(self, payload: Any) -> None:
        self.identifiers.update(_literals(json.dumps(payload, ensure_ascii=False)))
        self.emails.update(_record_emails(payload))
        for group in _record_identities(payload):
            for email in list(group):
                group.update(self.identity_emails.get(email, ()))
            for email in group:
                self.identity_emails[email] = group.copy()

    def report(self, answer: str) -> dict:
        found = _literals(answer)
        ungrounded = [spelling for normalized, spelling in found.items() if normalized not in self.identifiers]
        return {"checked": list(found.values()), "ungrounded": ungrounded, "all_grounded": not ungrounded}


def requested_write(question: str) -> bool:
    text = re.sub(r"```.*?```|`[^`]*`|[\"“][^\"”]*[\"”]", "", question, flags=re.DOTALL)
    return bool(_WRITE_REQUEST.search(text) and not _NEGATED_WRITE.search(text))


def ticket_fields(arguments: dict) -> dict:
    if "requester_email" in arguments:
        return arguments
    if len(arguments) == 1:
        item = next(iter(arguments.values()))
        if isinstance(item, dict):
            return item
    return {}


def validate_ticket(arguments: dict, evidence: Grounding) -> str | None:
    item = ticket_fields(arguments)
    category = item.get("category")
    if not isinstance(category, str) or category not in _CATEGORIES:
        return "Ticket category is missing or unsupported."
    email = item.get("requester_email")
    if not isinstance(email, str) or normalized_email(email) not in evidence.emails:
        return "Requester email was absent from this question's tool results."
    subject = item.get("subject")
    if not isinstance(subject, str) or not subject.strip():
        return "Ticket subject is missing."
    return None


def ticket_description(arguments: dict) -> str:
    item = ticket_fields(arguments)
    category = item.get("category", "?")
    requester = item.get("requester_email", "?")
    subject = " ".join(str(item.get("subject", "")).split())[:200]
    return f"Create ticket [{category}] for {requester}: {subject}"
