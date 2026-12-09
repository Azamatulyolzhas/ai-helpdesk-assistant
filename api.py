"""REST API поверх того же ядра classify_ticket().

Запуск: uvicorn api:app --reload
Документация (Swagger): http://127.0.0.1:8000/docs
"""

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from helpdesk.agent import classify_ticket
from helpdesk.config import ConfigError
from helpdesk.errors import (
    LLMAuthError,
    LLMRateLimitError,
    LLMResponseError,
    LLMUnavailableError,
    TicketInputError,
)
from helpdesk.schemas import TicketCard

app = FastAPI(
    title="AI HelpDesk Assistant API",
    description="Классификация обращений в IT-поддержку с помощью LLM.",
    version="1.0.0",
)


class TicketRequest(BaseModel):
    text: str = Field(
        max_length=20_000,
        examples=["Не могу войти в Windows: система сообщает, что учётная запись заблокирована."],
    )


# Каждой ошибке приложения соответствует HTTP-код.
ERROR_STATUS_CODES = {
    TicketInputError: 422,
    LLMRateLimitError: 429,
    ConfigError: 500,
    LLMAuthError: 500,
    LLMResponseError: 502,
    LLMUnavailableError: 503,
}


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/tickets/classify", response_model=TicketCard)
def classify(request: TicketRequest) -> TicketCard:
    try:
        return classify_ticket(request.text)
    except tuple(ERROR_STATUS_CODES) as exc:
        raise HTTPException(status_code=ERROR_STATUS_CODES[type(exc)], detail=str(exc))
