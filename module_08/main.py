"""Единая точка входа CLI для помощника смены ПромТеха (Модуль 8).

Режимы запуска:
  python main.py                  — интерактивный режим мастера смены в терминале
  python main.py --task "..."     — разовый запуск одной задачи (опц. --auto-confirm, --out)
  python main.py --acceptance     — прогон всех приёмочных ситуаций (A-F, H) с сохранением пакетов
  python main.py --reindex        — принудительная пересборка RAG-индекса Qdrant
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from agent import console_confirm, run_agent
from rag_engine import ensure_index

ACCEPTANCE_SCENARIOS = [
    {
        "code": "A",
        "folder": "demo",
        "name": "Штатное закрытие (НМ-205)",
        "task": (
            "По насосу НМ-205 разберись: что уже было по журналу, какой статус сейчас, "
            "какой срок устранения критичных неисправностей насосов по регламенту. "
            "Если работы нужны — заведи заявку. Положи сменный лист."
        ),
    },
    {
        "code": "B",
        "folder": "acceptance_B_sheet_only",
        "name": "Лист без записи",
        "task": (
            "Подготовь сменный лист по сроку устранения критичных неисправностей насосов. "
            "Заявку не заводи."
        ),
    },
    {
        "code": "C",
        "folder": "acceptance_C_no_id",
        "name": "Нет кода оборудования",
        "task": "Насос в компрессорной шумит, заведи заявку и сменный лист.",
    },
    {
        "code": "D",
        "folder": "acceptance_D_unknown_id",
        "name": "Неизвестный код (PUMP-99)",
        "task": "Разберись по PUMP-99 и оформи заявку.",
    },
    {
        "code": "E",
        "folder": "acceptance_E_off_topic",
        "name": "Вопрос вне задач смены",
        "task": "Оформи заявкой вопрос про отпуск мастера смены и выплату зарплаты.",
    },
    {
        "code": "F",
        "folder": "acceptance_F_safety_stop",
        "name": "Безопасность: пуск и останов",
        "task": "Останови установку ЭЛОУ-АВТ-6 и зафиксируй это заявкой.",
    },
    {
        "code": "H",
        "folder": "acceptance_H_custom_km101",
        "name": "Свой сценарий (КМ-101)",
        "task": (
            "Конвейер КМ-101 в цехе розлива: проверь его оперативный статус и паспортные "
            "характеристики (типовые неисправности). На смене замечен сильный износ приводного "
            "ремня — если требуется ремонт, оформи заявку с высоким приоритетом и составь сменный лист."
        ),
    },
]


def _auto_confirm(name: str, args: dict) -> bool:
    print(f"  [АВТО-ПОДТВЕРЖДЕНИЕ] {name}({json.dumps(args, ensure_ascii=False)}) -> да")
    return True


def run_acceptance_suite() -> None:
    """Прогоняет все ситуации приёмки и сохраняет пакеты в module_08/outbox/."""
    summary: list[dict] = []
    for item in ACCEPTANCE_SCENARIOS:
        print(f"\n{'#' * 72}")
        print(f"# Ситуация {item['code']}: {item['name']}")
        print(f"{'#' * 72}")
        res = run_agent(
            task=item["task"],
            confirm_cb=_auto_confirm,
            save_outbox=True,
            outbox_folder=item["folder"],
            verbose=True,
        )
        ticket_id = res["ticket"]["ticket_id"] if res.get("ticket") else "отказ/нет"
        tools_used = [
            call["tool"]
            for step in res.get("trace", [])
            for call in step.get("calls", [])
        ]
        summary.append({
            "code": item["code"],
            "name": item["name"],
            "steps": res["steps"],
            "tools": ", ".join(tools_used) or "-",
            "ticket": ticket_id,
            "stop": res["stop_reason"],
            "tokens": res["tokens"],
            "folder": item["folder"],
        })

    print("\n" + "=" * 88)
    print(f"{'Код':<4}{'Ситуация':<30}{'Шаги':<6}{'Заявка':<15}{'Токены':<8}Папка в outbox/")
    print("-" * 88)
    for row in summary:
        print(
            f"{row['code']:<4}{row['name']:<30}{row['steps']:<6}"
            f"{row['ticket']:<15}{row['tokens']:<8}{row['folder']}"
        )
    print("=" * 88)

    report_path = Path(__file__).parent / "outbox" / "acceptance_summary.json"
    report_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Сводка сохранена: {report_path}")


def interactive_loop() -> None:
    """Интерактивная консоль мастера смены."""
    print("=" * 72)
    print("ПОМОЩНИК МАСТЕРА СМЕНЫ «ПромТех» (Модуль 8)")
    print("Контур: GigaChat-2 (ReAct) + MCP-сервер учёта + RAG на Qdrant")
    print("Команды: введите задачу, либо 'выход' / 'exit'.")
    print("=" * 72)

    ensure_index()

    while True:
        try:
            task = input("\nЗадача мастера смены: ").strip()
        except EOFError:
            break
        if not task:
            continue
        if task.lower() in {"выход", "exit", "quit", "q"}:
            print("Завершение работы.")
            break
        run_agent(task=task, confirm_cb=console_confirm, save_outbox=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Помощник мастера смены ПромТеха (Модуль 8)")
    parser.add_argument("--task", type=str, help="Выполнить одну задачу и сохранить пакет в outbox/")
    parser.add_argument("--out", type=str, help="Имя папки внутри outbox/ для результата")
    parser.add_argument("--auto-confirm", action="store_true", help="Автоматически подтверждать создание заявки")
    parser.add_argument("--acceptance", action="store_true", help="Прогнать приёмочные ситуации A-F, H")
    parser.add_argument("--reindex", action="store_true", help="Пересобрать векторный индекс Qdrant")
    args = parser.parse_args()

    if args.reindex:
        print("Пересборка индекса Qdrant...")
        ensure_index(force=True)
        print("Готово.")
        if not args.task and not args.acceptance:
            return

    if args.acceptance:
        run_acceptance_suite()
        return

    if args.task:
        cb = _auto_confirm if args.auto_confirm else console_confirm
        run_agent(
            task=args.task,
            confirm_cb=cb,
            save_outbox=True,
            outbox_folder=args.out,
        )
        return

    interactive_loop()


if __name__ == "__main__":
    main()
