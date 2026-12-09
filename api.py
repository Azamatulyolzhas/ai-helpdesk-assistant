"""Веб-приложение: страница интерфейса + REST API поверх ядра classify_ticket().

Запуск: uvicorn api:app --reload
Интерфейс: http://127.0.0.1:8000
Документация (Swagger): http://127.0.0.1:8000/docs
"""

import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from helpdesk.agent import classify_ticket
from helpdesk.config import ConfigError, get_settings
from helpdesk.llm_client import create_llm_client
from helpdesk.errors import (
    HelpDeskError,
    LLMAuthError,
    LLMRateLimitError,
    LLMResponseError,
    LLMUnavailableError,
    TicketInputError,
)
from helpdesk.schemas import TicketCard

STATIC_DIR = Path(__file__).parent / "static"
HEALTH_CACHE_SECONDS = 60

app = FastAPI(
    title="AI HelpDesk Assistant API",
    description="Классификация обращений в IT-поддержку с помощью LLM.",
    version="1.0.0",
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class AnalyzeRequest(BaseModel):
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


@app.exception_handler(RequestValidationError)
def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """FastAPI по умолчанию отдаёт detail списком; фронту нужен единый формат — строка."""
    return JSONResponse(
        status_code=422,
        content={"detail": "Некорректный запрос: нужно поле text — строка до 20 000 символов."},
    )


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


# Кеш проверки LLM, чтобы не обращаться к провайдеру при каждом открытии страницы.
_health_cache: dict = {"checked_at": 0.0, "result": None}


@app.get("/api/health")
def health() -> dict:
    now = time.monotonic()
    if _health_cache["result"] and now - _health_cache["checked_at"] < HEALTH_CACHE_SECONDS:
        return _health_cache["result"]

    try:
        llm = create_llm_client(get_settings())
    except ConfigError as exc:
        result = {"status": "ok", "llm": "unavailable", "model": None, "detail": str(exc)}
    else:
        providers = []
        for client in llm.clients:
            try:
                client.check()
                providers.append({"name": client.name, "model": client.model, "available": True})
            except HelpDeskError as exc:
                providers.append({"name": client.name, "model": client.model,
                                  "available": False, "detail": str(exc)})
        working = [p for p in providers if p["available"]]
        result = {
            "status": "ok",
            "llm": "available" if working else "unavailable",
            # model — кто ответит первым; fallback — резервные провайдеры
            "model": working[0]["model"] if working else None,
            "fallback": [p["model"] for p in working[1:]],
            "providers": providers,
        }
        if not working:
            result["detail"] = " ".join(p["detail"] for p in providers)

    _health_cache.update(checked_at=now, result=result)
    return result


@app.post("/api/analyze", response_model=TicketCard)
def analyze(request: AnalyzeRequest) -> TicketCard:
    try:
        return classify_ticket(request.text)
    except (ConfigError, LLMAuthError) as exc:
        # Проверка по метаданным не ловит, например, модель, закрытую для генерации.
        # Если генерация сказала «нет доступа» — сразу показываем это в шапке.
        _health_cache.update(
            checked_at=time.monotonic(),
            result={"status": "ok", "llm": "unavailable", "model": None, "detail": str(exc)},
        )
        raise HTTPException(status_code=500, detail=str(exc))
    except tuple(ERROR_STATUS_CODES) as exc:
        raise HTTPException(status_code=ERROR_STATUS_CODES[type(exc)], detail=str(exc))
