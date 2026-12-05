"""OpenAI-compatible chat completions with bounded transient-error retries."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import re
from typing import Any

from openai import APIConnectionError, APIStatusError, AsyncOpenAI

from .config import Settings


class LLMError(RuntimeError):
    """A safe, user-facing chat completion failure."""


@dataclass(frozen=True)
class Completion:
    content: str | None
    calls: list[dict[str, Any]]


def _retry_delay(exc: APIStatusError, attempt: int) -> float:
    headers = exc.response.headers
    delay = float(2**attempt)
    retry_after = headers.get("Retry-After", "")
    try:
        delay = max(delay, float(retry_after))
    except ValueError:
        if retry_after:
            try:
                retry_at = parsedate_to_datetime(retry_after)
                if retry_at.tzinfo is not None:
                    delay = max(delay, (retry_at - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                pass
    try:
        delay = max(delay, float(headers.get("retry-after-ms", "")) / 1000)
    except ValueError:
        pass
    hint = re.search(r"try again in\s+(?:(\d+)m)?([\d.]+)s", str(exc.body), re.IGNORECASE)
    if hint:
        delay = max(delay, int(hint[1] or 0) * 60 + float(hint[2]))
    return min(delay, 54)


class OpenAIChat:
    def __init__(self, settings: Settings):
        self.settings = settings

    async def complete(self, messages: list[dict], tools: list[dict]) -> Completion:
        missing = self.settings.missing_llm_settings()
        if missing:
            raise LLMError("Set the following in .env before asking a question: " + ", ".join(missing))

        params: dict[str, Any] = {
            "model": self.settings.llm_model,
            "messages": messages,
            "temperature": 0,
            "max_completion_tokens": 2048,
        }
        if tools:
            params["tools"] = tools
            if any(tool["function"]["name"] == "get_audit_report" for tool in tools):
                params["tool_choice"] = "required"

        async with AsyncOpenAI(
            base_url=self.settings.llm_base_url,
            api_key=self.settings.llm_api_key,
            max_retries=0,
            timeout=35,
        ) as client:
            for attempt in range(4):
                try:
                    response = await client.chat.completions.create(**params)
                    break
                except APIStatusError as exc:
                    body = exc.body if isinstance(exc.body, dict) else {}
                    detail = body.get("error", body)
                    code = detail.get("code") if isinstance(detail, dict) else None
                    if exc.status_code == 400 and code == "tool_use_failed" and attempt < 3:
                        params["messages"] = [*messages, {"role": "system", "content": (
                            "The provider could not validate the previous tool invocation. "
                            "Choose one listed function and supply valid JSON matching its parameter "
                            "schema, including every required field and no additional fields."
                        )}]
                        continue
                    if exc.status_code == 429 and "tokens per day" in str(exc.body).lower():
                        raise LLMError("The model's daily token allowance is exhausted. Configure another model or wait for quota refill.") from exc
                    if (exc.status_code != 429 and exc.status_code < 500) or attempt == 3:
                        raise LLMError(f"The model provider returned HTTP {exc.status_code}.") from exc
                    await asyncio.sleep(_retry_delay(exc, attempt))
                except APIConnectionError as exc:
                    if attempt == 3:
                        raise LLMError("Could not reach the configured model provider.") from exc
                    await asyncio.sleep(2**attempt)

        if not response.choices:
            raise LLMError("The model provider returned no choices.")
        message = response.choices[0].message
        calls = []
        for call in message.tool_calls or []:
            if call.type != "function":
                raise LLMError("The model returned an unsupported tool call type.")
            calls.append({
                "id": call.id,
                "type": "function",
                "function": {"name": call.function.name, "arguments": call.function.arguments},
            })
        return Completion(message.content, calls)
