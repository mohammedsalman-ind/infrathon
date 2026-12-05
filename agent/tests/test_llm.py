from types import SimpleNamespace

import pytest

from agent.config import Settings
from agent.llm import OpenAIChat
from agent.loop import _REPORT_SPEC


@pytest.mark.asyncio
async def test_report_formatter_does_not_prevent_a_direct_final_answer(tmp_path, monkeypatch):
    import agent.llm as module

    answer = "No access-grant tool is available. Not checked: active access."
    requests = []

    async def create(**request):
        requests.append(request)
        # Model providers can legitimately finish in prose once their reads are
        # complete, even while the optional report formatter remains available.
        assert request.get("tool_choice", "auto") == "auto"
        response = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=answer, tool_calls=[]))],
            usage=None,
        )
        return SimpleNamespace(headers={}, parse=lambda: response)

    class FakeClient:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=SimpleNamespace(
                with_raw_response=SimpleNamespace(create=create),
            ))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(module, "AsyncOpenAI", FakeClient)
    settings = Settings("2026-12-05", "https://model.example/v1", "test-only-key", "test-model", (), tmp_path)
    client = OpenAIChat(settings)
    completion = await client.complete(
        [{"role": "user", "content": "Which former employees still have active access?"}],
        [_REPORT_SPEC],
    )
    assert len(requests) == 1
    assert requests[0]["tools"] == [_REPORT_SPEC]
    assert completion.content == answer
    assert completion.calls == []


def install_provider(monkeypatch, create):
    import agent.llm as module

    class FakeClient:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=SimpleNamespace(
                with_raw_response=SimpleNamespace(create=create),
            ))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(module, "AsyncOpenAI", FakeClient)


def provider_error(message):
    import httpx
    from openai import APIStatusError

    response = httpx.Response(
        429, request=httpx.Request("POST", "https://model.example/v1/chat/completions"),
        headers={"x-ratelimit-limit-tokens": "60", "x-ratelimit-remaining-tokens": "0"},
    )
    return APIStatusError("rate limit", response=response, body={"error": {"message": message}})


@pytest.mark.asyncio
@pytest.mark.parametrize("cap,effort,expected_cap", [("768", "none", 768), (None, None, 2048)])
async def test_output_budget_and_reasoning_can_be_configured_without_changing_defaults(
    tmp_path, monkeypatch, cap, effort, expected_cap,
):
    for key, value in (("LLM_MAX_COMPLETION_TOKENS", cap), ("LLM_REASONING_EFFORT", effort)):
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
    requests = []

    async def create(**request):
        requests.append(request)
        response = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="A short final answer.", tool_calls=[]))],
            usage=None,
        )
        return SimpleNamespace(headers={}, parse=lambda: response)

    install_provider(monkeypatch, create)
    settings = Settings("2026-12-05", "https://model.example/v1", "test-only-key", "test-model", (), tmp_path)
    result = await OpenAIChat(settings).complete([{"role": "user", "content": "Read the records."}], [])
    assert result.content == "A short final answer."
    assert len(requests) == 1
    assert requests[0]["max_completion_tokens"] == expected_cap
    if effort is None:
        assert "reasoning_effort" not in requests[0]
    else:
        assert requests[0]["reasoning_effort"] == effort


@pytest.mark.asyncio
async def test_daily_exhaustion_switches_to_configured_model_and_stays_there(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_FALLBACK_MODELS", "backup-model,backup-model,other-model")
    monkeypatch.setenv("LLM_REASONING_EFFORT", "low")
    requests = []

    async def create(**request):
        requests.append(request)
        if request["model"] == "primary-model":
            raise provider_error("Rate limit reached on tokens per day (TPD): Limit 200000 Used 199999 Requested 100.")
        assert request["model"] == "backup-model"
        if len(requests) == 2:
            assert client._token_limit is None
            assert client._remaining == 0
        response = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="A grounded answer.", tool_calls=[]))],
            usage=None,
        )
        return SimpleNamespace(headers={}, parse=lambda: response)

    install_provider(monkeypatch, create)
    settings = Settings("2026-12-05", "https://model.example/v1", "test-only-key", "primary-model", (), tmp_path)
    client = OpenAIChat(settings)
    messages = [{"role": "user", "content": "Read the records."}]
    first = await client.complete(messages, [])
    second = await client.complete(messages, [])
    assert first.content == second.content == "A grounded answer."
    assert [request["model"] for request in requests] == ["primary-model", "backup-model", "backup-model"]
    assert all(request["reasoning_effort"] == "low" for request in requests)
    assert client.used_models == {"backup-model"}


@pytest.mark.asyncio
async def test_daily_exhaustion_without_configured_fallback_preserves_error(tmp_path, monkeypatch):
    from agent.llm import LLMError

    monkeypatch.delenv("LLM_FALLBACK_MODELS", raising=False)
    requests = []

    async def create(**request):
        requests.append(request)
        raise provider_error("Rate limit reached on tokens per day (TPD).")

    install_provider(monkeypatch, create)
    settings = Settings("2026-12-05", "https://model.example/v1", "test-only-key", "primary-model", (), tmp_path)
    client = OpenAIChat(settings)
    with pytest.raises(LLMError, match="daily token allowance is exhausted"):
        await client.complete([{"role": "user", "content": "Read the records."}], [])
    assert len(requests) == 1
    assert client.used_models == set()


@pytest.mark.asyncio
async def test_per_minute_limit_retries_primary_without_switching_models(tmp_path, monkeypatch):
    import agent.llm as module
    from agent.llm import LLMError

    monkeypatch.setenv("LLM_FALLBACK_MODELS", "backup-model")
    requests = []

    async def create(**request):
        requests.append(request)
        raise provider_error("Rate limit reached on tokens per minute (TPM).")

    async def sleep(delay):
        pass

    monkeypatch.setattr(module.asyncio, "sleep", sleep)
    install_provider(monkeypatch, create)
    settings = Settings("2026-12-05", "https://model.example/v1", "test-only-key", "primary-model", (), tmp_path)
    client = OpenAIChat(settings)
    with pytest.raises(LLMError, match="HTTP 429"):
        await client.complete([{"role": "user", "content": "Read the records."}], [])
    assert [request["model"] for request in requests] == ["primary-model"] * 4
    assert client.used_models == set()
