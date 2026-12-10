"""Сохранение пакета результата работы помощника смены в module_08/outbox/.

После каждого запуска формируется папка с набором артефактов:
  - ticket.json    — созданная заявка либо явный структурированный отказ;
  - shift_sheet.md — сменный лист со ссылками на источники и итогами проверок;
  - trace.json     — машиночитаемая трасса шагов, вызовов инструментов и токенов;
  - trace.md       — читаемая пошаговая трасса для быстрой проверки на защите.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).parent
OUTBOX_DIR = BASE_DIR / "outbox"


def _extract_facts(trace_steps: list[dict]) -> list[str]:
    """Извлекает привязанные к инструментам факты и источники из трассы шагов."""
    facts: list[str] = []
    for step in trace_steps:
        for call in step.get("calls", []):
            name = call.get("tool")
            res = call.get("result") or {}
            if name == "get_equipment_status":
                if res.get("ok"):
                    line = (
                        f"- **MCP `get_equipment_status` ({res.get('equipment_id')})**: "
                        f"наименование — {res.get('name')}; статус — «{res.get('status')}»; "
                        f"участок — {res.get('location')}; последнее ТО — {res.get('last_service')}."
                    )
                    if res.get("note"):
                        line += f" Примечание: {res.get('note')}"
                    if res.get("conflict_with_docs"):
                        line += f" Расхождение: {res.get('conflict_with_docs')}"
                    facts.append(line)
                else:
                    facts.append(
                        f"- **MCP `get_equipment_status`**: отказ - {res.get('error')}"
                    )
            elif name == "list_equipment":
                count = len(res.get("equipment") or [])
                facts.append(
                    f"- **MCP `list_equipment`**: прочитан реестр оборудования ({count} ед.)."
                )
            elif name == "search_docs":
                sources = res.get("sources") or []
                if res.get("found") and sources:
                    facts.append(
                        f"- **RAG `search_docs`** (`{call.get('args', {}).get('question', '')}`): "
                        f"найдены источники: {', '.join(sources)}."
                    )
                else:
                    facts.append(
                        f"- **RAG `search_docs`** (`{call.get('args', {}).get('question', '')}`): "
                        "релевантных документов в базе знаний не найдено (sources пуст)."
                    )
            elif name == "create_ticket":
                if call.get("confirmed") is False:
                    facts.append(
                        "- **MCP `create_ticket`**: создание заявки отклонено человеком."
                    )
                elif res.get("ok"):
                    t = res.get("ticket") or {}
                    facts.append(
                        f"- **MCP `create_ticket`**: создана заявка `{t.get('ticket_id')}` "
                        f"по оборудованию `{t.get('equipment_id')}`, приоритет `{t.get('priority')}`."
                    )
                else:
                    facts.append(
                        f"- **MCP `create_ticket`**: ошибка/блокировка - {res.get('error')}"
                    )
    return facts


def save_package(run_result: dict, folder_name: str | None = None) -> Path:
    """Сохраняет пакет результата на диск и возвращает путь к папке пакета."""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    target_name = folder_name or f"run_{ts}"
    out_dir = OUTBOX_DIR / target_name
    out_dir.mkdir(parents=True, exist_ok=True)

    ticket = run_result.get("ticket")
    if ticket:
        ticket_payload = {"created": True, "ticket": ticket}
        decision_summary = (
            f"Создана заявка `{ticket['ticket_id']}` на оборудование "
            f"`{ticket['equipment_id']}` (приоритет: {ticket['priority']})."
        )
    else:
        reason = run_result.get("no_ticket_reason") or (
            "Заявка в систему учёта не создавалась по результатам проверки."
        )
        ticket_payload = {
            "created": False,
            "reason": reason,
            "stop_reason": run_result.get("stop_reason", ""),
        }
        decision_summary = f"Заявка НЕ создавалась. Причина: {reason}"

    (out_dir / "ticket.json").write_text(
        json.dumps(ticket_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    facts = _extract_facts(run_result.get("trace", []))
    facts_block = "\n".join(facts) if facts else "- Инструменты не вызывались."

    confirmations = run_result.get("confirmations", [])
    if confirmations:
        conf_lines = [
            f"- Запрос подтверждения `{c['tool']}` ({c['args'].get('equipment_id', '')}): "
            f"{'подтверждено человеком' if c['approved'] else 'отклонено человеком'}"
            for c in confirmations
        ]
        conf_block = "\n".join(conf_lines)
    else:
        conf_block = "- Запрос подтверждения записи не требовался (write-действий не выполнялось)."

    shift_lines = [
        "# Сменный лист ПромТеха",
        "",
        f"- **Идентификатор прогона:** `{target_name}`",
        f"- **Дата и время:** {datetime.now().isoformat(timespec='seconds')}",
        f"- **Причина остановки цикла:** {run_result.get('stop_reason', '')}",
        f"- **Шагов / токенов:** {run_result.get('steps', 0)} / {run_result.get('tokens', 0)}",
        "",
        "## 1. Обращение мастера смены",
        "",
        run_result.get("task", ""),
        "",
        "## 2. Итог и решение",
        "",
        decision_summary,
        "",
        "### Ответ помощника смены",
        "",
        run_result.get("answer", ""),
        "",
        "## 3. Факты из инструментов и источников",
        "",
        facts_block,
        "",
        "## 4. Подтверждение человека (Human-in-the-loop)",
        "",
        conf_block,
        "",
    ]
    (out_dir / "shift_sheet.md").write_text("\n".join(shift_lines), encoding="utf-8")

    (out_dir / "trace.json").write_text(
        json.dumps(run_result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    trace_md_lines = [
        "# Трасса выполнения агента",
        "",
        f"- **Задача:** {run_result.get('task', '')}",
        f"- **Остановка:** {run_result.get('stop_reason', '')}",
        f"- **Всего шагов:** {run_result.get('steps', 0)}",
        f"- **Всего токенов:** {run_result.get('tokens', 0)}",
        "",
    ]
    for step in run_result.get("trace", []):
        trace_md_lines.append(f"## Шаг {step['step']}")
        if step.get("thought"):
            trace_md_lines.append(f"- **Мысль модели:** {step['thought']}")
        for call in step.get("calls", []):
            args_str = json.dumps(call.get("args", {}), ensure_ascii=False)
            res_str = json.dumps(call.get("result", {}), ensure_ascii=False)
            trace_md_lines.append(f"- **Инструмент:** `{call['tool']}({args_str})`")
            if "confirmed" in call:
                status = "подтверждено" if call["confirmed"] else "отклонено"
                trace_md_lines.append(f"  - **Подтверждение человека:** {status}")
            trace_md_lines.append(f"  - **Результат:** `{res_str}`")
        trace_md_lines.append("")

    (out_dir / "trace.md").write_text("\n".join(trace_md_lines), encoding="utf-8")
    return out_dir
