"""Клиенты LLM: повторы, обработка ошибок API и переключение на резерв. Сеть подменена."""

import json
from types import SimpleNamespace

import httpx
import pytest
from google.genai import errors

from helpdesk.errors import (
    LLMAuthError,
    LLMRateLimitError,
    LLMResponseError,
    LLMUnavailableError,
)
from helpdesk.llm_client import FallbackClient, GeminiClient, GroqClient, to_strict_schema
from helpdesk.schemas import LLMAnalysis

MESSAGES = [{"role": "user", "text": "hi"}]


# ---------------------------------------------------------------- Gemini


def api_error(cls, code: int, message: str = "error"):
    return cls(code, {"error": {"code": code, "message": message, "status": "X"}})


class FakeModels:
    """Подмена client.models: по очереди бросает исключения или возвращает текст."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def generate_content(self, **kwargs):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(text=outcome)


def make_gemini(*outcomes, max_retries=2):
    sleeps: list[float] = []
    client = GeminiClient("test-key", "test-model", "low", 5, max_retries, sleep=sleeps.append)
    fake_models = FakeModels(*outcomes)
    client.client = SimpleNamespace(models=fake_models)
    return client, fake_models, sleeps


def gemini_generate(client):
    return client.generate("system", MESSAGES, LLMAnalysis)


def test_gemini_rate_limit_is_retried_then_succeeds():
    client, models, sleeps = make_gemini(api_error(errors.ClientError, 429), '{"ok": 1}')
    assert gemini_generate(client) == '{"ok": 1}'
    assert models.calls == 2
    assert sleeps == [2]


def test_gemini_server_error_becomes_unavailable():
    client, models, _ = make_gemini(*[api_error(errors.ServerError, 503)] * 3)
    with pytest.raises(LLMUnavailableError):
        gemini_generate(client)
    assert models.calls == 3


def test_gemini_timeout_becomes_unavailable():
    client, _, sleeps = make_gemini(*[httpx.ReadTimeout("timeout")] * 3)
    with pytest.raises(LLMUnavailableError):
        gemini_generate(client)
    assert sleeps == [2, 4]


def test_gemini_invalid_key_is_not_retried():
    client, models, _ = make_gemini(
        api_error(errors.ClientError, 400, "API key not valid. Please pass a valid API key.")
    )
    with pytest.raises(LLMAuthError):
        gemini_generate(client)
    assert models.calls == 1


def test_gemini_unavailable_model_is_not_retried():
    client, models, _ = make_gemini(api_error(errors.ClientError, 404, "model not found"))
    with pytest.raises(LLMAuthError, match="GEMINI_MODEL"):
        gemini_generate(client)
    assert models.calls == 1


def test_gemini_daily_quota_is_not_retried():
    error = api_error(
        errors.ClientError, 429,
        "Quota exceeded, quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier",
    )
    client, models, sleeps = make_gemini(error)
    with pytest.raises(LLMRateLimitError, match="дневной лимит"):
        gemini_generate(client)
    assert models.calls == 1
    assert sleeps == []


def test_gemini_empty_response_returns_empty_string():
    client, _, _ = make_gemini(None)
    assert gemini_generate(client) == ""


# ---------------------------------------------------------------- Groq


def make_groq(*responses, max_retries=2):
    """responses — httpx.Response или исключения, по одному на запрос."""
    queue = list(responses)
    requests: list[httpx.Request] = []

    def handler(request):
        requests.append(request)
        outcome = queue.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    sleeps: list[float] = []
    client = GroqClient("test-key", "openai/gpt-oss-120b", 5, max_retries, sleep=sleeps.append)
    client.http = httpx.Client(base_url=GroqClient.BASE_URL, transport=httpx.MockTransport(handler))
    return client, requests, sleeps


def ok(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def groq_generate(client):
    return client.generate("system", MESSAGES, LLMAnalysis)


def test_groq_success_sends_strict_schema_and_roles():
    client, requests, _ = make_groq(ok('{"ok": 1}'))
    assert groq_generate(client) == '{"ok": 1}'

    body = json.loads(requests[0].content)
    assert body["messages"][0] == {"role": "system", "content": "system"}
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["reasoning_effort"] == "low"


def test_groq_waits_retry_after_on_rate_limit():
    client, requests, sleeps = make_groq(
        httpx.Response(429, headers={"retry-after": "5"}, json={"error": {"message": "TPM"}}),
        ok('{"ok": 1}'),
    )
    assert groq_generate(client) == '{"ok": 1}'
    assert sleeps == [5.5]


def test_groq_long_retry_after_is_not_waited():
    client, requests, sleeps = make_groq(
        httpx.Response(429, headers={"retry-after": "3600"}, json={"error": {"message": "RPD"}}),
    )
    with pytest.raises(LLMRateLimitError):
        groq_generate(client)
    assert sleeps == []


def test_groq_schema_failure_returns_generation_for_agent_to_fix():
    error = {"error": {"code": "json_validate_failed", "failed_generation": '{"bad": 1}'}}
    client, _, _ = make_groq(httpx.Response(400, json=error))
    assert groq_generate(client) == '{"bad": 1}'


def test_groq_invalid_key_is_not_retried():
    client, requests, _ = make_groq(httpx.Response(401, json={"error": {"message": "bad key"}}))
    with pytest.raises(LLMAuthError):
        groq_generate(client)
    assert len(requests) == 1


def test_groq_unknown_model_points_to_groq_models_setting():
    client, requests, _ = make_groq(httpx.Response(404, json={"error": {"message": "not found"}}))
    with pytest.raises(LLMAuthError, match=r"GROQ_MODELS \(\.env\)"):
        groq_generate(client)
    assert len(requests) == 1


def test_groq_server_errors_and_timeouts_are_retried():
    client, requests, sleeps = make_groq(
        httpx.Response(503), httpx.ReadTimeout("timeout"), httpx.Response(503),
    )
    with pytest.raises(LLMUnavailableError):
        groq_generate(client)
    assert len(requests) == 3
    assert sleeps == [2, 4]


def test_groq_other_client_error_is_response_error():
    client, _, _ = make_groq(httpx.Response(413, json={"error": {"message": "too large"}}))
    with pytest.raises(LLMResponseError):
        groq_generate(client)


def test_strict_schema_closes_every_object():
    schema = to_strict_schema(LLMAnalysis.model_json_schema())
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"])


# ---------------------------------------------------------------- Переключение


class StubClient:
    def __init__(self, name, outcome):
        self.name = name
        self.model = f"{name}-model"
        self.outcome = outcome
        self.calls = 0

    def generate(self, *args):
        self.calls += 1
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def test_fallback_uses_primary_when_it_works():
    primary, backup = StubClient("groq", "{}"), StubClient("gemini", "{}")
    llm = FallbackClient([primary, backup])
    llm.generate("s", MESSAGES, LLMAnalysis)
    assert llm.last_model == "groq-model"
    assert backup.calls == 0


def test_fallback_switches_to_backup_on_error():
    primary = StubClient("groq", LLMRateLimitError("лимит"))
    backup = StubClient("gemini", '{"from": "backup"}')
    llm = FallbackClient([primary, backup])
    assert llm.generate("s", MESSAGES, LLMAnalysis) == '{"from": "backup"}'
    assert llm.last_model == "gemini-model"


def test_fallback_reports_every_provider_when_all_fail():
    llm = FallbackClient([
        StubClient("groq", LLMRateLimitError("лимит Groq")),
        StubClient("gemini", LLMUnavailableError("Gemini 503")),
    ])
    with pytest.raises(LLMUnavailableError) as exc_info:
        llm.generate("s", MESSAGES, LLMAnalysis)
    assert "лимит Groq" in str(exc_info.value)
    assert "Gemini 503" in str(exc_info.value)


def test_chain_order_groq_models_then_gemini(monkeypatch):
    from helpdesk.config import get_settings
    from helpdesk.llm_client import create_llm_client

    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("GEMINI_API_KEY", "m")
    monkeypatch.setenv("GROQ_MODELS", "model-a, model-b")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-x")

    llm = create_llm_client(get_settings())

    assert [c.model for c in llm.clients] == ["model-a", "model-b", "gemini-x"]
