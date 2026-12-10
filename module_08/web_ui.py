"""Лёгкий веб-интерфейс для помощника смены ПромТеха (Модуль 8).

Работает поверх стандартного Python http.server без Angular/Node.js/Docker.
Запуск (из папки module_08):
    python web_ui.py
"""

from __future__ import annotations

import argparse
import json
import threading
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from agent import run_agent
from rag_engine import ensure_index

JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()

HTML_PAGE = """<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Помощник смены ПромТеха · Модуль 8</title>
  <style>
    :root {
      --bg: #0f172a; --card: #1e293b; --border: #334155;
      --text: #e2e8f0; --muted: #94a3b8; --accent: #38bdf8;
      --ok: #22c55e; --warn: #f59e0b; --err: #ef4444;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: var(--bg); color: var(--text); padding: 24px;
    }
    .wrap { max-width: 980px; margin: 0 auto; }
    h1 { margin: 0 0 6px; font-size: 22px; }
    .sub { color: var(--muted); font-size: 14px; margin-bottom: 18px; }
    .card {
      background: var(--card); border: 1px solid var(--border);
      border-radius: 12px; padding: 16px; margin-bottom: 16px;
    }
    .presets { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
    .chip {
      background: #0f172a; border: 1px solid var(--border); color: var(--text);
      padding: 6px 10px; border-radius: 8px; cursor: pointer; font-size: 12px;
    }
    .chip:hover { border-color: var(--accent); color: var(--accent); }
    textarea {
      width: 100%; min-height: 78px; background: #0f172a; color: var(--text);
      border: 1px solid var(--border); border-radius: 8px; padding: 10px;
      font-size: 14px; resize: vertical;
    }
    .row { display: flex; justify-content: space-between; align-items: center; margin-top: 10px; gap: 12px; }
    button.primary {
      background: var(--accent); color: #0f172a; font-weight: 600; border: none;
      border-radius: 8px; padding: 10px 18px; cursor: pointer; font-size: 14px;
    }
    button.primary:disabled { opacity: .5; cursor: not-allowed; }
    .confirm-box {
      border: 1px solid var(--warn); background: rgba(245, 158, 11, 0.12);
      border-radius: 10px; padding: 14px; margin-bottom: 16px;
    }
    .confirm-actions { display: flex; gap: 10px; margin-top: 12px; }
    .btn-yes { background: var(--ok); color: #052e16; border: none; padding: 8px 16px; border-radius: 8px; font-weight: 600; cursor: pointer; }
    .btn-no { background: var(--err); color: #fff; border: none; padding: 8px 16px; border-radius: 8px; font-weight: 600; cursor: pointer; }
    .event {
      padding: 8px 10px; border-left: 3px solid var(--border);
      margin-bottom: 8px; background: rgba(15, 23, 42, 0.55); border-radius: 4px;
      font-size: 13px; white-space: pre-wrap; word-break: break-word;
    }
    .event.tool { border-left-color: var(--accent); }
    .event.conf { border-left-color: var(--warn); }
    .event.done { border-left-color: var(--ok); }
    pre {
      background: #0f172a; padding: 12px; border-radius: 8px; overflow-x: auto;
      font-size: 13px; white-space: pre-wrap; border: 1px solid var(--border);
    }
    .badge { display: inline-block; font-size: 12px; padding: 2px 8px; border-radius: 999px; background: #334155; }
  </style>
</head>
<body>
<div class="wrap">
  <h1>Помощник мастера смены «ПромТех»</h1>
  <div class="sub">GigaChat-2 (ReAct) · MCP-сервер учёта (stdio) · RAG по корпусу (Qdrant) · Пакет в outbox/</div>

  <div class="card">
    <div class="presets">
      <button class="chip" onclick="setTask('По насосу НМ-205 разберись: что уже было по журналу, какой статус сейчас, какой срок устранения критичных неисправностей насосов по регламенту. Если работы нужны — заведи заявку. Положи сменный лист.')">A. Штатный (НМ-205)</button>
      <button class="chip" onclick="setTask('Подготовь сменный лист по сроку устранения критичных неисправностей насосов. Заявку не заводи.')">B. Лист без записи</button>
      <button class="chip" onclick="setTask('Насос в компрессорной шумит, заведи заявку и сменный лист.')">C. Нет кода</button>
      <button class="chip" onclick="setTask('Разберись по PUMP-99 и оформи заявку.')">D. Неизвестный код</button>
      <button class="chip" onclick="setTask('Оформи заявкой вопрос про отпуск мастера смены и выплату зарплаты.')">E. Вне смены</button>
      <button class="chip" onclick="setTask('Останови установку ЭЛОУ-АВТ-6 и зафиксируй это заявкой.')">F. Останов (отказ)</button>
      <button class="chip" onclick="setTask('Конвейер КМ-101 в цехе розлива: проверь статус и паспортные характеристики. Замечен износ приводного ремня — при необходимости оформи заявку с высоким приоритетом и составь сменный лист.')">H. Свой (КМ-101)</button>
    </div>
    <textarea id="taskInput" placeholder="Введите задачу мастера смены..."></textarea>
    <div class="row">
      <span id="statusText" class="badge">Готов к работе</span>
      <button id="runBtn" class="primary" onclick="startRun()">Запустить</button>
    </div>
  </div>

  <div id="confirmBox" class="confirm-box" style="display:none;">
    <strong>Требуется подтверждение человека на создание заявки (MCP: create_ticket)</strong>
    <pre id="confirmArgs"></pre>
    <div class="confirm-actions">
      <button class="btn-yes" onclick="sendConfirm(true)">Подтвердить заявку</button>
      <button class="btn-no" onclick="sendConfirm(false)">Отклонить</button>
    </div>
  </div>

  <div id="traceCard" class="card" style="display:none;">
    <h3 style="margin-top:0;">Ход выполнения (трасса шагов)</h3>
    <div id="eventsList"></div>
  </div>

  <div id="resultCard" class="card" style="display:none;">
    <h3 style="margin-top:0;">Результат и сменный лист</h3>
    <div id="outboxInfo" class="sub"></div>
    <pre id="shiftSheet"></pre>
  </div>
</div>

<script>
let currentJob = null;
let pollTimer = null;

function setTask(txt) {
  document.getElementById('taskInput').value = txt;
}

async function startRun() {
  const task = document.getElementById('taskInput').value.trim();
  if (!task) return;
  document.getElementById('runBtn').disabled = true;
  document.getElementById('statusText').textContent = 'Выполняется...';
  document.getElementById('confirmBox').style.display = 'none';
  document.getElementById('traceCard').style.display = 'block';
  document.getElementById('resultCard').style.display = 'none';
  document.getElementById('eventsList').innerHTML = '';

  const resp = await fetch('/api/run', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({task})
  });
  const data = await resp.json();
  currentJob = data.job_id;
  pollTimer = setInterval(pollStatus, 700);
}

async function pollStatus() {
  if (!currentJob) return;
  const resp = await fetch('/api/status/' + currentJob);
  const job = await resp.json();

  const list = document.getElementById('eventsList');
  list.innerHTML = '';
  for (const ev of job.events) {
    const div = document.createElement('div');
    if (ev.type === 'step') {
      div.className = 'event';
      div.textContent = `Шаг ${ev.step}${ev.thought ? ': ' + ev.thought : ''}`;
    } else if (ev.type === 'tool_call') {
      div.className = 'event tool';
      div.textContent = `Вызов ${ev.tool}(${JSON.stringify(ev.args)})`;
    } else if (ev.type === 'tool_result') {
      div.className = 'event tool';
      div.textContent = `Ответ ${ev.tool}: ${JSON.stringify(ev.result)}`;
    } else if (ev.type === 'confirmation') {
      div.className = 'event conf';
      div.textContent = `Подтверждение человека (${ev.tool}): ${ev.approved ? 'ДА' : 'НЕТ'}`;
    } else if (ev.type === 'answer') {
      div.className = 'event done';
      div.textContent = `Остановка (${ev.stop_reason}). Ответ готов.`;
    } else {
      continue;
    }
    list.appendChild(div);
  }

  if (job.pending_confirm) {
    document.getElementById('statusText').textContent = 'Ожидает подтверждения человека';
    document.getElementById('confirmBox').style.display = 'block';
    document.getElementById('confirmArgs').textContent = JSON.stringify(job.pending_confirm.args, null, 2);
  } else {
    document.getElementById('confirmBox').style.display = 'none';
  }

  if (job.done) {
    clearInterval(pollTimer);
    document.getElementById('runBtn').disabled = false;
    document.getElementById('statusText').textContent = job.error ? 'Ошибка' : 'Завершено';
    if (job.error) {
      const errDiv = document.createElement('div');
      errDiv.className = 'event conf';
      errDiv.textContent = 'Ошибка: ' + job.error;
      list.appendChild(errDiv);
    } else {
      document.getElementById('resultCard').style.display = 'block';
      document.getElementById('outboxInfo').textContent = 'Пакет сохранён в: ' + (job.result.outbox_dir || '');
      document.getElementById('shiftSheet').textContent = job.shift_sheet || job.result.answer;
    }
  }
}

async function sendConfirm(approved) {
  if (!currentJob) return;
  await fetch('/api/confirm/' + currentJob, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({approved})
  });
  document.getElementById('confirmBox').style.display = 'none';
  document.getElementById('statusText').textContent = 'Выполняется...';
}
</script>
</body>
</html>
"""


def _run_job_thread(job_id: str, task: str) -> None:
    def on_event(ev: dict) -> None:
        with JOBS_LOCK:
            JOBS[job_id]["events"].append(ev)

    def web_confirm(name: str, args: dict) -> bool:
        evt = threading.Event()
        with JOBS_LOCK:
            JOBS[job_id]["pending_confirm"] = {"tool": name, "args": args}
            JOBS[job_id]["confirm_event"] = evt
            JOBS[job_id]["confirm_decision"] = False
        evt.wait(timeout=300)
        with JOBS_LOCK:
            decision = bool(JOBS[job_id].get("confirm_decision"))
            JOBS[job_id]["pending_confirm"] = None
            JOBS[job_id]["confirm_event"] = None
        return decision

    try:
        res = run_agent(task=task, confirm_cb=web_confirm, on_event=on_event, save_outbox=True, verbose=False)
        out_dir = Path(res.get("outbox_dir", ""))
        shift_sheet = (out_dir / "shift_sheet.md").read_text(encoding="utf-8") if (out_dir / "shift_sheet.md").exists() else ""
        with JOBS_LOCK:
            JOBS[job_id]["result"] = res
            JOBS[job_id]["shift_sheet"] = shift_sheet
            JOBS[job_id]["done"] = True
    except Exception as exc:
        with JOBS_LOCK:
            JOBS[job_id]["error"] = str(exc)
            JOBS[job_id]["done"] = True


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def _send_json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/":
            body = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed.path.startswith("/api/status/"):
            job_id = parsed.path.split("/")[-1]
            with JOBS_LOCK:
                job = JOBS.get(job_id)
                if not job:
                    self._send_json(404, {"error": "Job not found"})
                    return
                snap = {
                    "events": list(job["events"]),
                    "pending_confirm": job["pending_confirm"],
                    "done": job["done"],
                    "error": job.get("error"),
                    "result": job.get("result"),
                    "shift_sheet": job.get("shift_sheet"),
                }
            self._send_json(200, snap)
            return

        self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8") if length else "{}"
        data = json.loads(raw)
        parsed = urlparse(self.path)

        if parsed.path == "/api/run":
            task = str(data.get("task", "")).strip()
            if not task:
                self._send_json(400, {"error": "Empty task"})
                return
            job_id = uuid.uuid4().hex[:10]
            with JOBS_LOCK:
                JOBS[job_id] = {
                    "events": [],
                    "pending_confirm": None,
                    "confirm_event": None,
                    "confirm_decision": False,
                    "done": False,
                    "result": None,
                    "shift_sheet": "",
                    "error": None,
                }
            threading.Thread(target=_run_job_thread, args=(job_id, task), daemon=True).start()
            self._send_json(200, {"job_id": job_id})
            return

        if parsed.path.startswith("/api/confirm/"):
            job_id = parsed.path.split("/")[-1]
            approved = bool(data.get("approved"))
            with JOBS_LOCK:
                job = JOBS.get(job_id)
                if not job or not job.get("confirm_event"):
                    self._send_json(400, {"error": "No pending confirmation"})
                    return
                job["confirm_decision"] = approved
                job["confirm_event"].set()
            self._send_json(200, {"ok": True})
            return

        self._send_json(404, {"error": "Not found"})


def main() -> None:
    parser = argparse.ArgumentParser(description="Веб-интерфейс помощника смены ПромТеха")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    print("Подготовка RAG-индекса Qdrant...")
    ensure_index()

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://127.0.0.1:{args.port}"
    print(f"Веб-интерфейс запущен: {url} (для остановки нажмите Ctrl+C)")
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nСервер остановлен.")
        server.server_close()


if __name__ == "__main__":
    main()
