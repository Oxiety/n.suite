"""Планировщик: crontab пользователей и системные задания в /etc/cron.d."""
from __future__ import annotations

import os
import pwd
import re
from typing import Any, Dict

from .util import ApiError, need, run

FIELD = r"(?:\*|\d+|\d+-\d+|\*/\d+|\d+-\d+/\d+|[A-Za-z]{3}(?:-[A-Za-z]{3})?)(?:,(?:\*|\d+|\d+-\d+|\*/\d+|[A-Za-z]{3}))*"
LINE_RE = re.compile(rf"^(?:@(?:reboot|yearly|annually|monthly|weekly|daily|midnight|hourly)|{FIELD}\s+{FIELD}\s+{FIELD}\s+{FIELD}\s+{FIELD})\s+\S")
ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\s*=")


def _validate(text: str) -> None:
    for i, ln in enumerate(text.splitlines(), 1):
        s = ln.strip()
        if not s or s.startswith("#") or ENV_RE.match(s):
            continue
        if not LINE_RE.match(s):
            raise ApiError(f"Строка {i} не похожа на задание cron: {s[:60]}. Формат: минута час день месяц день_недели команда.")


def users_with_jobs(q: dict) -> Dict[str, Any]:
    out = []
    for d in ("/var/spool/cron/crontabs", "/var/spool/cron"):
        if os.path.isdir(d):
            try:
                out += [n for n in os.listdir(d) if os.path.isfile(os.path.join(d, n)) and n in {p.pw_name for p in pwd.getpwall()}]
            except OSError:
                pass
    system = []
    paths = ["/etc/crontab"]
    if os.path.isdir("/etc/cron.d"):
        paths += [os.path.join("/etc/cron.d", n) for n in sorted(os.listdir("/etc/cron.d"))]
    for p in paths:
        if os.path.isfile(p):
            try:
                with open(p, encoding="utf-8", errors="replace") as f:
                    system.append({"path": p, "text": f.read(20000)})
            except OSError:
                pass
    periodic = {}
    for n in ("hourly", "daily", "weekly", "monthly"):
        d = f"/etc/cron.{n}"
        if os.path.isdir(d):
            periodic[n] = sorted(x for x in os.listdir(d) if not x.startswith("."))
    return {"users": sorted(set(out) | {"root"}), "system": system, "periodic": periodic}


def get(q: dict) -> Dict[str, Any]:
    user = need(q, "user")
    try:
        pwd.getpwnam(user)
    except KeyError:
        raise ApiError("Нет такого пользователя.", 404)
    rc, out, err = run(["crontab", "-l", "-u", user], 10)
    if rc == 127:
        raise ApiError("cron не установлен: sudo apt-get install cron", 501)
    return {"user": user, "text": out if rc == 0 else ""}


def save(body: dict, ctx) -> Dict[str, Any]:
    user = need(body, "user")
    text = str(body.get("text", ""))
    try:
        pwd.getpwnam(user)
    except KeyError:
        raise ApiError("Нет такого пользователя.", 404)
    _validate(text)
    if text and not text.endswith("\n"):
        text += "\n"
    rc, out, err = run(["crontab", "-u", user, "-"], 15, inp=text)
    if rc:
        raise ApiError((err or out).strip() or "crontab не принял файл", 500)
    ctx.audit("cron-save", user)
    return {"ok": True}


GET = {"overview": users_with_jobs, "get": get}
POST = {"save": save}
