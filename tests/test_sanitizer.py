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


@pytest.mark.parametrize(
    "text, secret",
    [
        ("Мой пароль: Qwerty123", "Qwerty123"),
        ("пароль=Qwerty123", "Qwerty123"),
        ("пароль от 1С — Qwerty123", "Qwerty123"),
        ("пароль от 1С – Qwerty123", "Qwerty123"),
        ("пароль от VPN - Qwerty123", "Qwerty123"),
        ("мой пароль Qwerty123 не подходит", "Qwerty123"),
        ("Пароль Qwerty123: не подходит", "Qwerty123"),
        ("password P@ssw0rd doesn't work", "P@ssw0rd"),
        ("ввожу пароль qwerty! и ничего", "qwerty!"),
    ],
)
def test_password_variants_are_masked(text, secret):
    masked, changed = mask_sensitive_data(text)
    assert changed
    assert secret not in masked
    assert "[СКРЫТО]" in masked


@pytest.mark.parametrize(
    "text",
    [
        "забыл пароль",
        "Забыл пароль, помогите",
        "сбросить пароль от почты",
        "Прошу сбросить пароль от почты.",
        "Не помню пароль от 1С",
        "пароль от wi-fi не подходит",
        "Какой пароль от гостевой сети?",
    ],
)
def test_password_mentions_without_value_are_not_masked(text):
    masked, changed = mask_sensitive_data(text)
    assert masked == text
    assert not changed


def test_iin_is_masked():
    masked, changed = mask_sensitive_data("Мой ИИН 990101300123, оформите доступ")
    assert changed
    assert "990101300123" not in masked
    assert "[ИИН СКРЫТ]" in masked


@pytest.mark.parametrize("number", ["1234567890123", "12345678901"])
def test_numbers_of_other_length_are_not_treated_as_iin(number):
    masked, _ = mask_sensitive_data(f"Номер заявки {number}")
    assert "[ИИН СКРЫТ]" not in masked


@pytest.mark.parametrize(
    "phone",
    ["+7 701 234 56 78", "+7 (701) 234-56-78", "+77012345678", "87012345678", "8 747 123 45 67"],
)
def test_kazakhstan_phones_are_masked(phone):
    masked, changed = mask_sensitive_data(f"Перезвоните на {phone}, пожалуйста")
    assert changed
    assert "[ТЕЛЕФОН СКРЫТ]" in masked
    assert phone not in masked


def test_password_flag_is_not_set_for_forgotten_password():
    prepared = prepare_ticket("Забыл пароль от почты, прошу сбросить", max_length=1000)
    assert "password_masked" not in prepared.flags
    assert "sensitive_data_masked" not in prepared.flags


def test_flag_is_set_when_data_masked():
    prepared = prepare_ticket("Не могу войти, пароль: abc123", max_length=1000)
    assert "sensitive_data_masked" in prepared.flags
    assert "password_masked" in prepared.flags
    assert "abc123" not in prepared.text


def test_email_only_does_not_set_password_flag():
    prepared = prepare_ticket("Пишите на ivan@corp.ru, не работает почта", max_length=1000)
    assert "sensitive_data_masked" in prepared.flags
    assert "password_masked" not in prepared.flags
