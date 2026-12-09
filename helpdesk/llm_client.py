"""Клиенты LLM: Groq (основной), Gemini (резервный) и переключение между ними.

У каждого клиента один и тот же интерфейс:
  - generate(system_prompt, messages, response_schema) -> str (сырой JSON);
  - check() — лёгкая проверка доступности для /api/health;
  - атрибуты name и model.
Поэтому агенту всё равно, какой провайдер ответил, а в тестах клиент
подменяется фейковым без сети.
"""

import logging
import time
from typing import Callable

import httpx
from google import genai
from google.genai import errors, types
from pydantic import BaseModel

from helpdesk.config import Settings
from helpdesk.errors import (
    LLMAuthError,
    LLMError,
    LLMRateLimitError,
    LLMResponseError,
    LLMUnavailableError,
)

logger = logging.getLogger(__name__)

TEMPERATURE = 0.1  # низкая температура: классификация должна быть воспроизводимой
MAX_RETRY_AFTER_SECONDS = 60  # дольше ждать лимит не будем — переключимся на резерв


def backoff_delay(attempt: int) -> int:
    """Экспоненциальная пауза между повторами: 2, 4, 8 с."""
    return 2 ** (attempt + 1)


# ---------------------------------------------------------------- Groq


def to_strict_schema(node):
    """Готовит JSON-схему Pydantic для строгого режима (strict) OpenAI-совместимых API:
    у каждого объекта все поля обязательны и запрещены лишние поля."""
    if isinstance(node, dict):
        if node.get("type") == "object":
            node["additionalProperties"] = False
            node["required"] = list(node.get("properties", {}))
        for value in node.values():
            to_strict_schema(value)
    elif isinstance(node, list):
        for value in node:
            to_strict_schema(value)
    return node


class GroqClient:
    """Groq через OpenAI-совместимый REST API (обычный httpx, без отдельного SDK)."""

    name = "groq"
    BASE_URL = "https://api.groq.com/openai/v1"

    def __init__(
        self,
        api_key: str,
        model: str,
        timeout_seconds: int,
        max_retries: int,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.model = model
        self.max_retries = max_retries
        self.sleep = sleep
        self.http = httpx.Client(
            base_url=self.BASE_URL,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout_seconds,
        )

    def check(self) -> None:
        try:
            response = self.http.get(f"/models/{self.model}")
        except httpx.HTTPError as exc:
            raise LLMUnavailableError("Нет соединения с Groq.") from exc
        if response.status_code in (401, 403):
            raise LLMAuthError("API-ключ Groq недействителен. Проверьте .env.")
        if response.status_code != 200:
            raise LLMUnavailableError(
                f"Модель {self.model} недоступна в Groq (HTTP {response.status_code})."
            )

    def generate(
        self,
        system_prompt: str,
        messages: list[dict],
        response_schema: type[BaseModel],
    ) -> str:
        chat = [{"role": "system", "content": system_prompt}] + [
            {"role": "assistant" if m["role"] == "model" else "user", "content": m["text"]}
            for m in messages
        ]
        body = {
            "model": self.model,
            "messages": chat,
            "temperature": TEMPERATURE,
            # strict: модель физически не может выдать JSON вне схемы
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "ticket_analysis",
                    "schema": to_strict_schema(response_schema.model_json_schema()),
                    "strict": True,
                },
            },
        }
        if self.model.startswith("openai/gpt-oss"):
            body["reasoning_effort"] = "low"  # явное рассуждение у нас в поле analysis

        last_error: LLMError | None = None
        for attempt in range(self.max_retries + 1):
            delay = backoff_delay(attempt)
            try:
                response = self.http.post("/chat/completions", json=body)
            except httpx.TimeoutException:
                last_error = LLMUnavailableError("Groq не ответил вовремя (таймаут).")
            except httpx.TransportError:
                last_error = LLMUnavailableError("Нет соединения с Groq.")
            else:
                status = response.status_code
                if status == 200:
                    return response.json()["choices"][0]["message"]["content"] or ""

                error = _groq_error(response)
                if status == 400 and error.get("code") == "json_validate_failed":
                    # Модель выдала ответ не по схеме: отдаём его агенту,
                    # он покажет ошибку валидации модели и попросит исправить.
                    return error.get("failed_generation", "")
                if status in (401, 403):
                    raise LLMAuthError("API-ключ Groq недействителен. Проверьте .env.")
                if status == 404:
                    raise LLMAuthError(
                        f"Модель {self.model} недоступна в Groq. Укажите другую в GROQ_MODELS (.env)."
                    )
                if status == 429:
                    retry_after = float(response.headers.get("retry-after", delay))
                    if retry_after > MAX_RETRY_AFTER_SECONDS:
                        # Например, исчерпан дневной лимит — ждать бессмысленно.
                        raise LLMRateLimitError(
                            f"Исчерпан лимит запросов к Groq (повтор через {retry_after:.0f} с)."
                        )
                    last_error = LLMRateLimitError(
                        "Превышен лимит запросов к LLM. Подождите минуту и повторите."
                    )
                    delay = retry_after + 0.5
                elif status >= 500:
                    last_error = LLMUnavailableError(
                        f"Сервис Groq временно недоступен (HTTP {status})."
                    )
                else:
                    raise LLMResponseError(f"Groq отклонил запрос (HTTP {status}).")

            if attempt < self.max_retries:
                logger.warning("%s Повтор через %.1f с.", last_error, delay)
                self.sleep(delay)

        raise last_error


def _groq_error(response: httpx.Response) -> dict:
    try:
        return response.json().get("error", {}) or {}
    except ValueError:
        return {}


# ---------------------------------------------------------------- Gemini


class GeminiClient:
    name = "gemini"

    def __init__(
        self,
        api_key: str,
        model: str,
        thinking_level: str,
        timeout_seconds: int,
        max_retries: int,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.model = model
        self.thinking_level = thinking_level
        self.max_retries = max_retries
        self.sleep = sleep
        self.client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=timeout_seconds * 1000),
        )

    def check(self) -> None:
        """Запрос метаданных модели, без генерации (квоту не тратит)."""
        try:
            self.client.models.get(model=self.model)
        except errors.APIError as exc:
            raise LLMUnavailableError(
                f"Модель {self.model} недоступна (HTTP {exc.code})."
            ) from exc
        except httpx.HTTPError as exc:
            raise LLMUnavailableError("Нет соединения с Gemini.") from exc

    def generate(
        self,
        system_prompt: str,
        messages: list[dict],
        response_schema: type[BaseModel],
    ) -> str:
        contents = [
            types.Content(role=m["role"], parts=[types.Part(text=m["text"])])
            for m in messages
        ]
        config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=TEMPERATURE,
            response_mime_type="application/json",
            response_schema=response_schema,  # Gemini ограничивает ответ этой схемой
            thinking_config=types.ThinkingConfig(thinking_level=self.thinking_level.upper()),
        )

        last_error: LLMError | None = None
        for attempt in range(self.max_retries + 1):
            try:
                response = self.client.models.generate_content(
                    model=self.model, contents=contents, config=config
                )
                return response.text or ""
            except errors.ClientError as exc:
                if exc.code == 429 and "PerDay" in str(exc):
                    # Дневная квота: повтор через пару секунд не поможет.
                    raise LLMRateLimitError(
                        f"Исчерпан дневной лимит запросов к модели {self.model}."
                    ) from exc
                if exc.code == 429:
                    last_error = LLMRateLimitError(
                        "Превышен лимит запросов к LLM. Подождите минуту и повторите."
                    )
                elif exc.code == 404:
                    raise LLMAuthError(
                        f"Модель {self.model} недоступна для этого API-ключа. "
                        "Укажите другую модель в GEMINI_MODEL (.env)."
                    ) from exc
                elif exc.code in (401, 403) or "API key not valid" in str(exc):
                    raise LLMAuthError(
                        "API-ключ Gemini недействителен. Проверьте .env."
                    ) from exc
                else:
                    raise LLMResponseError(
                        f"Gemini отклонила запрос (HTTP {exc.code})."
                    ) from exc
            except errors.ServerError as exc:
                last_error = LLMUnavailableError(
                    f"Сервис Gemini временно недоступен (HTTP {exc.code})."
                )
            except httpx.TimeoutException:
                last_error = LLMUnavailableError("Gemini не ответила вовремя (таймаут).")
            except httpx.TransportError:
                last_error = LLMUnavailableError("Нет соединения с Gemini.")

            if attempt < self.max_retries:
                delay = backoff_delay(attempt)
                logger.warning("%s Повтор через %s с.", last_error, delay)
                self.sleep(delay)

        raise last_error


# ---------------------------------------------------------------- Переключение


class FallbackClient:
    """Пробует провайдеров по очереди: если основной не ответил, берём резервный.

    last_model — какая модель дала последний ответ (показывается в карточке).
    """

    def __init__(self, clients: list):
        self.clients = clients
        self.last_model: str | None = None

    def generate(self, system_prompt, messages, response_schema) -> str:
        failures: list[tuple[str, LLMError]] = []
        for client in self.clients:
            try:
                text = client.generate(system_prompt, messages, response_schema)
                self.last_model = client.model
                return text
            except LLMError as exc:
                logger.warning("Модель %s не ответила: %s", client.model, exc)
                failures.append((client.model, exc))

        if len(failures) == 1:
            raise failures[0][1]
        # Все провайдеры отказали: тип ошибки — от последнего, текст — по каждому.
        details = " ".join(f"{name}: {exc}" for name, exc in failures)
        raise type(failures[-1][1])(f"Все провайдеры LLM недоступны. {details}")


def create_llm_client(settings: Settings) -> FallbackClient:
    """Собирает цепочку: модели Groq по очереди → Gemini (только провайдеры с ключом)."""
    clients = []
    if settings.groq_api_key:
        for model in settings.groq_models:
            clients.append(GroqClient(
                settings.groq_api_key, model,
                settings.timeout_seconds, settings.max_retries,
            ))
    if settings.gemini_api_key:
        clients.append(GeminiClient(
            settings.gemini_api_key, settings.gemini_model, settings.gemini_thinking_level,
            settings.timeout_seconds, settings.max_retries,
        ))
    return FallbackClient(clients)
