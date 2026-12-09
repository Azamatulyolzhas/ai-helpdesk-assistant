"""Настройки приложения из переменных окружения (.env).

Провайдеры LLM: основной — Groq (цепочка из нескольких моделей), резервный — Gemini.
Работают те, для которых задан ключ; нужен хотя бы один. Ключи проверяются при обращении к LLM,
а не при импорте модуля: так UI и тесты запускаются даже без ключей.
"""

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()

DEFAULT_GROQ_MODELS = "openai/gpt-oss-120b,qwen/qwen3.8-27b,openai/gpt-oss-20b"
PLACEHOLDER_KEYS = {"", "your-groq-api-key-here", "your-gemini-api-key-here"}


class ConfigError(Exception):
    """Ошибка конфигурации: например, не задан ни один API-ключ."""


@dataclass(frozen=True)
class Settings:
    groq_api_key: str | None
    groq_models: list[str]
    gemini_api_key: str | None
    gemini_model: str
    gemini_thinking_level: str
    timeout_seconds: int
    max_retries: int
    max_ticket_length: int


def _read_key(name: str) -> str | None:
    value = os.getenv(name, "").strip()
    return None if value in PLACEHOLDER_KEYS else value


def get_settings() -> Settings:
    settings = Settings(
        groq_api_key=_read_key("GROQ_API_KEY"),
        # Несколько моделей Groq по очереди: дневной лимит токенов у каждой свой.
        groq_models=[
            model.strip()
            for model in os.getenv("GROQ_MODELS", DEFAULT_GROQ_MODELS).split(",")
            if model.strip()
        ],
        gemini_api_key=_read_key("GEMINI_API_KEY"),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash"),
        # Скрытое «размышление» Gemini: low даёт ответ за ~3 с вместо ~30 с.
        # Явное рассуждение у нас и так есть — поле analysis в JSON.
        gemini_thinking_level=os.getenv("GEMINI_THINKING_LEVEL", "low"),
        timeout_seconds=int(os.getenv("LLM_TIMEOUT_SECONDS", "30")),
        max_retries=int(os.getenv("LLM_MAX_RETRIES", "2")),
        max_ticket_length=get_max_ticket_length(),
    )
    if not settings.groq_api_key and not settings.gemini_api_key:
        raise ConfigError(
            "Не задан ни GROQ_API_KEY, ни GEMINI_API_KEY. "
            "Скопируйте .env.example в .env и укажите хотя бы один ключ."
        )
    return settings


def get_max_ticket_length() -> int:
    """Отдельно от ключей: длину входа проверяем ещё до вызова LLM."""
    return int(os.getenv("MAX_TICKET_LENGTH", "4000"))
