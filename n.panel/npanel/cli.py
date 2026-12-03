"""Командная строка n.panel."""
from __future__ import annotations

import getpass
import os
import sys
from typing import List, Optional

from . import PRODUCT, __version__, auth, config

HELP = f"""{PRODUCT} {__version__}: веб-панель управления сервером

  npanel serve [--host АДРЕС] [--port ПОРТ]   запустить панель (обычно это делает служба n-panel)
  npanel passwd ИМЯ                            создать учётную запись или сменить пароль (спросит пароль)
  npanel users                                 учётные записи панели
  npanel remove ИМЯ                            удалить учётную запись панели
  npanel info                                  адрес, настройки и состояние службы
  npanel --version | --selftest

Панель слушает только 127.0.0.1. Откройте её через SSH-туннель:  ssh -L 8765:127.0.0.1:8765 ПОЛЬЗОВАТЕЛЬ@СЕРВЕР
и зайдите на http://127.0.0.1:8765. Для доступа по HTTPS опубликуйте панель через nginx (см. README).
"""


def _selftest() -> int:
    from . import server
    problems = []
    for rel in ("index.html", "desk.css", "core.js"):
        if not os.path.isfile(os.path.join(server.WEB, rel)):
            problems.append(f"нет файла web/{rel}")
    for name, mod in server.MODULES.items():
        for table in (mod.GET, mod.POST):
            for fn, h in table.items():
                if not callable(h):
                    problems.append(f"{name}/{fn}")
    if auth._verify("abc", auth._hash("abc", b"1" * 16)) is not True:
        problems.append("проверка паролей")
    if problems:
        print("  " + "\n  ".join(problems))
        print(f"{PRODUCT}: самопроверка не пройдена")
        return 1
    print(f"{PRODUCT}: самопроверка пройдена")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(HELP)
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd in ("-V", "--version", "version"):
        print(f"{PRODUCT} {__version__}")
        return 0
    if cmd == "--selftest":
        return _selftest()
    if cmd == "serve":
        host, port = None, None
        it = iter(rest)
        for a in it:
            if a == "--host":
                host = next(it, None)
            elif a == "--port":
                try:
                    port = int(next(it, ""))
                except ValueError:
                    print("Порт должен быть числом.", file=sys.stderr)
                    return 2
            else:
                print(f"Неизвестный параметр: {a}", file=sys.stderr)
                return 2
        from . import server
        return server.serve(host, port)
    if cmd == "passwd":
        if len(rest) != 1:
            print("Укажите имя:  sudo npanel passwd ИМЯ", file=sys.stderr)
            return 2
        if os.geteuid() != 0 and not os.environ.get("NPANEL_ROOT"):
            print("Нужны права администратора: sudo npanel passwd ИМЯ", file=sys.stderr)
            return 1
        if os.environ.get("NPANEL_PASSWORD"):
            pw = os.environ["NPANEL_PASSWORD"]
        else:
            pw = getpass.getpass("Новый пароль: ")
            if pw != getpass.getpass("Повторите пароль: "):
                print("Пароли не совпали.", file=sys.stderr)
                return 1
        err = auth.set_password(rest[0], pw)
        if err:
            print(err, file=sys.stderr)
            return 1
        print(f"Учётная запись {rest[0]} сохранена.")
        return 0
    if cmd == "users":
        for u in auth.list_users():
            print(u)
        return 0
    if cmd == "remove":
        if len(rest) != 1:
            print("Укажите имя: npanel remove ИМЯ", file=sys.stderr)
            return 2
        err = auth.delete_user(rest[0])
        print(err or "Удалено.", file=sys.stderr if err else sys.stdout)
        return 1 if err else 0
    if cmd == "info":
        cfg = config.load()
        print(f"Адрес:    http://{cfg['host']}:{cfg['port']}")
        print(f"Туннель:  ssh -L {cfg['port']}:127.0.0.1:{cfg['port']} ПОЛЬЗОВАТЕЛЬ@СЕРВЕР")
        print(f"Записей панели: {len(auth.list_users())}   конфигурация: {config.etc_dir()}/config.json")
        return 0
    print(f"Неизвестная команда: {cmd}\n\n{HELP}", file=sys.stderr)
    return 2
