"""Журналы: systemd, nginx, ssh, ошибки."""
from __future__ import annotations

import subprocess
from typing import Callable, List, Tuple

from . import core
from nui import term as ui
from .core import P, run
from .nginx.tui import tail_lines
from nui.term import C, Term, menu, pager, st

# (ключ, название, описание, функция чтения, команда слежения)
def _journal(unit: str) -> Callable[[], List[str]]:
    return lambda: run(["journalctl", "-u", unit, "-n", "300", "--no-pager", "-o", "short-iso"], timeout=15).out.splitlines()


def sources() -> List[Tuple[str, str, str, Callable[[], List[str]], List[str]]]:
    cfg = core.load_config()
    items = []
    for i, unit in enumerate(cfg["services"]):
        items.append((str(i + 1), f"Служба {unit}", f"journalctl -u {unit}", _journal(unit),
                      ["journalctl", "-fu", unit, "-n", "30", "--no-pager"]))
    items += [
        ("n", "Nginx · ошибки", "/var/log/nginx/error.log",
         lambda: tail_lines(P("/var/log/nginx/error.log"), 300), ["tail", "-n", "30", "-F", P("/var/log/nginx/error.log")]),
        ("a", "Nginx · доступ", "/var/log/nginx/access.log",
         lambda: tail_lines(P("/var/log/nginx/access.log"), 300), ["tail", "-n", "30", "-F", P("/var/log/nginx/access.log")]),
        ("e", "Системные ошибки", "journalctl -p err",
         lambda: run(["journalctl", "-p", "err", "-n", "200", "--no-pager", "-o", "short-iso"], timeout=15).out.splitlines(),
         ["journalctl", "-fp", "err", "-n", "30", "--no-pager"]),
        ("t", "STK · журнал изменений", "кто и что менял через STK",
         lambda: tail_lines(core.LOG_DIR + "/audit.log", 300), ["tail", "-n", "30", "-F", core.LOG_DIR + "/audit.log"]),
    ]
    return items


def colorize(lines: List[str]) -> List[str]:
    out = []
    for ln in lines:
        low = ln.lower()
        if any(w in low for w in ("error", "fail", "crit", "emerg", "fatal", "ошибк")):
            out.append(st(ln, C.bad))
        elif any(w in low for w in ("warn", "deprecat")):
            out.append(st(ln, C.warn))
        else:
            out.append(ln)
    return out


def run_view(term: Term) -> None:
    srcs = sources()
    with term.section("Журналы"):
        while True:
            items = [(k, label, desc) for k, label, desc, _f, _c in srcs]
            r = menu(term, "Какой журнал открыть?", items, width=78, keys=True)
            if r is None:
                return
            src = next(s for s in srcs if s[0] == r)

            def follow(cmd=src[4]):
                with term.suspended(wait=False):
                    print(st("Слежу онлайн (Ctrl+C — вернуться)\n", C.acc))
                    try:
                        subprocess.call(cmd)
                    except KeyboardInterrupt:
                        pass
                return None

            lines = ui.spinner(term, "Читаю журнал…", src[3]) or ["(журнал пуст или недоступен)"]
            pager(term, src[1], colorize(lines), extra={"f": ("следить онлайн", follow)}, start_bottom=True)
