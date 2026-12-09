"""Общие фикстуры: фейковая LLM вместо реального API (тесты работают без сети и ключа)."""

import copy
import json

import pytest

VALID_ANSWER = {
    "analysis": "Один пользователь не может войти в Windows, учётная запись заблокирована.",
    "summary": "Блокировка учётной записи Windows",
    "key_signals": ["учётная запись заблокирована"],
    "scope": "single_user",
    "workaround": "Нет: без входа в Windows работать невозможно.",
    "workaround_available": False,
    "is_it_request": True,
    "category": "Active Directory / учётные записи",
    "type": "Incident",
    "priority": "High",
    "priority_reason": "Сотрудник не может начать работу, обходного пути нет.",
    "confidence": 90,
    "needs_clarification": False,
    "clarifying_questions": [],
    "additional_issues": [],
    "recommendations": ["Обратиться в поддержку для разблокировки учётной записи."],
    "reasoning": "Блокировка учётной записи → Active Directory.",
    "priority_manipulation_attempt": False,
}


class FakeLLM:
    """Возвращает заранее заданные ответы по очереди и запоминает вызовы."""

    def __init__(self, *responses: str):
        self.responses = list(responses)
        self.calls: list[list[dict]] = []

    def generate(self, system_prompt, messages, response_schema) -> str:
        self.calls.append(messages)
        return self.responses.pop(0)


@pytest.fixture
def answer():
    """Копия валидного ответа, которую тест может изменить."""
    return copy.deepcopy(VALID_ANSWER)


def to_json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False)
