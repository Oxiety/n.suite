"""Командная строка nmail."""
from __future__ import annotations

import getpass
import mimetypes
import os
import sys
from typing import List, Optional

from . import PRODUCT, __version__, config, mailcore

HELP = f"""\
{PRODUCT} {__version__} — почтовый клиент n.suite (терминал + веб).

  nmail                         терминальный клиент (двухпанельный)
  nmail setup                   первоначальная настройка: домен, адреса IMAP/SMTP, пользователи веб-интерфейса
  nmail web                     запустить веб-сервер (его запускает systemd: n-mail.service)
  nmail list [папка] [N]        последние письма: inbox|sent|junk|trash (по умолчанию inbox, 20)
  nmail send -t КОМУ [-s ТЕМА] [-a ФАЙЛ]...   отправить письмо; текст — со stdin
  nmail version                 версия
  nmail --selftest              самопроверка установки

Пароль берётся из ~/.config/nmail/config.toml (password / password_file), переменной NMAIL_PASSWORD
или запрашивается при запуске. Подробности: README.md.
"""


def _password(cfg) -> str:
    pw = config.resolve_password(cfg) or os.environ.get("NMAIL_PASSWORD", "")
    if not pw:
        if not sys.stdin.isatty():
            sys.stderr.write("Пароль не задан: укажите NMAIL_PASSWORD или password_file в config.toml.\n")
            sys.exit(2)
        pw = getpass.getpass("Пароль: ")
    return pw


def _user(cfg) -> str:
    return cfg.get("user") or os.environ.get("NMAIL_USER") or (cfg["allowed_users"][0] if cfg["allowed_users"] else os.environ.get("USER", ""))


def selftest() -> int:
    import importlib
    import pathlib
    root = pathlib.Path(__file__).parent
    bad = 0
    for p in sorted(root.glob("*.py")):
        try:
            compile(p.read_text(encoding="utf-8"), str(p), "exec")
        except SyntaxError as exc:
            print(f"  ошибка в {p.name}: {exc}")
            bad += 1
    for name in ("nui.term", "nmail.config", "nmail.mailcore", "nmail.sanitize", "nmail.setup", "nmail.web", "nmail.tui"):
        try:
            importlib.import_module(name)
        except Exception as exc:  # noqa: BLE001
            print(f"  не импортируется {name}: {exc}")
            bad += 1
    for f in ("index.html", "app.css", "app.js", "favicon.svg"):
        if not (root / "webui" / f).is_file():
            print(f"  нет файла webui/{f}")
            bad += 1
    if not bad:
        raw = b"From: A <a@x.org>\r\nTo: b@y.org\r\nSubject: =?utf-8?B?0YLQtdGB0YI=?=\r\nDate: Fri, 27 Nov 2026 12:00:00 +0200\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nhi\r\n"
        p = mailcore.parse_message(raw)
        if p.subject != "тест" or p.text.strip() != "hi":
            print("  разбор письма работает неверно")
            bad += 1
    print("n. mail: самопроверка " + ("не пройдена" if bad else "пройдена"))
    return 1 if bad else 0


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv[0] if argv else "tui"
    if cmd in ("-h", "--help", "help"):
        print(HELP)
        return 0
    if cmd in ("version", "--version", "-V"):
        print(f"{PRODUCT} {__version__}")
        return 0
    if cmd == "--selftest":
        return selftest()
    if cmd == "setup":
        from . import setup
        return setup.run(argv[1:])
    if cmd == "web":
        from . import web
        return web.serve(config.load(web=True))
    cfg = config.load()
    for e in cfg.get("_errors", []):
        print(f"Предупреждение: не удалось прочитать конфигурацию: {e}", file=sys.stderr)
    if cmd in ("tui", "send") and not config.is_configured(cfg):
        print(config.NOT_CONFIGURED, file=sys.stderr)
        return 2
    if cmd == "tui":
        from nui import term as ui
        from . import tui
        ui.configure("mail", __version__, "почтовый клиент", config_loader=lambda: cfg)
        try:
            term = ui.Term()
        except ui.NotInteractive as exc:
            print(exc)
            return 1
        with term:
            return tui.run(term, cfg)
    if cmd == "list":
        folder = argv[1] if len(argv) > 1 else "inbox"
        n = min(int(argv[2]), 500) if len(argv) > 2 and argv[2].isdigit() and int(argv[2]) > 0 else 20
        try:
            with mailcore.Mail(cfg, _user(cfg), _password(cfg)) as m:
                info = m.folders().get(folder)
                if info is None:
                    print("Папки: inbox, sent, junk, trash")
                    return 2
                rows, total = m.list_messages(info.name, 0, n, previews=False)
        except mailcore.MailError as exc:
            print(f"Ошибка: {exc}")
            return 1
        print(f"{info.title}: {total} писем")
        import shutil
        import time
        narrow = shutil.get_terminal_size((80, 24)).columns < 80
        for r in rows:
            d = time.strftime("%d.%m %H:%M", time.localtime(r["ts"])) if r["ts"] else " " * 11
            mark = "*" if not r["seen"] else " "
            who = r["from_name"] or r["from"]
            if narrow:      # узкий экран (телефон): отправитель и тема на отдельных строках, без обрезки
                print(f"{mark} {d}  {who}\n    {r['subject'] or '(без темы)'}")
            else:
                print(f"{mark} {d}  {who[:24]:<24}  {r['subject'] or '(без темы)'}")
        return 0
    if cmd == "send":
        import argparse
        ap = argparse.ArgumentParser(prog="nmail send")
        ap.add_argument("-t", "--to", required=True)
        ap.add_argument("-c", "--cc", default="")
        ap.add_argument("-s", "--subject", default="")
        ap.add_argument("-a", "--attach", action="append", default=[])
        a = ap.parse_args(argv[1:])
        body = sys.stdin.read() if not sys.stdin.isatty() else ""
        if not body and sys.stdin.isatty():
            print("Введите текст письма. Для завершения нажмите Ctrl+D.")
            body = sys.stdin.read()
        atts = []
        for path in a.attach:
            try:
                with open(os.path.expanduser(path), "rb") as fh:
                    atts.append(mailcore.Attachment(os.path.basename(path), mimetypes.guess_type(path)[0] or "application/octet-stream", fh.read()))
            except OSError as exc:
                print(f"Ошибка: не удалось прочитать вложение «{path}»: {exc.strerror or exc}")
                return 1
        user, pw = _user(cfg), _password(cfg)
        try:
            msg, rc = mailcore.build_message(cfg, user, a.to, a.subject, body, cc=a.cc, attachments=atts)
            for w in mailcore.send(cfg, user, pw, msg, rc):
                print("! " + w)
        except mailcore.MailError as exc:
            print(f"Ошибка: {exc}")
            return 1
        print("Отправлено.")
        return 0
    print(HELP)
    return 2
