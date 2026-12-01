# AI-помощник для бизнес-банка ИП (демо)

> **Симуляция.** Это демонстрационный прототип. Реального банка, реальных счетов и реальных денег нет. Все счета, контрагенты и операции синтетические. Платёж исполняется только внутри имитации (`SIMULATED`).

Чат-помощник понимает запрос на русском (текстом или голосом), проверяет баланс и контрагента, готовит черновик платежа и **не исполняет его до явного нажатия «Подтвердить»** в интерфейсе. Подтверждение проверяется и на сервере.

## Структура

```
backend/    Django + DRF: банковская имитация, платежи (состояния, идемпотентность, аудит), агент (правила)
frontend/   React 18 + Vite + TypeScript: главный экран, чат, карточка платежа
```

## Запуск

Требования: Python 3.11+, Node.js 18+.

### Backend

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
python manage.py migrate
python manage.py seed_demo
python manage.py runserver 127.0.0.1:8000
```

### Frontend

```powershell
cd frontend
npm.cmd install
npm.cmd run dev
```

Открыть адрес, который напечатает Vite (обычно http://localhost:5173). Запросы `/api` проксируются на `127.0.0.1:8000`.

### Тесты и сборка

```powershell
cd backend
python manage.py test tests

cd ..\frontend
npm.cmd run test
npm.cmd run build
```

## Демо-сценарий

1. Выберите клиента (по умолчанию ИП Васин, клиент 20).
2. В чате: «Сколько денег на счетах?»
3. «Подготовь платёж ООО Альфа на 450 BYN за канцтовары» → агент покажет шаги, получателя и черновик.
4. Проверьте карточку и нажмите «Подтвердить» (или «Отмена»). Только после подтверждения создаётся запрос исполнения.
5. Статус и история обновляются по ответу сервера.

Голосовой ввод доступен в браузерах с Web Speech API (Chrome, Edge, Safari). В остальных текст вводится вручную.

## Переменные окружения (`backend/.env`)

| Переменная | Значение по умолчанию | Назначение |
|---|---|---|
| `DJANGO_SECRET_KEY` | `change-me-demo-only` | Секрет Django (только для демо) |
| `DJANGO_DEBUG` | `1` | Режим отладки |
| `MOCK_BANK_MODE` | `ok` | Поведение имитации: `ok`, `timeout`, `reject`, `malformed` |
| `DEMO_CURRENCY` | `BYN` | Валюта демо |
| `PAYMENT_LIMIT` | `10000` | Лимит одного платежа |
| `DEMO_TODAY` | `2026-11-24` | Опорная дата для «последних N дней» |
| `LLM_PROVIDER` | `none` | `none` = детерминированный режим правил. Live LLM не подключён |
| `LLM_API_KEY` | пусто | Не требуется в демо-режиме. Не коммитить |

## API (префикс `/api`)

| Метод и путь | Назначение |
|---|---|
| `GET /v1/clients` | Список клиентов |
| `GET /v1/accounts?client_id=` | Счета клиента |
| `GET /v1/accounts/<iban>/balance?client_id=` | Баланс счёта |
| `GET /v1/transactions?client_id=&days=` | История операций (`date_from`, `date_to`, `limit`) |
| `GET /v1/counterparties?client_id=&query=` | Поиск контрагентов (имя, УНП, ID) |
| `GET /v1/payments?client_id=` | Список платежей |
| `POST /v1/payments` | Подготовка черновика (`client_id`, `account_iban`, `counterparty_id`, `amount`, `currency`, `purpose`) |
| `POST /v1/payments/validate` | Проверка без создания платежа |
| `GET /v1/payments/<id>?client_id=` | Статус платежа |
| `GET /v1/payments/<id>/audit?client_id=` | Журнал аудита |
| `POST /v1/payments/<id>/confirm` | Подтверждение. Нужны `confirmed: true`, заголовок `Idempotency-Key` |
| `POST /v1/payments/<id>/cancel` | Отмена черновика |
| `POST /v1/chat` | Сообщение агенту (`client_id`, `message`, `session_id?`) |
| `GET /v1/sessions/<id>?client_id=` | Состояние сессии чата |

Ошибки возвращаются в виде `{"error": {"code", "message"}}`.

## Гарантии платежей

- `prepare` создаёт черновик `DRAFT → AWAITING_CONFIRMATION` и не списывает деньги.
- `confirm` без `confirmed: true` отклоняется (`CONFIRMATION_REQUIRED`), деньги не списываются.
- Повторное подтверждение с тем же `Idempotency-Key` возвращает текущий платёж (`replayed`), второго списания нет.
- Ошибки имитации (`timeout`, `reject`, `malformed`) переводят платёж в `FAILED`. Успех показывается только после успешного ответа имитации.
- Все суммы считаются через `Decimal`.

## Ограничения

- Нет реального API банка. Используется локальная имитация, а не интеграция со СберБизнес.
- Live LLM не подключён. Агент работает по правилам (`mode: demo-rules`).
- Документы, календарь и создание договоров не реализованы.
- Голос зависит от браузера (Web Speech API).
- Дизайн следует прототипу СберБизнес (зелёный акцент). Исходный `AGENTS.md` описывал тёмную plum-палитру с magenta. Выбран вариант прототипа по запросу пользователя.
- Демо-данные взяты из прототипа и частично неполные. Расхождения (например, IBAN у клиента 22) показываются как предупреждения и не исправляются автоматически.
