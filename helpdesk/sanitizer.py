"""Подготовка текста обращения перед отправкой в LLM.

Здесь НЕТ классификации: регулярные выражения только проверяют ввод и
скрывают пароли и персональные данные, чтобы они не ушли внешнему провайдеру.
Смысл обращения определяет только LLM.
"""

import re
from dataclasses import dataclass, field

from helpdesk.errors import TicketInputError

MIN_MEANINGFUL_CHARS = 3

# «пароль: Qwerty123», «пароль от почты = abc», «password: x»
PASSWORD_RE = re.compile(
    r"(парол\w*|password|passwd|pwd)([^:=\n]{0,30}?)\s*[:=]\s*\S+",
    re.IGNORECASE,
)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
# Российские номера: +7 (999) 123-45-67, 89991234567 и т.п.
PHONE_RE = re.compile(r"(?:\+7|\b8)[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}\b")
# 16-значный номер карты (с пробелами/дефисами или без)
CARD_RE = re.compile(r"\b(?:\d{4}[\s-]?){3}\d{4}\b")


@dataclass
class PreparedTicket:
    text: str
    flags: list[str] = field(default_factory=list)


def mask_sensitive_data(text: str) -> tuple[str, bool]:
    """Заменяет пароли, email, телефоны и номера карт на метки.

    Возвращает (текст, были_ли_замены).
    """
    masked = PASSWORD_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}: [СКРЫТО]", text)
    masked = CARD_RE.sub("[НОМЕР КАРТЫ СКРЫТ]", masked)
    masked = EMAIL_RE.sub("[EMAIL СКРЫТ]", masked)
    masked = PHONE_RE.sub("[ТЕЛЕФОН СКРЫТ]", masked)
    return masked, masked != text


def prepare_ticket(text: str | None, max_length: int) -> PreparedTicket:
    """Проверяет ввод, обрезает слишком длинный текст, маскирует ПДн."""
    if text is None or not text.strip():
        raise TicketInputError("Введите текст обращения.")

    text = text.strip()
    meaningful = re.sub(r"[\W_]", "", text)  # только буквы и цифры
    if len(meaningful) < MIN_MEANINGFUL_CHARS:
        raise TicketInputError(
            "Текст обращения слишком короткий. Опишите, что именно не работает."
        )

    flags: list[str] = []
    if len(text) > max_length:
        text = text[:max_length]
        flags.append("text_truncated")

    # Пароль отмечаем отдельно: он скомпрометирован, и оператор должен попросить его сменить.
    if PASSWORD_RE.search(text):
        flags.append("password_masked")
    text, masked = mask_sensitive_data(text)
    if masked:
        flags.append("sensitive_data_masked")

    return PreparedTicket(text=text, flags=flags)
