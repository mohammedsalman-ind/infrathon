"""OpenAI-compatible chat completions with bounded transient-error retries."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import re
import logging
import json
import time
import os
from urllib.parse import urlsplit
from typing import Any

from openai import APIConnectionError, APIStatusError, AsyncOpenAI

from .config import Settings


_LOG = logging.getLogger(__name__)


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
        fallbacks = [model.strip() for model in os.getenv("LLM_FALLBACK_MODELS", "").split(",") if model.strip()]
        self._models = tuple(dict.fromkeys([settings.llm_model, *fallbacks]))
        self._model_index = 0
        self.used_models: set[str] = set()
        self._token_limit = None
        self._remaining = 0.0
        self._sampled_at = time.monotonic()
        self._tokens_per_character = 0.3
        self._response_tokens = 512
        self._budget_lock = asyncio.Lock()

    def _advance_model(self) -> bool:
        if self._model_index + 1 >= len(self._models):
            return False
        self._model_index += 1
        # Quota samples belong to the exhausted model, not its replacement.
        self._token_limit = None
        self._remaining = 0.0
        self._sampled_at = time.monotonic()
        self._tokens_per_character = 0.3
        self._response_tokens = 512
        return True

    async def _pace(self, params: dict) -> int:
        characters = len(json.dumps(params, ensure_ascii=False))
        if not self._token_limit:
            return characters
        async with self._budget_lock:
            rate = self._token_limit / 60
            available = min(self._token_limit, self._remaining + (time.monotonic() - self._sampled_at) * rate)
            required = min(self._token_limit, characters * self._tokens_per_character + self._response_tokens)
            delay = max(0, (required - available) / rate)
            if delay:
                await asyncio.sleep(delay + 0.25)
                available = min(self._token_limit, available + (delay + 0.25) * rate)
            self._remaining = available - required
            self._sampled_at = time.monotonic()
        return characters

    def _quota(self, headers) -> None:
        try:
            limit = float(headers["x-ratelimit-limit-tokens"])
            remaining = float(headers["x-ratelimit-remaining-tokens"])
        except (KeyError, TypeError, ValueError):
            return
        if limit > 0:
            self._token_limit = limit
            self._remaining = remaining
            self._sampled_at = time.monotonic()

    async def complete(self, messages: list[dict], tools: list[dict]) -> Completion:
        missing = self.settings.missing_llm_settings()
        if missing:
            raise LLMError("Set the following in .env before asking a question: " + ", ".join(missing))

        params: dict[str, Any] = {
            "model": self._models[self._model_index],
            "messages": messages,
            "temperature": 0,
            "max_completion_tokens": int(os.getenv("LLM_MAX_COMPLETION_TOKENS", "2048")),
        }
        effort = os.getenv("LLM_REASONING_EFFORT", "").strip()
        if effort:
            params["reasoning_effort"] = effort
        if tools:
            params["tools"] = tools
            if urlsplit(self.settings.llm_base_url).hostname == "api.groq.com" and os.getenv("LLM_GROQ_LOCAL_TOOL_VALIDATION", "").lower() == "true":
                params["extra_body"] = {"disable_tool_validation": True}

        async with AsyncOpenAI(
            base_url=self.settings.llm_base_url,
            api_key=self.settings.llm_api_key,
            max_retries=0,
            timeout=35,
        ) as client:
            attempt = 0
            while attempt < 4:
                characters = await self._pace(params)
                try:
                    raw = await client.chat.completions.with_raw_response.create(**params)
                    self._quota(raw.headers)
                    response = raw.parse()
                    if response.choices:
                        self.used_models.add(params["model"])
                    if response.choices and getattr(response.choices[0], "finish_reason", None) == "length":
                        _LOG.warning("Model reached completion limit: prompt_tokens=%s completion_tokens=%s",
                                     response.usage.prompt_tokens if response.usage else None,
                                     response.usage.completion_tokens if response.usage else None)
                    if response.usage:
                        self._tokens_per_character = max(self._tokens_per_character, response.usage.prompt_tokens / max(characters, 1) * 1.1)
                        self._response_tokens = max(self._response_tokens, response.usage.completion_tokens)
                    break
                except APIStatusError as exc:
                    self._quota(exc.response.headers)
                    body = exc.body if isinstance(exc.body, dict) else {}
                    detail = body.get("error", body)
                    code = detail.get("code") if isinstance(detail, dict) else None
                    if exc.status_code == 400:
                        message = str(detail.get("message", "")) if isinstance(detail, dict) else ""
                        _LOG.warning("Model HTTP 400: %s %s", code, message.replace(self.settings.llm_api_key, "[redacted]")[:500])
                    if exc.status_code == 429:
                        quota = re.search(r"(?:tokens|requests) per (?:minute|day)", str(detail), re.IGNORECASE)
                        counts = re.findall(r"(?:Limit|Used|Requested)\s+[\d.]+", str(detail))
                        _LOG.warning("Model HTTP 429: %s %s", quota[0] if quota else "rate limit", ", ".join(counts))
                        message = str(detail.get("message", "")) if isinstance(detail, dict) else ""
                        _LOG.warning("Provider quota detail (%s): %s", params["model"],
                                     message.replace(self.settings.llm_api_key, "[redacted]")[:700])
                    if exc.status_code == 400 and code == "tool_use_failed" and attempt < 3:
                        params["messages"] = [*messages, {"role": "system", "content": (
                            "The provider could not validate the previous tool invocation. "
                            "Choose one listed function and supply valid JSON matching its parameter "
                            "schema, including every required field and no additional fields. "
                            "Provider validation message: " + str(detail.get("message", ""))[:500].replace(self.settings.llm_api_key, "[redacted]")
                        )}]
                        attempt += 1
                        continue
                    if exc.status_code == 429 and "tokens per day" in str(exc.body).lower():
                        if self._advance_model():
                            params["model"] = self._models[self._model_index]
                            attempt = 0
                            continue
                        raise LLMError("The model's daily token allowance is exhausted. Configure another model or wait for quota refill.") from exc
                    if (exc.status_code != 429 and exc.status_code < 500) or attempt == 3:
                        raise LLMError(f"The model provider returned HTTP {exc.status_code}.") from exc
                    await asyncio.sleep(_retry_delay(exc, attempt))
                except APIConnectionError as exc:
                    if attempt == 3:
                        raise LLMError("Could not reach the configured model provider.") from exc
                    await asyncio.sleep(2**attempt)
                attempt += 1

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
