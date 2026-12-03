"""Журналы: journalctl и текстовые файлы в /var/log, журнал действий панели, вход по SSH."""
from __future__ import annotations

import os
from typing import Any, Dict, List

from . import auth
from .util import ApiError, need, opt, run, to_int

PRIORITIES = {"emerg": 0, "alert": 1, "crit": 2, "err": 3, "warning": 4, "notice": 5, "info": 6, "debug": 7}


def journal(q: dict) -> Dict[str, Any]:
    lines = to_int(opt(q, "lines", "300"), "lines", 10, 5000)
    cmd = ["journalctl", "--no-pager", "-o", "short-iso", "-n", str(lines)]
    unit = opt(q, "unit")
    if unit:
        if not all(c.isalnum() or c in ":_.@-\\" for c in unit):
            raise ApiError("Некорректное имя службы.")
        cmd += ["-u", unit]
    pr = opt(q, "priority")
    if pr:
        if pr not in PRIORITIES:
            raise ApiError("Неизвестный уровень важности.")
        cmd += ["-p", pr]
    since = opt(q, "since")
    if since:
        if not all(c.isalnum() or c in " :-." for c in since):
            raise ApiError("Некорректное время.")
        cmd += ["--since", since]
    if opt(q, "boot"):
        cmd += ["-b"]
    grep = opt(q, "grep")
    if grep:
        cmd += ["-g", grep[:200]]
    rc, out, err = run(cmd, 30)
    if rc == 127:
        raise ApiError("Журнал systemd (journalctl) не найден.", 501)
    if rc not in (0, 1):
        raise ApiError(err.strip() or "journalctl завершился с ошибкой", 500)
    return {"text": out, "lines": out.count("\n")}


def files(q: dict) -> Dict[str, Any]:
    base = "/var/log"
    out = []
    for root, ds, fs in os.walk(base):
        if root.count(os.sep) - base.count(os.sep) > 2:
            ds[:] = []
            continue
        for f in fs:
            p = os.path.join(root, f)
            try:
                s = os.stat(p)
            except OSError:
                continue
            out.append({"path": p, "name": os.path.relpath(p, base), "size": s.st_size, "mtime": int(s.st_mtime), "gz": f.endswith((".gz", ".xz", ".bz2", ".zst"))})
    out.sort(key=lambda r: -r["mtime"])
    return {"files": out[:500]}


def tail(q: dict) -> Dict[str, Any]:
    path = os.path.realpath(need(q, "path"))
    if not path.startswith("/var/log/") and not path.startswith("/var/lib/n-panel/") and not path.startswith("/opt/"):
        raise ApiError("Хвост можно смотреть только у файлов в /var/log, /opt и данных панели.", 403)
    if not os.path.isfile(path):
        raise ApiError("Файл не найден.", 404)
    n = to_int(opt(q, "lines", "300"), "lines", 10, 5000)
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 1_000_000))
            data = f.read().decode("utf-8", errors="replace")
    except PermissionError:
        raise ApiError("Нет доступа.", 403)
    lines = data.splitlines()[-n:]
    needle = opt(q, "grep").lower()
    if needle:
        lines = [l for l in lines if needle in l.lower()]
    return {"text": "\n".join(lines), "size": size, "path": path}


def audit_log(q: dict) -> Dict[str, Any]:
    return {"items": auth.read_audit(to_int(opt(q, "limit", "300"), "limit", 1, 2000))}


def logins(q: dict) -> Dict[str, Any]:
    rc, out, _ = run(["last", "-n", "60", "-w"], 10)
    rc2, out2, _ = run(["lastb", "-n", "60", "-w"], 10)
    return {"last": out, "failed": out2 if rc2 == 0 else ""}


GET = {"journal": journal, "files": files, "tail": tail, "audit": audit_log, "logins": logins}
POST = {}
