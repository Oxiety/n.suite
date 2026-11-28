"""Docker: контейнеры и compose-проекты."""
from __future__ import annotations

import json
import subprocess
from typing import Any, Dict, List

from . import core
from nui import term as ui
from .core import run
from nui.term import Act, C, Col, Term, confirm, list_view, message, pager, spinner, st


def containers() -> List[Dict[str, Any]]:
    r = run(["docker", "ps", "-a", "--format", "{{json .}}"], timeout=15)
    rows = []
    for ln in r.out.splitlines():
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        rows.append({"id": d.get("ID", ""), "name": d.get("Names", ""), "image": d.get("Image", ""),
                     "state": d.get("State", ""), "status": d.get("Status", ""), "ports": d.get("Ports", "")})
    rows.sort(key=lambda r: (r["state"] != "running", r["name"]))
    return rows


def compose_projects() -> List[str]:
    out = []
    for base in ("/opt", "/srv"):
        p = core.P(base)
        r = run(["find", p, "-maxdepth", "4", "(", "-name", "compose.yml", "-o", "-name", "compose.yaml", "-o", "-name",
                 "docker-compose.yml", "-o", "-name", "docker-compose.yaml", ")", "-print"], timeout=15)
        out += r.out.split()
    return sorted(out)


def run_view(term: Term) -> None:
    if not core.have("docker"):
        message(term, "Docker не найден", ["На этом сервере Docker не установлен."], "warn")
        return

    def act(verb: str, title: str, danger: bool = False):
        def fn(term: Term, row):
            if verb != "start" and not confirm(term, [f"{title}: {row['name']}?"], title, danger=danger, yes=title, no="Отмена"):
                return ("info", "Отменено.")
            r = spinner(term, f"{title}…", lambda: run(["docker", verb, row["name"]], timeout=90))
            core.audit(f"docker {verb} {row['name']}", "ok" if r.ok else r.text)
            if not r.ok:
                message(term, "Ошибка Docker", r.text.splitlines()[:10], "err")
                return ("err", "Не удалось.")
            return ("ok", f"{row['name']}: готово.")
        return fn

    def logs(term: Term, row):
        def get() -> List[str]:
            r = run(["docker", "logs", "--tail", "300", row["name"]], timeout=20)
            return (r.out + r.err).splitlines()

        def follow():
            with term.suspended(wait=False):
                print(st("Слежу за логами контейнера (Ctrl+C — вернуться)\n", C.acc))
                try:
                    subprocess.call(["docker", "logs", "-f", "--tail", "30", row["name"]])
                except KeyboardInterrupt:
                    pass
            return None
        pager(term, f"Логи · {row['name']}", get() or ["(пусто)"], extra={"f": ("следить онлайн", follow)}, start_bottom=True)

    def compose(term: Term, row):
        pager(term, "Compose-проекты", [st(p, C.acc) for p in compose_projects()] or ["Не найдено в /opt и /srv."])

    cols = [
        Col("", lambda r: ui.G["dot"] if r["state"] == "running" else ui.G["ring"], 2,
            color=lambda r: C.ok if r["state"] == "running" else C.dim),
        Col("Контейнер", "name", 24),
        Col("Образ", "image", 28, color=lambda r: C.dim),
        Col("Состояние", "status", 24, color=lambda r: C.ok if r["state"] == "running" else C.dim),
        Col("Порты", "ports", 0, color=lambda r: C.acc),
    ]
    acts = [Act("s", "Старт", act("start", "Запустить")), Act("t", "Стоп", act("stop", "Остановить")),
            Act("r", "Рестарт", act("restart", "Перезапустить")), Act("l", "Логи", logs),
            Act("c", "Compose", compose, needs_row=False)]
    def card(r):
        return (f"{ui.G['dot'] if r['state'] == 'running' else ui.G['ring']} {r['name']}  {r['status']}",
                f"{r['image']} {r['ports']}".strip(), C.ok if r["state"] == "running" else C.dim)

    list_view(term, "Docker", cols, containers, acts, refresh=5.0, on_enter=logs, sel_hint="логи", empty="Контейнеров нет.", card=card)
