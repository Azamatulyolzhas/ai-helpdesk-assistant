"""HTTP-слой: страница, health, коды ответов для успеха и ошибок."""

import pytest
from fastapi.testclient import TestClient

import api
from helpdesk.agent import build_card
from helpdesk.errors import (
    LLMRateLimitError,
    LLMResponseError,
    LLMUnavailableError,
    TicketInputError,
)
from helpdesk.schemas import LLMAnalysis
from tests.conftest import VALID_ANSWER

client = TestClient(api.app)


def test_index_page_is_served():
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]


def test_health_without_key_reports_unavailable(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    api._health_cache.update(checked_at=0.0, result=None)

    body = client.get("/api/health").json()

    assert body["llm"] == "unavailable"
    assert "GEMINI_API_KEY" in body["detail"]


def test_analyze_returns_card(monkeypatch):
    card = build_card(LLMAnalysis(**VALID_ANSWER), [])
    monkeypatch.setattr(api, "classify_ticket", lambda text: card)

    response = client.post("/api/analyze", json={"text": "Учётка заблокирована"})

    assert response.status_code == 200
    body = response.json()
    assert body["category"] == "Active Directory / учётные записи"
    assert body["status"] == "New"
    assert body["ticket_id"].startswith("HD-")


def test_missing_text_returns_string_detail():
    response = client.post("/api/analyze", json={})
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], str)


@pytest.mark.parametrize(
    "error, status_code",
    [
        (TicketInputError("пусто"), 422),
        (LLMRateLimitError("лимит"), 429),
        (LLMResponseError("кривой ответ"), 502),
        (LLMUnavailableError("таймаут"), 503),
    ],
)
def test_errors_map_to_http_codes(monkeypatch, error, status_code):
    def fail(text):
        raise error

    monkeypatch.setattr(api, "classify_ticket", fail)
    response = client.post("/api/analyze", json={"text": "что-то"})
    assert response.status_code == status_code
    assert response.json()["detail"] == str(error)
