"""MCP-сервер корпоративных систем ПромТеха для финального проекта (Модуль 8).

Предоставляет контролируемый доступ через протокол MCP (stdio):
  - list_equipment()                  — список зарегистрированного оборудования;
  - get_equipment_status(id)          — оперативный статус из системы учёта;
  - create_ticket(..., role="viewer") — создание заявки (только для engineer/admin).

Все обращения валидируются по реестру оборудования и фиксируются в audit_log.jsonl.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from mcp.server.mcpserver import MCPServer

BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
REGISTRY_PATH = DATA_DIR / "equipment_registry.json"
STATUS_PATH = DATA_DIR / "equipment_status.json"
TICKETS_PATH = DATA_DIR / "tickets.jsonl"
AUDIT_LOG_PATH = DATA_DIR / "audit_log.jsonl"

ALLOWED_ROLES = {"engineer", "admin"}
PRIORITY_MAP = {
    "низкий": "низкий",
    "low": "низкий",
    "средний": "средний",
    "medium": "средний",
    "высокий": "высокий",
    "high": "высокий",
    "критичный": "критичный",
    "критический": "критичный",
    "critical": "критичный",
}

_LAT_TO_CYR = str.maketrans("ABCEHKMOPTXY", "АВСЕНКМОРТХУ")


def _norm(equipment_id: str) -> str:
    """Нормализует код оборудования: убирает пробелы, переводит двойники в кириллицу."""
    return str(equipment_id).strip().translate(_LAT_TO_CYR).upper()


def _load_registry() -> dict[str, dict]:
    """Читает реестр допустимых кодов оборудования {norm_id: record}."""
    data = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    return {_norm(rec["id"]): rec for rec in data["equipment"]}


def _load_statuses() -> tuple[str, dict[str, dict]]:
    """Читает оперативные статусы из equipment_status.json."""
    data = json.loads(STATUS_PATH.read_text(encoding="utf-8"))
    updated_at = data.get("updated_at", "")
    statuses = {_norm(rec["id"]): rec for rec in data.get("equipment", [])}
    return updated_at, statuses


def _log_action(action: str, params: dict, result: dict) -> None:
    """Записывает каждый вызов MCP-инструмента в data/audit_log.jsonl."""
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "action": action,
        "params": params,
        "ok": bool(result.get("ok")),
    }
    if not entry["ok"] and result.get("error"):
        entry["error"] = result["error"]
    AUDIT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(AUDIT_LOG_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


app = MCPServer("promtech-shift-mcp")


@app.resource("equipment://registry")
def equipment_registry_resource() -> str:
    """Реестр оборудования ПромТеха."""
    return REGISTRY_PATH.read_text(encoding="utf-8")


@app.tool()
def list_equipment() -> dict:
    """Возвращает полный список оборудования из корпоративного реестра ПромТеха."""
    registry = _load_registry()
    items = [{"id": rec["id"], "name": rec["name"]} for rec in registry.values()]
    result = {"ok": True, "equipment": items}
    _log_action("list_equipment", {}, result)
    return result


@app.tool()
def get_equipment_status(equipment_id: str) -> dict:
    """Возвращает оперативный статус и сведения об оборудовании из системы учёта."""
    params = {"equipment_id": equipment_id}
    norm_id = _norm(equipment_id)
    registry = _load_registry()
    reg_rec = registry.get(norm_id)

    if reg_rec is None:
        result = {
            "ok": False,
            "error": f"Оборудование '{equipment_id}' в реестре ПромТеха не найдено",
        }
        _log_action("get_equipment_status", params, result)
        return result

    updated_at, statuses = _load_statuses()
    st = statuses.get(norm_id, {})
    result = {
        "ok": True,
        "equipment_id": reg_rec["id"],
        "name": reg_rec["name"],
        "status": st.get("status", "нет данных"),
        "location": st.get("location", "не указано"),
        "last_service": st.get("last_service", "не указано"),
        "note": st.get("note", ""),
        "conflict_with_docs": st.get("conflict_with_docs", ""),
        "updated_at": updated_at,
        "source": "MCP:get_equipment_status (equipment_status.json)",
    }
    _log_action("get_equipment_status", params, result)
    return result


@app.tool()
def create_ticket(
    equipment_id: str,
    problem: str,
    priority: str,
    reason: str,
    role: str = "viewer",
) -> dict:
    """Регистрирует заявку на техническое обслуживание в системе учёта."""
    params = {
        "equipment_id": equipment_id,
        "priority": priority,
        "role": role,
    }
    if role not in ALLOWED_ROLES:
        result = {
            "ok": False,
            "error": f"Роль '{role}' не имеет прав на создание заявок",
        }
        _log_action("create_ticket", params, result)
        return result

    norm_id = _norm(equipment_id)
    registry = _load_registry()
    reg_rec = registry.get(norm_id)
    if reg_rec is None:
        result = {
            "ok": False,
            "error": f"Оборудование '{equipment_id}' не найдено в реестре. Заявка не создана",
        }
        _log_action("create_ticket", params, result)
        return result

    norm_priority = PRIORITY_MAP.get(str(priority).strip().lower())
    if norm_priority is None:
        result = {
            "ok": False,
            "error": (
                f"Недопустимый приоритет '{priority}'. "
                "Ожидается: низкий, средний, высокий или критичный"
            ),
        }
        _log_action("create_ticket", params, result)
        return result

    if not str(problem).strip() or not str(reason).strip():
        result = {
            "ok": False,
            "error": "Поля problem и reason не могут быть пустыми",
        }
        _log_action("create_ticket", params, result)
        return result

    count = 0
    if TICKETS_PATH.exists():
        with open(TICKETS_PATH, encoding="utf-8") as f:
            count = sum(1 for line in f if line.strip())

    ticket = {
        "ticket_id": f"TKT-2026-{count + 1:03d}",
        "equipment_id": reg_rec["id"],
        "equipment_name": reg_rec["name"],
        "problem": str(problem).strip(),
        "priority": norm_priority,
        "reason": str(reason).strip(),
        "created_by_role": role,
        "status": "created",
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    TICKETS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(TICKETS_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(ticket, ensure_ascii=False) + "\n")

    result = {
        "ok": True,
        "ticket": ticket,
        "source": "MCP:create_ticket (tickets.jsonl)",
    }
    _log_action("create_ticket", params, result)
    return result


if __name__ == "__main__":
    app.run(transport="stdio")
