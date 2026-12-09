"""Настройки приложения из переменных окружения (.env).

Ключ проверяется при обращении к LLM, а не при импорте модуля:
так UI и тесты запускаются даже без ключа и показывают понятную ошибку.
"""

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


class ConfigError(Exception):
    """Ошибка конфигурации: например, не задан API-ключ."""


@dataclass(frozen=True)
class Settings:
    api_key: str
    model: str
    timeout_seconds: int
    max_retries: int
    max_ticket_length: int


def get_settings() -> Settings:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or api_key == "your-gemini-api-key-here":
        raise ConfigError(
            "Не задан GEMINI_API_KEY. Скопируйте .env.example в .env и укажите ключ."
        )
    return Settings(
        api_key=api_key,
        model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
        timeout_seconds=int(os.getenv("LLM_TIMEOUT_SECONDS", "30")),
        max_retries=int(os.getenv("LLM_MAX_RETRIES", "2")),
        max_ticket_length=get_max_ticket_length(),
    )


def get_max_ticket_length() -> int:
    """Отдельно от ключа: длину входа проверяем ещё до вызова LLM."""
    return int(os.getenv("MAX_TICKET_LENGTH", "4000"))
