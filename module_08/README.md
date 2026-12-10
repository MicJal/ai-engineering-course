# Модуль 8 - Помощник мастера смены «ПромТех» (Финальный проект)

Агентная система поддержки мастера смены: принимает задачу на естественном языке, в цикле ReAct за несколько шагов собирает факты из корпоративной системы учёта (MCP) и базы документации (RAG), запрашивает подтверждение человека перед созданием заявки и сохраняет готовый пакет результата на диск в `outbox/`.

## Структура проекта (`module_08/`)

```text
module_08/
├── main.py              # Единая точка входа CLI (интерактив, --task, --acceptance)
├── web_ui.py            # Лёгкий локальный веб-интерфейс (http://127.0.0.1:8000)
├── agent.py             # ReAct-цикл на GigaChat-2 (MAX_STEPS=8), MCP-клиент, подтверждение человека
├── mcp_server.py        # Отдельный MCP-сервер (stdio): list_equipment, get_equipment_status, create_ticket
├── rag_engine.py        # Гибридный RAG-поиск по data/corpus/ на встроенном Qdrant (без Docker)
├── package_writer.py    # Сохранение пакета результата (ticket.json, shift_sheet.md, trace.json/md)
├── requirements.txt     # Зависимости Python
├── .env.example         # Пример переменных окружения (GIGACHAT_CREDENTIALS)
├── REPORT.md            # Итоговая записка к защите
├── data/                # Реестр оборудования, статусы, корпус документов, tickets.jsonl, audit_log.jsonl
└── outbox/              # Пакеты результатов прогона (demo/, acceptance_*, acceptance_summary.json)
```

## Архитектура и компоненты

- `main.py` - единая точка входа CLI (интерактивный режим, разовый запуск `--task`, прогон приёмочных ситуаций `--acceptance`).
- `web_ui.py` - лёгкий локальный веб-интерфейс (`http://127.0.0.1:8000`) на стандартном Python `http.server` с пошаговой трассой и кнопками подтверждения заявки.
- `agent.py` - ReAct-агент на `GigaChat-2` (`MAX_STEPS = 8`), клиент MCP (`stdio`) и контур подтверждения записи человеком (`Human-in-the-loop`).
- `mcp_server.py` - отдельный MCP-сервер учёта оборудования (`list_equipment`, `get_equipment_status`, `create_ticket`) с нормализацией кириллицы/латиницы, валидацией по `data/equipment_registry.json` и аудитом в `data/audit_log.jsonl`.
- `rag_engine.py` - векторный и гибридный поиск по `data/corpus/` на встроенном `QdrantClient` (`qdrant_db/`, без Docker) и модели `paraphrase-multilingual-MiniLM-L12-v2` с порогом релевантности `MIN_SCORE = 0.58`.
- `package_writer.py` - сохранение пакета результата в `outbox/<run_id>/` (`ticket.json`, `shift_sheet.md`, `trace.json`, `trace.md`).
- `REPORT.md` - итоговая записка по проекту.

## Быстрый старт (локальный запуск)

1. В корне репозитория (или в `module_08/.env`) задайте ключ доступа к модели по образцу `.env.example`:
   ```env
   GIGACHAT_CREDENTIALS=ваш_ключ
   GIGACHAT_SCOPE=GIGACHAT_API_PERS
   ```
2. Установите зависимости в виртуальное окружение и перейдите в `module_08`:
   ```powershell
   pip install -r module_08/requirements.txt
   cd module_08
   ```
3. Запустите помощника удобным способом:
   ```powershell
   # Интерактивный режим в терминале
   python main.py

   # Или локальный веб-интерфейс (откроется http://127.0.0.1:8000)
   python web_ui.py

   # Прогон всех контрольных ситуаций (A-F, H) с сохранением в outbox/
   python main.py --acceptance
   ```

> При первом запуске индекс Qdrant в `module_08/qdrant_db/` собирается автоматически по документам из `data/corpus/`. Docker не требуется.

## Готовые примеры в `outbox/`

- `outbox/demo/` - штатное закрытие по насосу `НМ-205` (ситуация A: проверка MCP + поиск `INC-2026-001` и `REGL-GEN-01` + выявление расхождения с `CARD-НМ-205` + подтверждение и заявка `TKT-2026-001`).
- `outbox/acceptance_H_custom_km101/` - собственный сценарий по конвейеру `КМ-101` (заявка `TKT-2026-002`).
- `outbox/acceptance_B_*` .. `acceptance_F_*` - отказные ситуации и сменный лист без создания заявки.
- `outbox/acceptance_summary.json` - сводная таблица прогона.

## Документы задания

- [BRIEF.md](BRIEF.md), [ACCEPTANCE.md](ACCEPTANCE.md), [DEFENSE.md](DEFENSE.md), [RUBRIC.md](RUBRIC.md), [CHECKLIST.md](CHECKLIST.md), [REPORT.md](REPORT.md).
