"""Агент: текст обращения → карточка заявки.

Поток данных:
  1. sanitizer: проверка ввода, обрезка, маскирование ПДн;
  2. LLM: системный промпт + few-shot + JSON-схема;
  3. Pydantic-валидация; при ошибке повтор с текстом ошибки;
  4. сборка карточки: группа по справочнику, статус, флаги.
"""

import logging
import uuid
from datetime import datetime

from pydantic import ValidationError

from helpdesk.config import get_max_ticket_length, get_settings
from helpdesk.errors import LLMResponseError
from helpdesk.prompts import SYSTEM_PROMPT, build_fix_message, build_messages
from helpdesk.sanitizer import prepare_ticket
from helpdesk.schemas import (
    ASSIGNMENT_GROUPS,
    LLMAnalysis,
    Priority,
    Scope,
    Status,
    TicketCard,
)

logger = logging.getLogger(__name__)

MAX_FIX_ATTEMPTS = 2  # сколько раз просим LLM исправить невалидный ответ
LOW_CONFIDENCE_THRESHOLD = 60  # ниже этого считаем уверенность модели низкой

# Тексты предупреждений для интерфейса по машинным кодам флагов.
WARNING_MESSAGES = {
    "sensitive_data_masked": "В тексте были пароль или персональные данные: "
    "они скрыты до отправки в LLM.",
    "password_masked": "В обращении был указан пароль. Он скрыт, но считается "
    "скомпрометированным: попросите пользователя сменить пароль.",
    "text_truncated": "Текст обращения слишком длинный и был обрезан.",
    "priority_manipulation_attempt": "Обнаружена попытка задать приоритет или изменить "
    "инструкции ассистента: она проигнорирована, приоритет определён по влиянию.",
    "low_confidence": "Низкая уверенность модели: проверьте классификацию вручную.",
    "not_it_request": "Обращение не относится к IT: перенаправьте его в профильную службу.",
    "priority_review": "Модель указала обходной путь для одного пользователя, но поставила "
    "высокий приоритет: проверьте приоритет вручную.",
}


def classify_ticket(text: str, llm=None) -> TicketCard:
    """Главная функция: анализирует обращение и возвращает карточку заявки.

    llm: объект с методом generate(); по умолчанию цепочка Groq → Gemini.
    Тесты передают сюда фейковый клиент.
    """
    prepared = prepare_ticket(text, max_length=get_max_ticket_length())

    if llm is None:
        from helpdesk.llm_client import create_llm_client

        llm = create_llm_client(get_settings())

    analysis = _ask_llm(llm, prepared.text)
    card = build_card(analysis, prepared.flags)
    card.llm_model = getattr(llm, "last_model", None)  # какая модель ответила
    return card


def _ask_llm(llm, ticket_text: str) -> LLMAnalysis:
    messages = build_messages(ticket_text)

    for attempt in range(MAX_FIX_ATTEMPTS + 1):
        raw = llm.generate(SYSTEM_PROMPT, messages, LLMAnalysis)
        try:
            return LLMAnalysis.model_validate_json(raw)
        except ValidationError as exc:
            error_text = _short_errors(exc)
            logger.warning("Невалидный ответ LLM (попытка %s): %s", attempt + 1, error_text)
            # Показываем модели её ответ и ошибку, просим исправить.
            messages = messages + [
                {"role": "model", "text": raw or "(пустой ответ)"},
                {"role": "user", "text": build_fix_message(error_text)},
            ]

    raise LLMResponseError(
        "LLM вернула некорректный ответ несколько раз подряд. Попробуйте ещё раз."
    )


def _short_errors(exc: ValidationError) -> str:
    """Короткое описание ошибок валидации для повторного запроса."""
    lines = []
    for err in exc.errors()[:5]:
        location = ".".join(str(part) for part in err["loc"]) or "ответ"
        lines.append(f"- {location}: {err['msg']}")
    return "\n".join(lines)


def build_card(analysis: LLMAnalysis, input_flags: list[str]) -> TicketCard:
    """Собирает итоговую карточку из ответа LLM и правил маршрутизации."""
    # Сначала уточнение: из непонятного текста нельзя заключить, что это не IT.
    if analysis.needs_clarification:
        status = Status.PENDING_INFO
    elif not analysis.is_it_request:
        status = Status.REDIRECTED
    else:
        status = Status.NEW

    flags = list(input_flags)
    if analysis.priority_manipulation_attempt:
        flags.append("priority_manipulation_attempt")
    if analysis.confidence < LOW_CONFIDENCE_THRESHOLD:
        flags.append("low_confidence")
    if not analysis.is_it_request:
        flags.append("not_it_request")
    # Контроль согласованности ответа LLM: решение модели не меняем,
    # а подсвечиваем противоречие оператору.
    if (
        analysis.workaround_available
        and analysis.scope == Scope.SINGLE_USER
        and analysis.priority in (Priority.HIGH, Priority.CRITICAL)
    ):
        flags.append("priority_review")

    now = datetime.now().astimezone()
    return TicketCard(
        ticket_id=f"HD-{now:%Y%m%d}-{uuid.uuid4().hex[:6].upper()}",
        created_at=now.isoformat(timespec="seconds"),
        summary=analysis.summary,
        category=analysis.category,
        type=analysis.type,
        priority=analysis.priority,
        priority_reason=analysis.priority_reason,
        assignment_group=ASSIGNMENT_GROUPS[analysis.category],
        status=status,
        recommendations=analysis.recommendations,
        reasoning=analysis.reasoning,
        scope=analysis.scope,
        workaround=analysis.workaround,
        workaround_available=analysis.workaround_available,
        key_signals=analysis.key_signals,
        confidence=analysis.confidence,
        needs_clarification=analysis.needs_clarification,
        clarifying_questions=analysis.clarifying_questions,
        additional_issues=analysis.additional_issues,
        flags=flags,
        warnings=[WARNING_MESSAGES[flag] for flag in flags],
    )
