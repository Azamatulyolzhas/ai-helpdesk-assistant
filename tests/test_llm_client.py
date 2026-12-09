"""Повторы и обработка ошибок клиента Gemini. Сетевые вызовы подменены."""

from types import SimpleNamespace

import httpx
import pytest
from google.genai import errors

from helpdesk.config import Settings
from helpdesk.errors import LLMAuthError, LLMRateLimitError, LLMUnavailableError
from helpdesk.llm_client import GeminiClient
from helpdesk.schemas import LLMAnalysis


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


def make_client(*outcomes, max_retries=2):
    settings = Settings(
        api_key="test-key", model="test-model", thinking_level="low", timeout_seconds=5,
        max_retries=max_retries, max_ticket_length=1000,
    )
    sleeps: list[float] = []
    client = GeminiClient(settings, sleep=sleeps.append)
    fake_models = FakeModels(*outcomes)
    client.client = SimpleNamespace(models=fake_models)
    return client, fake_models, sleeps


def generate(client):
    return client.generate("system", [{"role": "user", "text": "hi"}], LLMAnalysis)


def test_rate_limit_is_retried_then_succeeds():
    client, models, sleeps = make_client(api_error(errors.ClientError, 429), '{"ok": 1}')
    assert generate(client) == '{"ok": 1}'
    assert models.calls == 2
    assert sleeps == [2]


def test_rate_limit_gives_up_after_retries():
    client, models, _ = make_client(*[api_error(errors.ClientError, 429)] * 3)
    with pytest.raises(LLMRateLimitError):
        generate(client)
    assert models.calls == 3


def test_server_error_becomes_unavailable():
    client, _, _ = make_client(*[api_error(errors.ServerError, 503)] * 3)
    with pytest.raises(LLMUnavailableError):
        generate(client)


def test_timeout_becomes_unavailable():
    client, _, sleeps = make_client(*[httpx.ReadTimeout("timeout")] * 3)
    with pytest.raises(LLMUnavailableError):
        generate(client)
    assert sleeps == [2, 4]


def test_invalid_key_is_not_retried():
    client, models, _ = make_client(
        api_error(errors.ClientError, 400, "API key not valid. Please pass a valid API key.")
    )
    with pytest.raises(LLMAuthError):
        generate(client)
    assert models.calls == 1


def test_empty_response_returns_empty_string():
    client, _, _ = make_client(None)
    assert generate(client) == ""


def test_unavailable_model_is_not_retried():
    client, models, _ = make_client(api_error(errors.ClientError, 404, "model not found"))
    with pytest.raises(LLMAuthError, match="GEMINI_MODEL"):
        generate(client)
    assert models.calls == 1


def test_daily_quota_is_not_retried():
    error = api_error(
        errors.ClientError, 429,
        "Quota exceeded, quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier",
    )
    client, models, sleeps = make_client(error)
    with pytest.raises(LLMRateLimitError, match="дневной лимит"):
        generate(client)
    assert models.calls == 1
    assert sleeps == []
