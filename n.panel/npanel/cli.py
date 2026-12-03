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
  npanel addkey ИМЯ [ФАЙЛ.pub | -]             добавить публичный ключ Ed25519 для входа (строку можно передать через stdin);
                                               --from-authorized ФАЙЛ: взять все ключи Ed25519 из authorized_keys
  npanel keys ИМЯ | npanel delkey ИМЯ НОМЕР    список ключей учётной записи / удалить ключ
  npanel password on|off                       разрешить или запретить вход по паролю (запретить можно, только если есть ключ)
  npanel cert [АДРЕС ...]                      выпустить самоподписанный сертификат HTTPS (по умолчанию на 10 лет) и показать отпечаток
  npanel info                                  адрес, настройки и состояние службы
  npanel --version | --selftest

Вход: по ключу SSH (файл приватного ключа выбирается в браузере и подписывает запрос на вашей стороне, на сервер не отправляется)
или по паролю, если он разрешён. Сеанс закрывается через 10 минут без действий и через минуту после закрытия вкладки.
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


def make_cert(ips: List[str]) -> int:
    """Самоподписанный сертификат с адресами сервера в SAN. Нужен openssl."""
    import shutil
    import subprocess
    from . import server
    if not shutil.which("openssl"):
        print("Не найден openssl: sudo apt-get install openssl", file=sys.stderr)
        return 1
    cert, key = server.tls_paths()
    os.makedirs(os.path.dirname(cert), mode=0o700, exist_ok=True)
    sans = ["IP:127.0.0.1"] + [("IP:" if all(c.isdigit() or c == "." for c in a) else "DNS:") + a for a in ips]
    cmd = ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "3650",
           "-keyout", key, "-out", cert, "-subj", "/CN=n.panel", "-addext", "subjectAltName=" + ",".join(sans)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        print(r.stderr.strip() or "openssl не смог выпустить сертификат.", file=sys.stderr)
        return 1
    os.chmod(key, 0o600)
    fp = subprocess.run(["openssl", "x509", "-in", cert, "-noout", "-fingerprint", "-sha256"], capture_output=True, text=True).stdout.strip()
    print("Сертификат создан: " + cert)
    print(fp.replace("sha256 Fingerprint=", "Отпечаток SHA-256: ").replace("SHA256 Fingerprint=", "Отпечаток SHA-256: "))
    print("Браузер при первом заходе покажет предупреждение (сертификат свой): сверьте отпечаток и продолжите.")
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
    if cmd in ("addkey", "keys", "delkey", "cert", "password") and os.geteuid() != 0 and not os.environ.get("NPANEL_ROOT"):
        print(f"Нужны права администратора: sudo npanel {cmd} ...", file=sys.stderr)
        return 1
    if cmd == "addkey":
        if not rest:
            print("Использование: sudo npanel addkey ИМЯ [ФАЙЛ.pub | -]  или  --from-authorized ФАЙЛ", file=sys.stderr)
            return 2
        name, args = rest[0], rest[1:]
        lines: List[str] = []
        try:
            if args[:1] == ["--from-authorized"]:
                with open(args[1], encoding="utf-8") as f:
                    lines = [ln for ln in f if ln.strip().startswith("ssh-ed25519")]
            elif args and args[0] != "-":
                with open(args[0], encoding="utf-8") as f:
                    lines = [f.readline()]
            else:
                lines = [sys.stdin.readline()]
        except (OSError, IndexError) as exc:
            print(f"Не удалось прочитать ключ: {exc}", file=sys.stderr)
            return 1
        added = 0
        for ln in lines:
            err = auth.add_key(name, ln)
            if err and "уже добавлен" not in err:
                print(err, file=sys.stderr)
                if len(lines) == 1:
                    return 1
            elif not err:
                added += 1
        print(f"Добавлено ключей: {added}.")
        return 0 if added or lines else 1
    if cmd == "keys":
        for i, k in enumerate(auth.list_keys(rest[0]) if rest else [], 1):
            print(f"{i}. {k}")
        return 0
    if cmd == "delkey":
        try:
            err = auth.del_key(rest[0], int(rest[1]) - 1)
        except (IndexError, ValueError):
            print("Использование: npanel delkey ИМЯ НОМЕР", file=sys.stderr)
            return 2
        print(err or "Удалено.", file=sys.stderr if err else sys.stdout)
        return 1 if err else 0
    if cmd == "cert":
        return make_cert(rest)
    if cmd == "password":
        if rest not in (["on"], ["off"]):
            print("Использование: sudo npanel password on|off", file=sys.stderr)
            return 2
        if rest == ["off"] and not auth.has_keys():
            print("Ключей нет: сначала добавьте ключ (npanel addkey ИМЯ ФАЙЛ.pub), иначе войти будет нельзя.", file=sys.stderr)
            return 1
        cfg = config.load()
        cfg["allow_password"] = rest == ["on"]
        config.save(cfg)
        print("Вход по паролю " + ("разрешён." if rest == ["on"] else "запрещён.") + " Применяется сразу.")
        return 0
    if cmd == "info":
        cfg = config.load()
        print(f"Адрес:    {'https' if cfg.get('tls') else 'http'}://{cfg['host']}:{cfg['port']}")
        print(f"Вход:     ключ SSH{', пароль' if cfg.get('allow_password', True) else ''}; простой {cfg.get('idle_minutes')} мин, после закрытия вкладки {cfg.get('leave_seconds')} с")
        print(f"Записей панели: {len(auth.list_users())}   конфигурация: {config.etc_dir()}/config.json")
        return 0
    print(f"Неизвестная команда: {cmd}\n\n{HELP}", file=sys.stderr)
    return 2
