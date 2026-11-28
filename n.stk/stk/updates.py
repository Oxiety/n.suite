"""Обновления: Ubuntu (apt) и прикладные обновлялки из config.json. Перезагрузку STK не выполняет."""
from __future__ import annotations

import os
import subprocess
from typing import List, Optional

from . import core, sysinfo as S
from nui import term as ui
from .core import run
from nui.term import C, Term, confirm, menu, message, pager, spinner, st


def pending() -> List[str]:
    r = run(["apt", "list", "--upgradable"], timeout=60)
    return [ln.split("/")[0] + "  " + ln.split(" ", 1)[1] for ln in r.out.splitlines() if "/" in ln and "[" in ln]


def run_view(term: Term) -> None:
    cfg = core.load_config()
    with term.section("Обновления"):
        while True:
            reb = S.reboot_required()
            items = [("c", "Проверить обновления Ubuntu", "apt update + список доступных"),
                     ("u", "Установить обновления Ubuntu", "apt upgrade с подтверждением")]
            for k, (key, v) in enumerate(cfg.get("app_updaters", {}).items()):
                items.append((str(k + 1), f"Обновить: {v.get('title', key)}", v["command"]))
            sub = []
            if reb:
                sub = [st(f"{ui.G['warn']} Системе требуется перезагрузка (после прошлых обновлений).", C.warn, bold=True)]
            r = menu(term, "Обновления", items, subtitle=sub, width=84)
            if r is None:
                return
            if r == "c":
                res = spinner(term, "apt update…", lambda: run(["apt-get", "update"], timeout=300))
                if not res.ok:
                    message(term, "apt update", res.text.splitlines()[-12:], "err")
                    continue
                lst = spinner(term, "Считаю доступные обновления…", pending)
                pager(term, f"Доступно обновлений: {len(lst)}", lst or [st("Всё свежее — обновлять нечего.", C.ok)])
            elif r == "u":
                if not confirm(term, ["Будет выполнено: apt update и apt upgrade.",
                                      "Пакеты обновятся; автоматической перезагрузки НЕ будет."],
                               "Обновление Ubuntu", yes="Начать", no="Отмена", default_yes=True):
                    continue
                with term.suspended(wait=True):
                    print(st("apt update && apt upgrade\n", C.acc))
                    subprocess.call(["apt-get", "update"])
                    rc = subprocess.call(["apt-get", "upgrade"])
                    core.audit("apt upgrade", f"rc={rc}")
                    print()
                    if S.reboot_required():
                        print(st("ВНИМАНИЕ: системе требуется перезагрузка. Она НЕ выполнялась.", C.warn, bold=True))
                        print(core.read_text(core.P("/var/run/reboot-required.pkgs")))
                    else:
                        print(st("Файл необходимости перезагрузки не обнаружен.", C.ok))
            elif r.isdigit():
                key, v = list(cfg.get("app_updaters", {}).items())[int(r) - 1]
                cmd = v["command"]
                if not os.access(core.P(cmd), os.X_OK):
                    message(term, "Не найдено", [f"Не найден исполняемый файл: {cmd}"], "err")
                    continue
                if not confirm(term, [f"Будет запущен существующий сценарий обновления: {cmd}"], "Обновление", yes="Запустить", no="Отмена"):
                    continue
                with term.suspended(wait=True):
                    rc = subprocess.call([core.P(cmd)])
                    core.audit("app update " + key, f"rc={rc}")
                    print(st(f"\nЗавершено с кодом {rc}.", C.ok if rc == 0 else C.bad))
