"""Ошибки приложения. У каждой понятное пользователю сообщение.

UI и API ловят эти исключения и показывают текст, а не traceback.
"""


class HelpDeskError(Exception):
    """Базовая ошибка приложения."""


class TicketInputError(HelpDeskError):
    """Некорректный ввод: пустой текст, слишком короткий и т.п."""


class LLMError(HelpDeskError):
    """Базовая ошибка при работе с LLM."""


class LLMAuthError(LLMError):
    """Проблема доступа: ключ недействителен или модель недоступна. Повтор не поможет."""


class LLMRateLimitError(LLMError):
    """Превышен лимит запросов к LLM (HTTP 429)."""


class LLMUnavailableError(LLMError):
    """LLM недоступна: таймаут, сетевая ошибка, ошибка сервера 5xx."""


class LLMResponseError(LLMError):
    """LLM вернула ответ, который не удалось привести к схеме."""
