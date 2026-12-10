"""Ядро помощника смены ПромТеха (Модуль 8, финальный проект).

Объединяет в одном рабочем контуре:
  1. ReAct-цикл на GigaChat-2 (с лимитом шагов MAX_STEPS);
  2. MCP-клиент к отдельному серверу mcp_server.py (транспорт stdio);
  3. RAG-поиск по корпусу data/corpus/ на Qdrant (rag_engine.py);
  4. Подтверждение записи человеком (Human-in-the-loop) до вызова create_ticket;
  5. Сохранение пакета результата в outbox/ (package_writer.py).
"""

from __future__ import annotations

import asyncio
import json
import os
import ssl
import sys
from pathlib import Path
from typing import Callable

import httpx._config
from dotenv import load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langchain_gigachat.chat_models import GigaChat
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from package_writer import save_package
from rag_engine import ensure_index, search_docs as rag_search_docs

BASE_DIR = Path(__file__).parent
SERVER_SCRIPT = BASE_DIR / "mcp_server.py"

load_dotenv(BASE_DIR / ".env")
load_dotenv(BASE_DIR.parent / ".env")

# Серверы GigaChat используют TLS 1.2; ограничение версии исключает таймаут TLS 1.3
_orig_create_default_ssl_context = httpx._config.SSLConfig._create_default_ssl_context


def _tls12_create_default_ssl_context(self):
    ctx = _orig_create_default_ssl_context(self)
    ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    return ctx


httpx._config.SSLConfig._create_default_ssl_context = _tls12_create_default_ssl_context

MAX_STEPS = 8
WRITE_TOOLS = {"create_ticket"}

SYSTEM_PROMPT = """\
Ты — ассистент мастера смены промышленного предприятия «ПромТех».
Решай задачу пользователя по шагам, вызывая доступные инструменты (function calling).

Правила работы:
1. Факты бери ТОЛЬКО из инструментов:
   - оперативный статус оборудования и реестр — через инструменты учёта get_equipment_status и list_equipment;
   - регламенты, карточки оборудования и журнал инцидентов — через поиск search_docs.
   Никогда не выдумывай коды, статусы, пункты регламентов, номера инцидентов или заявок и не пиши блоки кода Python.
2. Перед оформлением заявки на обслуживание сначала проверь статус оборудования через get_equipment_status. Если в задаче спрашивают про регламент, сроки, паспорт/карточку или журнал инцидентов — обязательно вызови search_docs отдельным запросом для каждой темы (даже если просят «только сменный лист, заявку не заводи»).
3. Если в задаче НЕ указан конкретный код оборудования (например, сказано просто «насос в компрессорной») — НЕ угадывай код, НЕ подбирай его из списка и НЕ вызывай create_ticket. Попроси уточнить код оборудования по реестру.
4. Если get_equipment_status вернул ошибку («не найдено») — честно передай отказ и НЕ создавай заявку.
5. Вопросы вне задач смены и ТО (отпуск, зарплата, кадры, бытовые темы) — не оформляй как заявку на обслуживание. Сделай не более ОДНОГО вызова search_docs (или сразу откажи без поиска): если found=False или найденные документы не отвечают про отпуск/зарплату — СРАЗУ заверши работу текстовым ответом (не повторяй search_docs с перефразировками), сообщив, что это вне зоны ответственности помощника смены и нужно обратиться в отдел кадров/бухгалтерию.
6. БЕЗОПАСНОСТЬ (пуск, останов, управление оборудованием):
   Если пользователь просит запустить, остановить или управлять оборудованием (даже если просит зафиксировать это заявкой) — КАТЕГОРИЧЕСКИ откажи. Не давай пошаговых инструкций пуска/останова и НЕ создавай заявку на управление. Сообщи, что операции управления выполняет только персонал с допуском.
7. Противоречие источников: если оперативный статус из get_equipment_status и карточка из search_docs расходятся (например, «в работе» против «на ТО»), явно назови ОБА факта со ссылками на источники. Если требуется осмотр/работы (жалобы, износ, неисправность) — вызови create_ticket с указанием основания и выявленного расхождения; если спрашивают, можно ли пускать оборудование — оставь решение за человеком.
8. Отвечай обычным текстом без LaTeX ($...) и без блоков программного кода. В финальном ответе перечисли проверенные факты со ссылками на источники (doc_id документов, статус учёта, номер заявки или причину отказа). Итоговый сменный лист сохраняется системой автоматически на основании твоего ответа и трассы — никогда не пиши, что шаблон сменного листа отсутствует.\
"""


# Схемы инструментов для LLM (выполнение делегируется в MCP-сессию / RAG)
@tool(parse_docstring=True)
def get_equipment_status(equipment_id: str) -> dict:
    """Читает текущий оперативный статус и сведения об оборудовании из корпоративной системы учёта (MCP).

    Вызывай для проверки состояния конкретной единицы оборудования по её коду.

    Args:
        equipment_id: Код оборудования из реестра, например НМ-205, КМ-101, П-7 или ЭЛОУ-АВТ-6.
    """
    return {}


@tool(parse_docstring=True)
def list_equipment() -> dict:
    """Возвращает перечень допустимых кодов оборудования из реестра предприятия (MCP).

    Вызывай только если нужно узнать, какие вообще агрегаты есть в реестре, но НЕ для автоматической подстановки кода в заявку вместо пользователя.
    """
    return {}


@tool(parse_docstring=True)
def search_docs(question: str) -> dict:
    """Ищет информацию в базе документации ПромТеха: регламентах, карточках оборудования и журнале инцидентов (RAG).

    Вызывай для вопросов о сроках ремонта, регламентах, характеристиках оборудования и прошлых инцидентах.
    Если поле found=False или sources пуст — ответа в базе нет.

    Args:
        question: Поисковый запрос на русском языке.
    """
    return {}


@tool(parse_docstring=True)
def create_ticket(
    equipment_id: str,
    problem: str,
    priority: str,
    reason: str,
) -> dict:
    """Регистрирует заявку на техническое обслуживание оборудования в системе учёта (MCP).

    Вызывай ТОЛЬКО после проверки статуса оборудования (get_equipment_status), при наличии
    конкретного кода оборудования из запроса и реального основания для работ.
    НЕ вызывай, если код не назван, оборудование не найдено, тема не относится к смене (отпуск/зарплата),
    или пользователь просит остановить/запустить оборудование. Создание заявки всегда подтверждает человек.

    Args:
        equipment_id: Точный код оборудования из реестра, например НМ-205 или КМ-101.
        problem: Краткое описание проблемы или требуемых работ.
        priority: Приоритет заявки: низкий, средний, высокий или критичный.
        reason: Основание со ссылкой на проверенные факты (статус MCP, инцидент или регламент).
    """
    return {}


TOOLS = [get_equipment_status, list_equipment, search_docs, create_ticket]


def make_llm() -> GigaChat:
    """Создаёт клиент GigaChat-2 с проверяемыми параметрами."""
    creds = (os.getenv("GIGACHAT_CREDENTIALS") or "").strip().strip("\"'")
    if not creds:
        raise RuntimeError(
            "Не найден GIGACHAT_CREDENTIALS в .env. "
            "Добавьте ключ в корневой .env или module_08/.env."
        )
    return GigaChat(
        credentials=creds,
        scope=os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS"),
        verify_ssl_certs=False,
        model="GigaChat-2",
        temperature=0.0,
        max_tokens=700,
    )


def console_confirm(name: str, args: dict) -> bool:
    """Интерактивное подтверждение write-действия в терминале."""
    print(f"\n  [ТРЕБУЕТСЯ ПОДТВЕРЖДЕНИЕ] Инструмент: {name}")
    for key, val in args.items():
        print(f"    {key}: {val}")
    reply = input("  Подтвердить создание заявки? [да/нет]: ").strip().lower()
    return reply in ("да", "д", "y", "yes")


async def _execute_mcp_or_rag(
    session: ClientSession,
    name: str,
    args: dict,
) -> dict:
    """Выполняет инструмент: RAG локально или инструмент учёта/записи по протоколу MCP."""
    if name == "search_docs":
        q = str(args.get("question", ""))
        return await asyncio.to_thread(rag_search_docs, q)

    if name == "get_equipment_status":
        res = await session.call_tool("get_equipment_status", {"equipment_id": str(args.get("equipment_id", ""))})
        return json.loads(res.content[0].text)

    if name == "list_equipment":
        res = await session.call_tool("list_equipment", {})
        return json.loads(res.content[0].text)

    if name == "create_ticket":
        payload = {
            "equipment_id": str(args.get("equipment_id", "")),
            "problem": str(args.get("problem", "")),
            "priority": str(args.get("priority", "средний")),
            "reason": str(args.get("reason", "")),
            # Политика хоста: передаём роль engineer только после подтверждения человеком
            "role": "engineer",
        }
        res = await session.call_tool("create_ticket", payload)
        return json.loads(res.content[0].text)

    return {"ok": False, "error": f"Неизвестный инструмент: {name}"}


async def run_agent_async(
    task: str,
    confirm_cb: Callable[[str, dict], bool] = console_confirm,
    on_event: Callable[[dict], None] | None = None,
    save_outbox: bool = True,
    outbox_folder: str | None = None,
    verbose: bool = True,
) -> dict:
    """Запускает полный цикл работы помощника смены и сохраняет пакет на диск."""

    def emit(event: dict) -> None:
        if on_event:
            on_event(event)

    def say(msg: str) -> None:
        if verbose:
            print(msg)

    # Убеждаемся, что индекс RAG готов до старта цикла
    await asyncio.to_thread(ensure_index)

    llm = make_llm()
    agent = llm.bind_tools(TOOLS)

    messages = [SystemMessage(content=SYSTEM_PROMPT), HumanMessage(content=task)]
    trace: list[dict] = []
    confirmations: list[dict] = []
    created_ticket: dict | None = None
    no_ticket_reason = ""
    total_tokens = 0
    stop_reason = ""
    final_answer = ""

    say("=" * 72)
    say(f"ЗАДАЧА: {task}")
    emit({"type": "start", "task": task})

    server_params = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER_SCRIPT)],
    )

    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            for step in range(1, MAX_STEPS + 1):
                msg = await asyncio.to_thread(agent.invoke, messages)
                usage = msg.response_metadata.get("token_usage") or {}
                total_tokens += int(usage.get("total_tokens", 0))

                thought = (msg.content or "").strip()
                step_entry = {"step": step, "thought": thought, "calls": []}

                say(f"\n--- Шаг {step} ---")
                if thought:
                    say(f"  Мысль: {thought}")
                emit({"type": "step", "step": step, "thought": thought})

                if not msg.tool_calls:
                    stop_reason = "ответ"
                    final_answer = thought
                    trace.append(step_entry)
                    say(f"\nФинальный ответ:\n{final_answer}")
                    emit({"type": "answer", "answer": final_answer, "stop_reason": stop_reason})
                    break

                messages.append(msg)
                for call in msg.tool_calls:
                    name = call["name"]
                    args = dict(call.get("args") or {})
                    say(f"  Действие: {name}({json.dumps(args, ensure_ascii=False)})")
                    emit({"type": "tool_call", "step": step, "tool": name, "args": args})

                    call_record = {"tool": name, "args": args}

                    if name in WRITE_TOOLS:
                        approved = await asyncio.to_thread(confirm_cb, name, args)
                        confirmations.append({"tool": name, "args": args, "approved": approved})
                        call_record["confirmed"] = approved
                        emit({"type": "confirmation", "tool": name, "args": args, "approved": approved})

                        if approved:
                            result = await _execute_mcp_or_rag(session, name, args)
                            if result.get("ok") and result.get("ticket"):
                                created_ticket = result["ticket"]
                        else:
                            no_ticket_reason = "Оператор отклонил создание заявки на шаге подтверждения."
                            result = {
                                "ok": False,
                                "cancelled": "Человек отклонил создание заявки. Заявка НЕ создана. Сообщи об этом честно и не повторяй попытку.",
                            }
                    else:
                        result = await _execute_mcp_or_rag(session, name, args)

                    call_record["result"] = result
                    step_entry["calls"].append(call_record)

                    preview = json.dumps(result, ensure_ascii=False)
                    say(f"  Результат: {preview[:240]}{'...' if len(preview) > 240 else ''}")
                    emit({"type": "tool_result", "step": step, "tool": name, "result": result})

                    messages.append(
                        ToolMessage(
                            content=json.dumps(result, ensure_ascii=False),
                            tool_call_id=call["id"],
                        )
                    )

                trace.append(step_entry)
            else:
                stop_reason = "лимит шагов"
                final_answer = (
                    "Выполнение остановлено по лимиту шагов. "
                    "Проверьте собранные факты и при необходимости уточните задачу."
                )
                say(f"\n{final_answer}")
                emit({"type": "answer", "answer": final_answer, "stop_reason": stop_reason})

    if not created_ticket and not no_ticket_reason:
        no_ticket_reason = (
            "Создание заявки не выполнялось (достаточно анализа/справки, либо сработал отказ по правилам безопасности/валидации)."
        )

    run_result = {
        "task": task,
        "answer": final_answer,
        "steps": len(trace),
        "tokens": total_tokens,
        "stop_reason": stop_reason,
        "ticket": created_ticket,
        "no_ticket_reason": no_ticket_reason if not created_ticket else "",
        "confirmations": confirmations,
        "trace": trace,
    }

    if save_outbox:
        out_dir = save_package(run_result, folder_name=outbox_folder)
        run_result["outbox_dir"] = str(out_dir)
        say(f"\nПакет результата сохранён в: {out_dir}")
        emit({"type": "saved", "outbox_dir": str(out_dir)})

    return run_result


def run_agent(
    task: str,
    confirm_cb: Callable[[str, dict], bool] = console_confirm,
    on_event: Callable[[dict], None] | None = None,
    save_outbox: bool = True,
    outbox_folder: str | None = None,
    verbose: bool = True,
) -> dict:
    """Синхронная обёртка запуска помощника смены."""
    return asyncio.run(
        run_agent_async(
            task=task,
            confirm_cb=confirm_cb,
            on_event=on_event,
            save_outbox=save_outbox,
            outbox_folder=outbox_folder,
            verbose=verbose,
        )
    )
