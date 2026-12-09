"""HTTP-коды API для успешного ответа и разных ошибок."""

import pytest
from fastapi.testclient import TestClient

import api
from helpdesk.agent import build_card
from helpdesk.errors import (
    LLMRateLimitError,
    LLMUnavailableError,
    TicketInputError,
)
from helpdesk.schemas import LLMAnalysis
from tests.conftest import VALID_ANSWER

client = TestClient(api.app)


def test_health():
    assert client.get("/health").json() == {"status": "ok"}


def test_classify_returns_card(monkeypatch):
    card = build_card(LLMAnalysis(**VALID_ANSWER), [])
    monkeypatch.setattr(api, "classify_ticket", lambda text: card)

    response = client.post("/tickets/classify", json={"text": "Учётка заблокирована"})

    assert response.status_code == 200
    body = response.json()
    assert body["category"] == "Active Directory / учётные записи"
    assert body["status"] == "New"


@pytest.mark.parametrize(
    "error, status_code",
    [
        (TicketInputError("пусто"), 422),
        (LLMRateLimitError("лимит"), 429),
        (LLMUnavailableError("таймаут"), 503),
    ],
)
def test_errors_map_to_http_codes(monkeypatch, error, status_code):
    def fail(text):
        raise error

    monkeypatch.setattr(api, "classify_ticket", fail)
    response = client.post("/tickets/classify", json={"text": "что-то"})
    assert response.status_code == status_code
    assert response.json()["detail"] == str(error)
