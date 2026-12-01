"""Мастер первоначальной настройки: nmail setup.

Спрашивает домен, адреса IMAP/SMTP и список пользователей веб-интерфейса, затем записывает
/etc/n-mail/config.json (права 644, без секретов: пароли в этот файл не попадают).
Все вопросы можно пропустить параметрами командной строки (для скриптов): см. nmail setup --help.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from typing import Any, Dict, List, Optional

from . import config

_DOMAIN_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$", re.I)
_HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$|^\[[0-9A-Fa-f:.]+\]$")
_USER_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,63}$")


def check_domain(v: str) -> Optional[str]:
    v = v.strip().lower()
    if not _DOMAIN_RE.match(v):
        return "Укажите доменное имя в виде mail.example.org (латиницей, без схемы и пути)."
    if v == config.PLACEHOLDER_DOMAIN:
        return "example.com зарезервирован для примеров. Укажите свой домен."
    return None


def check_host(v: str) -> Optional[str]:
    return None if _HOST_RE.match(v.strip()) else "Укажите имя хоста или IP-адрес без схемы и порта."


def parse_users(v: str) -> List[str]:
    out: List[str] = []
    for x in re.split(r"[,\s;]+", v.strip()):
        if x and x not in out:
            out.append(x)
    return out


def check_users(users: List[str]) -> Optional[str]:
    if not users:
        return "Укажите хотя бы одного пользователя (логин Dovecot, например ivanov)."
    for u in users:
        if not _USER_RE.match(u):
            return f"Недопустимый логин: «{u}». Допустимы латинские буквы, цифры, точка, дефис и подчёркивание."
    return None


def write_config(path: str, values: Dict[str, Any]) -> None:
    """Дописывает значения в существующий конфиг (чужие ключи сохраняются); запись атомарная, права 644."""
    data: Dict[str, Any] = {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            old = json.load(fh)
        if isinstance(old, dict):
            data.update(old)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        raise OSError(f"не удалось прочитать существующий {path}: {exc}") from exc
    data.update(values)
    for k in ("password", "password_file", "user"):        # секретов и личных настроек в общем файле быть не должно
        data.pop(k, None)
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".config-", dir=parent, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _ask(label: str, default: str, check=None, out=sys.stdout) -> str:
    while True:
        try:
            raw = input(f"{label}" + (f" [{default}]" if default else "") + ": ").strip()
        except EOFError:
            raise SystemExit("\nВвод прерван, конфигурация не изменена.") from None
        val = raw or default
        err = check(val) if check and val else ("Значение обязательно." if not val else None)
        if not err:
            return val
        print("  " + err, file=out)


def run(argv: List[str], path: Optional[str] = None) -> int:
    path = path or config.SYSTEM_CONFIG
    ap = argparse.ArgumentParser(prog="nmail setup", description="Первоначальная настройка n. mail.")
    ap.add_argument("--domain", help="домен почты (адрес отправителя: <логин>@<домен>)")
    ap.add_argument("--imap-host", help="адрес IMAP-сервера (Dovecot)")
    ap.add_argument("--smtp-host", help="адрес SMTP-сервера (Postfix, submission)")
    ap.add_argument("--users", help="логины, которым разрешён вход в веб-интерфейс (через запятую)")
    ap.add_argument("--config", help=f"куда писать конфигурацию (по умолчанию {path})")
    a = ap.parse_args(argv)
    path = a.config or path
    cur = config.load(web=True)
    interactive = sys.stdin.isatty() and not (a.domain and a.users)

    print(f"n. mail: настройка. Файл: {path}\nПароли в него не записываются. Пустой ответ принимает значение в скобках.\n")
    try:
        if a.domain is not None:
            err = check_domain(a.domain)
            if err:
                print("Ошибка: " + err, file=sys.stderr)
                return 2
            domain = a.domain.strip().lower()
        elif interactive:
            default = cur["domain"] if config.is_configured(cur) else ""
            domain = _ask("Домен почты (например example.org)", default, check_domain).lower()
        else:
            print("Ошибка: укажите --domain (ввод не интерактивный).", file=sys.stderr)
            return 2

        imap_host = a.imap_host or (_ask("Адрес IMAP-сервера", cur["imap_host"], check_host) if interactive else cur["imap_host"])
        smtp_host = a.smtp_host or (_ask("Адрес SMTP-сервера", cur["smtp_host"], check_host) if interactive else cur["smtp_host"])
        for h in (imap_host, smtp_host):
            err = check_host(h)
            if err:
                print("Ошибка: " + err, file=sys.stderr)
                return 2
        if a.users is not None:
            users = parse_users(a.users)
        elif interactive:
            default = ", ".join(cur["allowed_users"])
            while True:
                users = parse_users(_ask("Пользователи веб-интерфейса (логины через запятую)", default))
                err = check_users(users)
                if not err:
                    break
                print("  " + err)
        else:
            print("Ошибка: укажите --users (ввод не интерактивный).", file=sys.stderr)
            return 2
        err = check_users(users)
        if err:
            print("Ошибка: " + err, file=sys.stderr)
            return 2
    except KeyboardInterrupt:
        print("\nПрервано, конфигурация не изменена.")
        return 1

    # на локальный адрес ходим без проверки сертификата (он выписан на публичное имя), на внешний проверяем
    local = lambda h: h in ("127.0.0.1", "localhost", "::1", "[::1]")
    values = {"domain": domain, "imap_host": imap_host, "smtp_host": smtp_host, "allowed_users": users,
              "imap_verify": not local(imap_host), "smtp_verify": not local(smtp_host)}
    try:
        write_config(path, values)
    except OSError as exc:
        hint = " Запустите команду через sudo." if isinstance(exc, PermissionError) else ""
        print(f"Не удалось записать конфигурацию: {exc}.{hint}", file=sys.stderr)
        return 1
    print(f"\nГотово: конфигурация записана в {path} (права 644, без паролей).")
    print("Если веб-служба уже запущена, примените настройки: sudo systemctl restart n-mail")
    return 0
