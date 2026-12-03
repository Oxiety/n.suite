"""Учётные записи панели, сессии, защита входа и журнал действий.

Пароли хранятся как PBKDF2-SHA256 (файл /etc/n-panel/users.json, права 600). Сессии живут в памяти.
Неудачные входы замедляются: после 5 ошибок подряд вход с этого адреса блокируется на растущее время.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from typing import Any, Dict, Optional

from . import config

ITER = 200_000
MIN_PASSWORD = 10
_lock = threading.Lock()


def _users_path() -> str:
    return os.path.join(config.etc_dir(), "users.json")


def _load() -> Dict[str, Dict[str, Any]]:
    try:
        with open(_users_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: Dict[str, Dict[str, Any]]) -> None:
    os.makedirs(config.etc_dir(), exist_ok=True)
    tmp = _users_path() + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, _users_path())


def _hash(password: str, salt: bytes, iters: int = ITER) -> str:
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters)
    return f"pbkdf2${iters}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def _verify(password: str, stored: str) -> bool:
    try:
        _, iters, salt, dk = stored.split("$")
        calc = _hash(password, base64.b64decode(salt), int(iters))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(calc, stored)


def check_new_password(password: str) -> Optional[str]:
    if len(password) < MIN_PASSWORD:
        return f"Пароль слишком короткий: нужно не менее {MIN_PASSWORD} символов."
    if password.lower() == password or password.upper() == password:
        if not any(c.isdigit() for c in password):
            return "Добавьте в пароль цифры или буквы разного регистра."
    return None


def valid_name(name: str) -> bool:
    return 1 <= len(name) <= 32 and all(c.isalnum() or c in "._-" for c in name)


def list_users() -> list:
    return sorted(_load())


def set_password(name: str, password: str) -> Optional[str]:
    """Создаёт учётную запись или меняет пароль. Возвращает текст ошибки или None."""
    if not valid_name(name):
        return "Имя: до 32 символов, буквы, цифры, точка, дефис, подчёркивание."
    err = check_new_password(password)
    if err:
        return err
    with _lock:
        data = _load()
        data[name] = {"hash": _hash(password, os.urandom(16)), "created": data.get(name, {}).get("created", int(time.time())),
                      "changed": int(time.time())}
        _save(data)
    return None


def delete_user(name: str) -> Optional[str]:
    with _lock:
        data = _load()
        if name not in data:
            return "Нет такой учётной записи."
        if len(data) == 1:
            return "Нельзя удалить единственную учётную запись."
        del data[name]
        _save(data)
    return None


# ── защита от подбора ────────────────────────────────────────────────────────
_fails: Dict[str, Dict[str, float]] = {}


def throttled(ip: str) -> int:
    """Сколько секунд ещё ждать до следующей попытки (0 — можно)."""
    st = _fails.get(ip)
    if not st:
        return 0
    return max(0, int(st["until"] - time.time()))


def _note_fail(ip: str) -> None:
    st = _fails.setdefault(ip, {"n": 0, "until": 0})
    st["n"] += 1
    if st["n"] >= 5:
        st["until"] = time.time() + min(900, 15 * 2 ** (st["n"] - 5))
    if len(_fails) > 2000:
        for k in [k for k, v in _fails.items() if v["until"] < time.time()][:1000]:
            _fails.pop(k, None)


def login(name: str, password: str, ip: str) -> Optional[Dict[str, Any]]:
    """Проверяет пароль. Возвращает сессию или None."""
    wait = throttled(ip)
    if wait:
        return None
    rec = _load().get(name)
    if rec:
        ok = _verify(password, rec["hash"])
    else:
        _verify(password, _hash("x", b"0" * 16))     # то же время работы, чтобы не выдавать, есть ли такое имя
        ok = False
    if not ok:
        _note_fail(ip)
        return None
    _fails.pop(ip, None)
    return new_session(name)


# ── сессии ────────────────────────────────────────────────────────────────────
_sessions: Dict[str, Dict[str, Any]] = {}


def new_session(user: str) -> Dict[str, Any]:
    hours = float(config.load().get("session_hours", 8))
    s = {"id": secrets.token_urlsafe(32), "csrf": secrets.token_urlsafe(24), "user": user,
         "exp": time.time() + hours * 3600, "ttl": hours * 3600}
    with _lock:
        now = time.time()
        for k in [k for k, v in _sessions.items() if v["exp"] < now]:
            del _sessions[k]
        _sessions[s["id"]] = s
    return s


def session(sid: str) -> Optional[Dict[str, Any]]:
    s = _sessions.get(sid or "")
    if not s or s["exp"] < time.time():
        _sessions.pop(sid or "", None)
        return None
    s["exp"] = time.time() + s["ttl"]
    return s


def drop_session(sid: str) -> None:
    _sessions.pop(sid or "", None)


def drop_user_sessions(user: str) -> None:
    for k in [k for k, v in _sessions.items() if v["user"] == user]:
        del _sessions[k]


# ── журнал действий ──────────────────────────────────────────────────────────
def audit(user: str, ip: str, action: str, detail: str = "") -> None:
    try:
        os.makedirs(config.log_dir(), exist_ok=True)
        line = json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "user": user, "ip": ip, "action": action,
                           "detail": detail[:500]}, ensure_ascii=False)
        p = os.path.join(config.log_dir(), "audit.log")
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o640)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def read_audit(limit: int = 300) -> list:
    p = os.path.join(config.log_dir(), "audit.log")
    try:
        with open(p, encoding="utf-8") as f:
            lines = f.readlines()[-limit:]
    except OSError:
        return []
    out = []
    for ln in reversed(lines):
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out
