import pytest

from helpdesk.errors import TicketInputError
from helpdesk.sanitizer import mask_sensitive_data, prepare_ticket


@pytest.mark.parametrize("text", [None, "", "   ", "\n\t", "??", "!!!...", "a"])
def test_empty_or_meaningless_input_is_rejected(text):
    with pytest.raises(TicketInputError):
        prepare_ticket(text, max_length=100)


def test_long_text_is_truncated():
    prepared = prepare_ticket("Не работает VPN. " * 50, max_length=100)
    assert len(prepared.text) == 100
    assert "text_truncated" in prepared.flags


def test_password_is_masked():
    masked, changed = mask_sensitive_data("Мой пароль: Qwerty123! не подходит")
    assert changed
    assert "Qwerty123" not in masked
    assert "[СКРЫТО]" in masked


def test_password_with_words_before_separator_is_masked():
    masked, _ = mask_sensitive_data("пароль от почты = secret42")
    assert "secret42" not in masked


def test_email_phone_and_card_are_masked():
    text = "Пишите на ivan.petrov@corp.ru или +7 (912) 345-67-89, карта 1234 5678 9012 3456"
    masked, changed = mask_sensitive_data(text)
    assert changed
    for secret in ["ivan.petrov@corp.ru", "345-67-89", "9012 3456"]:
        assert secret not in masked


def test_mention_of_password_without_value_is_not_masked():
    text = "Не помню пароль от 1С"
    masked, changed = mask_sensitive_data(text)
    assert masked == text
    assert not changed


def test_flag_is_set_when_data_masked():
    prepared = prepare_ticket("Не могу войти, пароль: abc123", max_length=1000)
    assert "sensitive_data_masked" in prepared.flags
    assert "password_masked" in prepared.flags
    assert "abc123" not in prepared.text


def test_email_only_does_not_set_password_flag():
    prepared = prepare_ticket("Пишите на ivan@corp.ru, не работает почта", max_length=1000)
    assert "sensitive_data_masked" in prepared.flags
    assert "password_masked" not in prepared.flags
