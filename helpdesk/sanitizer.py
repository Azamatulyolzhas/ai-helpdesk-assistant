"""Подготовка текста обращения перед отправкой в LLM.

Здесь НЕТ классификации: регулярные выражения только проверяют ввод и
скрывают пароли и персональные данные, чтобы они не ушли внешнему провайдеру.
Смысл обращения определяет только LLM.
"""

import re
from dataclasses import dataclass, field

from helpdesk.errors import TicketInputError

MIN_MEANINGFUL_CHARS = 3

# Пароль в тексте обращения. Два варианта (проверяются по порядку):
# 1) без разделителя, если сразу за словом идёт токен с цифрой или спецсимволом:
#    «мой пароль Qwerty123 не подходит»;
# 2) с разделителем «:», «=», «—», « - »: «пароль: Qwerty123», «пароль от 1С — Qwerty123».
# «забыл пароль» и «сбросить пароль от почты» не совпадают: значения нет.
SECRET_TOKEN = r"\S*[\d!@#$%^&*_+=~]\S*"
PASSWORD_RE = re.compile(
    r"(?P<word>парол\w*|password|passwd|pwd)"
    r"(?:"
    r"(?P<space>\s+)" + SECRET_TOKEN +
    r"|"
    r"(?P<middle>[^:=—–\n]{0,30}?)(?P<sep>\s*[:=—–]\s*|\s+-\s+)\S+"
    r")",
    re.IGNORECASE,
)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
# Номера +7 / 8: +7 (999) 123-45-67, +7 701 234 56 78, 87012345678 и т.п.
PHONE_RE = re.compile(r"(?:\+7|\b8)[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}\b")
# ИИН (Казахстан): ровно 12 цифр отдельным словом
IIN_RE = re.compile(r"\b\d{12}\b")
# 16-значный номер карты (с пробелами/дефисами или без)
CARD_RE = re.compile(r"\b(?:\d{4}[\s-]?){3}\d{4}\b")


@dataclass
class PreparedTicket:
    text: str
    flags: list[str] = field(default_factory=list)


def _mask_password(match: re.Match) -> str:
    """Оставляет слово «пароль» и разделитель, заменяет только значение."""
    if match.group("space") is not None:
        return f"{match.group('word')}{match.group('space')}[СКРЫТО]"
    return f"{match.group('word')}{match.group('middle')}{match.group('sep')}[СКРЫТО]"


def mask_sensitive_data(text: str) -> tuple[str, bool]:
    """Заменяет пароли, email, телефоны, номера карт и ИИН на метки.

    Возвращает (текст, были_ли_замены).
    """
    masked = PASSWORD_RE.sub(_mask_password, text)
    masked = CARD_RE.sub("[НОМЕР КАРТЫ СКРЫТ]", masked)
    masked = IIN_RE.sub("[ИИН СКРЫТ]", masked)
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
