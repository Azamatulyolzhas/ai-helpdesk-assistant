# AI HelpDesk Assistant

Прототип AI-ассистента 1-й линии IT-поддержки: принимает текст обращения сотрудника
и возвращает структурированную карточку заявки в JSON — категорию, тип, приоритет
с обоснованием, группу назначения, статус, рекомендации и уточняющие вопросы.

> Статус: в разработке. Полное описание логики AI, промптов, результатов тестов
> и известных ограничений будет добавлено в этот README.

## Стек

- Python 3.11, FastAPI, Pydantic
- LLM: Google Gemini (`google-genai`, structured output по JSON-схеме)
- Интерфейс: одна страница на HTML/CSS/JS, которую отдаёт FastAPI
- Тесты: pytest, LLM подменяется фейковым клиентом (без сети и ключа)

## Запуск

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS / Linux
pip install -r requirements.txt

copy .env.example .env          # Windows (macOS / Linux: cp .env.example .env)
# впишите GEMINI_API_KEY в .env — ключ: https://aistudio.google.com/apikey

uvicorn api:app --reload
```

- Интерфейс: http://127.0.0.1:8000
- Swagger: http://127.0.0.1:8000/docs

## Тесты

```bash
pytest                              # юнит-тесты без сети
python scripts/run_test_cases.py    # прогон тестовых обращений через реальную LLM
```

## Структура

```
api.py                  FastAPI: страница, /api/analyze, /api/health
helpdesk/
  agent.py              главный поток: проверка ввода → LLM → валидация → карточка
  prompts.py            системный промпт и few-shot примеры
  llm_client.py         клиент Gemini: таймауты, повторы, обработка ошибок API
  sanitizer.py          проверка ввода, маскирование паролей и ПДн до отправки в LLM
  schemas.py            Pydantic-схемы ответа LLM и карточки заявки
  config.py, errors.py  настройки из .env и ошибки приложения
static/                 index.html, styles.css, app.js
scripts/                прогон тестовых обращений
tests/                  юнит-тесты
```

Секреты хранятся только в `.env`, который не попадает в репозиторий.
