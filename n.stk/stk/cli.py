"""Командная строка stk."""
from __future__ import annotations

import argparse
import sys
from typing import List, Optional

from . import PRODUCT, __version__, core
from nui import term as ui

HELP = f"""\
{PRODUCT} — пульт управления VPS.

Без аргументов открывается интерактивное меню.

Команды:
  stk                 главное меню
  stk status          панель состояния (разовый вывод); stk status --live — вживую
  stk sites           менеджер сайтов dummy-nginx (то же, что команда dummy-nginx)
  stk services        состояние ключевых служб
  stk ports           слушающие порты
  stk whatsup         «Что случилось?»: разбор состояния сервера человеческим языком
  stk users           пользователи, их группы и SSH-ключи (список)
  stk ssh             SSH-доступ: что включено, у кого есть ключи
  stk perms [ПУТЬ]    права на папки: дерево и мастер (с путём и --show — объяснение словами)
  stk firewall        состояние и правила файрвола (ufw)
  stk doctor          комплексная проверка (код выхода 1, если есть проблемы)
  stk suite           программы набора n.suite: версии и службы
  stk backup [имя]    резервная копия по профилю (без имени — список профилей)
  stk scripts         список своих скриптов;   stk run ИМЯ — выполнить скрипт
  stk legacy          запустить VPS STK 1 (если установлен)
  stk version         версия

Режим экрана: --mobile / --desktop / --auto (по умолчанию авто: окно уже 80 колонок = мобильный вид).
"""


def main(argv: Optional[List[str]] = None) -> int:
    argv = core.consume_mode_flags(list(sys.argv[1:] if argv is None else argv))
    core.setup_ui()
    cmd = argv[0] if argv else "menu"
    if cmd in ("-h", "--help", "help"):
        print(HELP)
        return 0
    if cmd in ("version", "--version", "-V"):
        print(f"{PRODUCT} ({core.version_string()})  ·  legacy STK 1: {'найден' if core.legacy_installed() else 'нет'}")
        return 0
    if cmd == "--selftest":
        return selftest()
    core.ensure_root(["stk"] + argv)
    if cmd in ("sites", "nginx", "dummy-nginx"):
        from .nginx import cli as ncli
        return ncli.main(argv[1:])
    if cmd == "menu":
        return interactive()
    if cmd == "status":
        from . import dash
        if "--live" in argv:
            return _with_term(dash.live)
        dash.once()
        return 0
    if cmd == "services":
        from . import services
        services.plain()
        return 0
    if cmd in ("whatsup", "что"):
        from . import whatsup
        return whatsup.plain()
    if cmd == "users":
        from . import people
        return people.plain()
    if cmd == "ssh":
        from . import sshwiz
        if "--wizard" in argv:
            return _with_term(sshwiz.run_wizard)
        print("\n".join(sshwiz.describe()))
        for p in [p for a in sshwiz.people.accounts() if a.can_login for p in sshwiz.check_ssh(a.name)]:
            print(f"▲ {p.path}: {p.text}")
        return 0
    if cmd == "perms":
        from . import perms
        args = argv[1:]
        if args and args[0] == "--show" and len(args) > 1:
            return perms.plain(args[1])
        return _with_term(lambda t: perms.run_tree(t, args[0] if args else ""))
    if cmd == "ports":
        from . import ports
        ports.plain()
        return 0
    if cmd == "firewall":
        from . import firewall
        return firewall.plain()
    if cmd == "doctor":
        from . import doctor
        return doctor.plain()
    if cmd == "suite":
        from . import suiteview
        for ln in suiteview.lines():
            print(ln)
        return 0
    if cmd == "backup":
        from . import backups
        if len(argv) < 2:
            for k, v in backups.profiles().items():
                print(f"{k:<16}{', '.join(v['paths'])}  →  {v['dest']}")
            print("\nСоздать копию: stk backup ИМЯ")
            return 0
        ok, msg = backups.create(argv[1], lambda s: print(s))
        print(("Готово: " if ok else "ОШИБКА: ") + msg)
        return 0 if ok else 1
    if cmd == "scripts":
        from . import scripts
        for r in scripts.listing():
            print(f"{r['name']:<24}{r['desc']}")
        return 0
    if cmd == "run":
        from . import scripts
        if len(argv) < 2:
            print("Использование: stk run ИМЯ")
            return 2
        return scripts.run_script(argv[1])
    if cmd == "legacy":
        import subprocess
        if not core.legacy_installed():
            print("STK 1 не найден в /opt/vps-toolkit")
            return 1
        return subprocess.call([core.LEGACY_DIR + "/bin/vps"])
    print(f"Неизвестная команда: {cmd}\n\n{HELP}")
    return 2


def _with_term(fn) -> int:
    try:
        with ui.Term() as term:
            fn(term)
    except ui.NotInteractive as exc:
        sys.stderr.write(str(exc) + "\n")
        return 2
    except (KeyboardInterrupt, EOFError):
        pass
    return 0


def interactive() -> int:
    from . import app
    return _with_term(app.run)


def selftest() -> int:
    """Проверка окружения после установки."""
    ok = True

    def line(good: bool, text: str) -> None:
        nonlocal ok
        ok = ok and good
        print(("[ OK ] " if good else "[FAIL] ") + text)

    line(sys.version_info >= (3, 10), f"Python {sys.version.split()[0]} (нужен 3.10+)")
    mods = ["core", "dash", "sysinfo", "services", "ports", "logs", "dockertool", "backups", "updates",
            "scripts", "doctor", "suiteview", "firewall", "perms", "people", "sshwiz", "whatsup", "app", "nginx.engine", "nginx.tui", "nginx.cli"]
    import importlib
    for m in mods:
        try:
            importlib.import_module(f"stk.{m}")
        except Exception as exc:  # noqa: BLE001
            line(False, f"модуль {m}: {exc}")
    line(True, f"модули загружены ({len(mods)})")
    try:
        import nui
        line(True, f"n.ui {nui.__version__}")
    except Exception as exc:  # noqa: BLE001
        line(False, f"библиотека n.ui: {exc}")
    for tool in ("systemctl", "ss", "tar", "journalctl"):
        print(("[ OK ] " if core.have(tool) else "[ !! ] ") + f"утилита {tool}" + ("" if core.have(tool) else " — не найдена, часть разделов будет ограничена"))
    print("nginx:", "найден" if core.have("nginx") else "не найден (нужен для dummy-nginx: sudo apt install nginx)")
    print("STK 1:", "найден — продолжает работать независимо" if core.legacy_installed() else "не установлен")
    return 0 if ok else 1
