"""Главное меню STK 2."""
from __future__ import annotations

import subprocess

from . import __version__, core, dash
from nui import term as ui
from . import backups, doctor, dockertool, firewall, logs, perms, people, ports, scripts, services, sshwiz, suiteview, updates, whatsup
from .nginx import tui as nginx_tui
from nui.term import C, G, Term, menu, message, st

MAIN = [
    ("w", "Что случилось?", "одна кнопка: понять, что не так с сервером"),
    ("1", "Панель состояния", "ресурсы, диски, службы — вживую"),
    ("2", "Сайты · dummy-nginx", "выкатить сайт, старт/стоп, порты, конфиги"),
    ("3", "Службы", "запуск, остановка, автозапуск, журналы"),
    ("4", "Порты", "кто что слушает и кто виден из интернета"),
    ("5", "Диски и проекты", "место и крупные каталоги"),
    ("6", "Журналы", "systemd, nginx, ошибки, онлайн-режим"),
    ("7", "Docker", "контейнеры и логи"),
    ("8", "Резервные копии", "создать, проверить, распаковать"),
    ("9", "Обновления", "Ubuntu и приложения"),
    ("p", "Права на папки", "дерево каталогов, права словами, выдать доступ"),
    ("u", "Пользователи и группы", "завести пользователя, выдать группу"),
    ("k", "SSH-доступ", "ключ вместо пароля, права .ssh, защита входа"),
    ("f", "Файрвол", "ufw: открыть/закрыть порты, защита SSH"),
    ("s", "Мои скрипты", "собственные команды внутри STK"),
    ("d", "Диагностика", "комплексная проверка сервера"),
    ("n", "n.suite", "программы набора: версии, службы, общий конфиг"),
    ("l", "VPS STK 1", "классическое меню (если установлено)"),
    ("m", "Вид экрана", "авто / мобильный / компьютер"),
    ("q", "Выход", ""),
]


def mode_items():
    out = []
    for v, lab, d in MAIN:
        if v == "m":
            lab = f"Вид: {ui.MODE_TITLES[ui.MODE]}"
        out.append((v, lab, d))
    return out


def cycle_mode() -> str:
    """авто → мобильный → компьютер → авто; сохраняется в config.json."""
    nxt = ui.MODES[(ui.MODES.index(ui.MODE) + 1) % len(ui.MODES)]
    ui.MODE = nxt
    try:
        cfg = core.load_config()
        cfg.setdefault("ui", {})["mode"] = nxt
        core.save_config(cfg)
    except OSError:
        pass
    return nxt


def run_legacy(term: Term) -> None:
    if not core.legacy_installed():
        message(term, "STK 1 не найден", ["Каталог /opt/vps-toolkit не найден.",
                                          "STK 2 работает самостоятельно и не требует первой версии."], "info")
        return
    with term.suspended(wait=False):
        try:
            subprocess.call([core.LEGACY_DIR + "/bin/vps"])
        except KeyboardInterrupt:
            pass


def run(term: Term) -> None:
    cfg_err = core.load_config().get("_error")
    status = ("warn", cfg_err) if cfg_err else None
    idx = 0
    while True:
        w, h = term.size()
        if ui.is_compact(w):
            banner = [ui.pad(ui.st("n. ", ui.C.acc, bold=True) + ui.st("VPS STK 2", ui.C.text, bold=True) +
                             ui.st(f"  v{__version__}", ui.C.dim), w, "c")] if h >= 20 else []
        else:
            banner = [""] + ui.logo_lines(w) + [""]
        r = menu(term, "Меню", mode_items(), selected=idx, banner=banner, width=90, status=status,
                 hints=[("↑↓", "выбор"), ("Enter", "открыть"), ("M", "вид"), ("Q", "выход")])
        status = None
        if r is None or r == "q":
            return
        idx = [m[0] for m in MAIN].index(r)
        try:
            if r == "m":
                status = ("ok", f"Вид экрана: {ui.MODE_TITLES[cycle_mode()]}")
            elif r == "f":
                firewall.run_view(term)
            elif r == "p":
                perms.run_view(term)
            elif r == "w":
                whatsup.run_view(term)
            elif r == "u":
                people.run_view(term)
            elif r == "k":
                sshwiz.run_wizard(term)
            elif r == "1":
                dash.live(term)
            elif r == "2":
                nginx_tui.run(term)
            elif r == "3":
                services.run_view(term)
            elif r == "4":
                ports.run_view(term)
            elif r == "5":
                ports.run_disks(term)
            elif r == "6":
                logs.run_view(term)
            elif r == "7":
                dockertool.run_view(term)
            elif r == "8":
                backups.run_view(term)
            elif r == "9":
                updates.run_view(term)
            elif r == "s":
                scripts.run_view(term)
            elif r == "d":
                doctor.run_view(term)
            elif r == "n":
                suiteview.run_view(term)
            elif r == "l":
                run_legacy(term)
        except (KeyboardInterrupt, EOFError):
            raise
        except Exception as exc:  # noqa: BLE001
            status = ("err", f"Ошибка раздела: {exc}")
