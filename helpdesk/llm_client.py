"""Клиент Gemini: один метод generate(), таймаут и повторы при временных сбоях.

Агент работает с любым объектом, у которого есть метод generate() с той же
сигнатурой. Поэтому в тестах клиент подменяется фейковым без сети, а смена
провайдера (OpenAI, Groq, Ollama) — это новый класс с тем же методом.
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


class GeminiClient:
    def __init__(self, settings: Settings, sleep: Callable[[float], None] = time.sleep):
        self.model = settings.model
        self.thinking_level = settings.thinking_level
        self.max_retries = settings.max_retries
        self.sleep = sleep
        self.client = genai.Client(
            api_key=settings.api_key,
            http_options=types.HttpOptions(timeout=settings.timeout_seconds * 1000),
        )

    def check_model(self) -> None:
        """Лёгкая проверка доступности: запрос метаданных модели, без генерации.

        Бросает LLMError, если ключ не работает или модель недоступна.
        """
        try:
            self.client.models.get(model=self.model)
        except errors.APIError as exc:
            if exc.code == 429:
                raise LLMRateLimitError("Превышен лимит запросов к LLM.") from exc
            raise LLMUnavailableError(
                f"Модель {self.model} недоступна (HTTP {exc.code})."
            ) from exc
        except httpx.HTTPError as exc:
            raise LLMUnavailableError("Нет соединения с сервисом LLM.") from exc

    def generate(
        self,
        system_prompt: str,
        messages: list[dict],
        response_schema: type[BaseModel],
    ) -> str:
        """Отправляет диалог в Gemini и возвращает сырой текст ответа (JSON)."""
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
                        f"Исчерпан дневной лимит запросов к модели {self.model}. "
                        "Смените модель в GEMINI_MODEL (.env) или повторите завтра."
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
                        "API-ключ Gemini недействителен или нет доступа к модели. Проверьте .env."
                    ) from exc
                else:
                    raise LLMResponseError(
                        f"LLM отклонила запрос (HTTP {exc.code})."
                    ) from exc
            except errors.ServerError as exc:
                last_error = LLMUnavailableError(
                    f"Сервис LLM временно недоступен (HTTP {exc.code})."
                )
            except httpx.TimeoutException:
                last_error = LLMUnavailableError("LLM не ответила вовремя (таймаут).")
            except httpx.TransportError:
                last_error = LLMUnavailableError("Нет соединения с сервисом LLM.")

            if attempt < self.max_retries:
                delay = 2 ** (attempt + 1)  # экспоненциальная пауза: 2, 4, 8 с
                logger.warning("%s Повтор через %s с.", last_error, delay)
                self.sleep(delay)

        raise last_error
