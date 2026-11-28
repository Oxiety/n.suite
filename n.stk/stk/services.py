"""Службы systemd: список, старт/стоп/рестарт, автозапуск, статус, журналы."""
from __future__ import annotations

import subprocess
from typing import Any, Dict, List

from . import core
from nui import term as ui
from .core import run
from nui.term import Act, C, Col, Term, confirm, dot, list_view, message, pager, spinner, st

PROTECTED = {"ssh", "sshd", "ssh.socket", "dbus", "systemd-networkd", "systemd-resolved", "NetworkManager",
             "networking", "systemd-logind"}


def _norm(name: str) -> str:
    return name[:-8] if name.endswith(".service") else name


def show(units: List[str]) -> List[Dict[str, Any]]:
    if not units:
        return []
    r = run(["systemctl", "show", "-p", "Id,ActiveState,SubState,UnitFileState,Description,LoadState",
             *[u if "." in u else u + ".service" for u in units]], timeout=15)
    rows: List[Dict[str, Any]] = []
    for block in r.out.strip().split("\n\n"):
        d: Dict[str, str] = {}
        for ln in block.splitlines():
            if "=" in ln:
                k, v = ln.split("=", 1)
                d[k] = v
        if not d.get("Id"):
            continue
        name = _norm(d["Id"])
        state = d.get("ActiveState", "unknown")
        if d.get("LoadState") == "not-found":
            state = "not-found"
        rows.append({"id": name, "name": name, "state": state, "sub": d.get("SubState", ""),
                     "boot": d.get("UnitFileState", "") or "—", "desc": d.get("Description", "")})
    return rows


def all_service_names() -> List[str]:
    r = run(["systemctl", "list-unit-files", "--type=service", "--no-legend", "--plain"], timeout=10)
    return [_norm(ln.split()[0]) for ln in r.out.splitlines() if ln.split() and not ln.split()[0].endswith("@.service")]


def run_view(term: Term) -> None:
    state = {"all": False}

    def load() -> List[Dict[str, Any]]:
        names = all_service_names() if state["all"] else list(core.load_config()["services"])
        rows = show(names)
        if not state["all"]:
            order = {n: i for i, n in enumerate(names)}
            rows.sort(key=lambda r: order.get(r["name"], 99))
        else:
            rows.sort(key=lambda r: (r["state"] != "active", r["name"]))
        return rows

    def act(verb: str, title: str):
        def fn(term: Term, row):
            name = row["name"]
            if name in PROTECTED and verb in ("stop", "disable"):
                message(term, "Защита от самоотключения", [
                    f"Служба «{name}» нужна для доступа к серверу.", "STK не останавливает и не отключает её —",
                    "иначе можно остаться без SSH."], "warn")
                return ("warn", "Операция запрещена защитой.")
            if verb in ("stop", "restart", "disable") and not confirm(
                    term, [f"{title} службу «{name}»?"], title, danger=(verb != "restart"), yes=title, no="Отмена"):
                return ("info", "Отменено.")
            if name in ("ssh", "sshd") and verb == "restart":
                t = run(["sshd", "-t"], timeout=10)
                if not t.ok:
                    message(term, "Конфиг SSH с ошибкой", t.text.splitlines()[:10], "err")
                    return ("err", "sshd -t не прошёл — перезапуск отменён.")
            r = spinner(term, f"{title}: {name}…", lambda: run(["systemctl", verb, name], timeout=60))
            core.audit(f"systemctl {verb} {name}", "ok" if r.ok else r.text)
            if not r.ok:
                message(term, "Ошибка", (r.text or "systemctl вернул ошибку").splitlines()[:12], "err")
                return ("err", f"Не удалось: {name}")
            return ("ok", f"{name}: готово.")
        return fn

    def status(term: Term, row):
        r = run(["systemctl", "status", row["name"], "--no-pager", "-l", "-n", "30"], timeout=15)
        pager(term, f"Статус · {row['name']}", (r.out or r.err).splitlines())

    def logs(term: Term, row):
        name = row["name"]

        def get() -> List[str]:
            return run(["journalctl", "-u", name, "-n", "300", "--no-pager", "-o", "short-iso"], timeout=15).out.splitlines()

        def follow():
            with term.suspended(wait=False):
                print(st(f"Слежу за журналом {name}  (Ctrl+C — вернуться)\n", C.acc))
                try:
                    subprocess.call(["journalctl", "-fu", name, "-n", "30", "--no-pager"])
                except KeyboardInterrupt:
                    pass
            return None

        pager(term, f"Журнал · {name}", get() or ["(пусто)"], extra={"f": ("следить онлайн", follow)}, start_bottom=True)

    def toggle_all(term: Term, row):
        state["all"] = not state["all"]
        return ("info", "Показаны ВСЕ службы." if state["all"] else "Показаны только отслеживаемые службы.")

    cols = [
        Col("", lambda r: ui.G["dot"] if r["state"] == "active" else ui.G["ring"], 2,
            color=lambda r: C.ok if r["state"] == "active" else C.bad if r["state"] == "failed" else C.dim),
        Col("Служба", "name", 24),
        Col("Состояние", lambda r: {"active": "работает", "inactive": "остановлена", "failed": "ОШИБКА",
                                    "not-found": "нет в системе"}.get(r["state"], r["state"]) + (f" ({r['sub']})" if r["sub"] and r["state"] == "active" else ""), 22,
            color=lambda r: C.ok if r["state"] == "active" else C.bad if r["state"] == "failed" else C.dim),
        Col("Автозапуск", lambda r: {"enabled": "включён", "disabled": "выключен", "static": "—", "masked": "заблокирован"}.get(r["boot"], r["boot"]), 13),
        Col("Описание", "desc", 0, color=lambda r: C.dim),
    ]
    acts = [
        Act("s", "Старт", act("start", "Запустить")), Act("t", "Стоп", act("stop", "Остановить")),
        Act("r", "Рестарт", act("restart", "Перезапустить")),
        Act("e", "Автозапуск вкл", act("enable", "Включить автозапуск"), hint=False),
        Act("d", "Автозапуск выкл", act("disable", "Выключить автозапуск"), hint=False),
        Act("i", "Статус", status), Act("l", "Журнал", logs),
        Act("a", "Все/мои", toggle_all, needs_row=False),
    ]
    def card(r):
        lab = {"active": "работает", "inactive": "остановлена", "failed": "ОШИБКА", "not-found": "нет в системе"}.get(r["state"], r["state"])
        boot = {"enabled": "автозапуск вкл", "disabled": "автозапуск выкл"}.get(r["boot"], "")
        col = C.ok if r["state"] == "active" else C.bad if r["state"] == "failed" else C.dim
        return f"{ui.G['dot'] if r['state'] == 'active' else ui.G['ring']} {r['name']}  {lab}", f"{boot} · {r['desc']}".strip(" ·"), col

    list_view(term, "Службы", cols, load, acts, refresh=5.0, on_enter=status, sel_hint="статус",
              empty="Нет данных о службах.", card=card)


def plain() -> None:
    rows = show(list(core.load_config()["services"]))
    print(f"{'СЛУЖБА':<20}{'СОСТОЯНИЕ':<16}АВТОЗАПУСК")
    for r in rows:
        print(f"{r['name']:<20}{r['state']:<16}{r['boot']}")
    f = run(["systemctl", "--failed", "--no-pager", "--no-legend"], timeout=8).out.strip()
    print("\nУпавшие службы: " + (f if f else "нет"))
