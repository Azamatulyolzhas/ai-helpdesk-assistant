"""Веб-интерфейс прототипа: ввод обращения и просмотр карточки заявки.

Запуск: streamlit run app_streamlit.py
"""

import json

import streamlit as st

from helpdesk.agent import classify_ticket
from helpdesk.config import ConfigError
from helpdesk.errors import HelpDeskError, TicketInputError

EXAMPLES = {
    "1. Outlook": "Не могу войти в корпоративную почту Outlook.",
    "2. VPN": "Не работает подключение к VPN.",
    "3. Учётная запись": "Не могу войти в Windows: система сообщает, что учётная запись заблокирована.",
    "4. Teams": "Не открывается Microsoft Teams, невозможно подключиться к собранию.",
    "5. Отдел без системы": "У всего отдела отсутствует доступ к корпоративной системе.",
}

PRIORITY_COLORS = {"Critical": "red", "High": "orange", "Medium": "blue", "Low": "green"}

FLAG_LABELS = {
    "sensitive_data_masked": "В тексте были пароли или ПДн: они скрыты до отправки в LLM.",
    "text_truncated": "Текст слишком длинный и был обрезан.",
    "priority_manipulation_attempt": "Попытка задать приоритет или изменить инструкции: проигнорирована.",
    "low_confidence": "Низкая уверенность: нужны уточнения.",
    "not_it_request": "Обращение не относится к IT.",
}

st.set_page_config(page_title="AI HelpDesk Assistant", page_icon="🛠️", layout="centered")
st.title("🛠️ AI HelpDesk Assistant")
st.caption("Прототип AI-ассистента первой линии IT-поддержки")

st.write("Примеры обращений:")
columns = st.columns(len(EXAMPLES))
for column, (label, text) in zip(columns, EXAMPLES.items()):
    if column.button(label, use_container_width=True):
        st.session_state["ticket_text"] = text

ticket_text = st.text_area(
    "Текст обращения",
    key="ticket_text",
    height=140,
    placeholder="Опишите проблему: что не работает, с какого момента, затронуты ли коллеги…",
)

if st.button("Обработать обращение", type="primary"):
    try:
        with st.spinner("Анализирую обращение…"):
            card = classify_ticket(ticket_text)
    except TicketInputError as exc:
        st.warning(str(exc))
        st.stop()
    except ConfigError as exc:
        st.error(f"Ошибка конфигурации: {exc}")
        st.stop()
    except HelpDeskError as exc:
        st.error(str(exc))
        st.stop()

    color = PRIORITY_COLORS[card.priority.value]
    st.subheader("Карточка заявки")

    col1, col2, col3 = st.columns(3)
    col1.markdown(f"**Категория**  \n{card.category.value}")
    col2.markdown(f"**Тип**  \n{card.type.value}")
    col3.markdown(f"**Приоритет**  \n:{color}[**{card.priority.value}**]")

    col1, col2, col3 = st.columns(3)
    col1.markdown(f"**Группа**  \n{card.assignment_group}")
    col2.markdown(f"**Статус**  \n{card.status.value}")
    col3.markdown(f"**Уверенность**  \n{card.confidence.value}")

    st.markdown(f"**Почему такой приоритет:** {card.priority_reason}")

    for flag in card.flags:
        st.info(FLAG_LABELS.get(flag, flag))

    if card.clarifying_questions:
        st.markdown("**Уточняющие вопросы:**")
        for question in card.clarifying_questions:
            st.markdown(f"- {question}")

    st.markdown("**Рекомендации:**")
    for number, step in enumerate(card.recommendations, start=1):
        st.markdown(f"{number}. {step}")

    if card.additional_issues:
        st.markdown("**Другие проблемы в обращении (нужны отдельные заявки):**")
        for issue in card.additional_issues:
            st.markdown(f"- {issue}")

    st.markdown(f"**Обоснование:** {card.reasoning}")

    with st.expander("JSON карточки"):
        st.code(
            json.dumps(card.model_dump(mode="json"), ensure_ascii=False, indent=2),
            language="json",
        )
