"""Учётные записи панели, сессии, защита входа и журнал действий.

Пароли хранятся как PBKDF2-SHA256 (файл /etc/n-panel/users.json, права 600). Сессии живут в памяти.
Вход по ключу SSH: сервер выдаёт одноразовую строку, браузер подписывает её приватным ключом (ключ не покидает браузер),
сервер проверяет подпись по публичным ключам учётной записи.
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

from . import config, ed25519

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
        rec = dict(data.get(name, {}))
        rec.update({"hash": _hash(password, os.urandom(16)), "created": rec.get("created", int(time.time())), "changed": int(time.time())})
        data[name] = rec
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


# ── ключи SSH ────────────────────────────────────────────────────────────────
def parse_pubkey(line: str):
    """Строка вида «ssh-ed25519 AAAA… комментарий» -> (строка без лишнего, 32 байта) или (None, текст ошибки)."""
    parts = line.strip().split()
    if len(parts) < 2:
        return None, "Ожидалась строка публичного ключа: ssh-ed25519 AAAA… комментарий."
    if parts[0] != "ssh-ed25519":
        return None, "Поддерживаются только ключи Ed25519 (ssh-keygen -t ed25519)."
    try:
        blob = base64.b64decode(parts[1], validate=True)
        n = int.from_bytes(blob[:4], "big")
        if blob[4:4 + n] != b"ssh-ed25519":
            raise ValueError
        m = int.from_bytes(blob[4 + n:8 + n], "big")
        raw = blob[8 + n:8 + n + m]
        if m != 32 or len(raw) != 32 or len(blob) != 8 + n + m:
            raise ValueError
    except (ValueError, TypeError):
        return None, "Публичный ключ повреждён."
    return "ssh-ed25519 " + parts[1] + ((" " + " ".join(parts[2:])[:80]) if len(parts) > 2 else ""), raw


def list_keys(name: str) -> list:
    return list(_load().get(name, {}).get("keys", []))


def add_key(name: str, line: str) -> Optional[str]:
    if not valid_name(name):
        return "Имя: до 32 символов, буквы, цифры, точка, дефис, подчёркивание."
    clean, raw = parse_pubkey(line)
    if clean is None:
        return raw
    with _lock:
        data = _load()
        rec = data.setdefault(name, {"created": int(time.time())})
        keys = rec.setdefault("keys", [])
        if any(parse_pubkey(k)[1] == raw for k in keys):
            return "Такой ключ уже добавлен."
        keys.append(clean)
        _save(data)
    return None


def del_key(name: str, index: int) -> Optional[str]:
    with _lock:
        data = _load()
        rec = data.get(name)
        if not rec or not 0 <= index < len(rec.get("keys", [])):
            return "Ключ не найден."
        if not rec.get("hash") and len(rec["keys"]) == 1 and len(data) == 1:
            return "Это единственный способ входа: сначала добавьте другой ключ или задайте пароль."
        del rec["keys"][index]
        _save(data)
    return None


def has_keys() -> bool:
    return any(r.get("keys") for r in _load().values())


NONCE_TTL = 60
_nonces: Dict[str, Dict[str, Any]] = {}


def challenge(ip: str) -> str:
    now = time.time()
    with _lock:
        for k in [k for k, v in _nonces.items() if v["exp"] < now]:
            del _nonces[k]
        if sum(1 for v in _nonces.values() if v["ip"] == ip) >= 20 or len(_nonces) > 2000:
            raise ValueError("busy")
        n = secrets.token_urlsafe(32)
        _nonces[n] = {"ip": ip, "exp": now + NONCE_TTL}
    return n


def login_message(name: str, nonce: str) -> bytes:
    return ("n.panel login v1\n" + name + "\n" + nonce).encode("utf-8")


def key_login(name: str, nonce: str, sig_b64: str, ip: str) -> Optional[Dict[str, Any]]:
    """Проверяет подпись одноразовой строки. Возвращает сессию или None."""
    if throttled(ip):
        return None
    with _lock:
        ch = _nonces.pop(nonce, None)
    ok = False
    if ch and ch["ip"] == ip and ch["exp"] >= time.time():
        try:
            sig = base64.b64decode(sig_b64, validate=True)
        except (ValueError, TypeError):
            sig = b""
        msg = login_message(name, nonce)
        for k in list_keys(name):
            raw = parse_pubkey(k)[1]
            if isinstance(raw, bytes) and ed25519.verify(raw, msg, sig):
                ok = True
                break
    if not ok:
        _note_fail(ip)
        return None
    _fails.pop(ip, None)
    return new_session(name)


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
    if rec and rec.get("hash"):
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
# Два таймера: бездействие пользователя (IDLE, по умолчанию 10 минут) и пропавшая страница (LEAVE, 60 секунд без «пульса»).
_sessions: Dict[str, Dict[str, Any]] = {}


def limits() -> tuple:
    cfg = config.load()
    return float(cfg.get("idle_minutes", 10)) * 60, float(cfg.get("leave_seconds", 60))


def new_session(user: str) -> Dict[str, Any]:
    hours = float(config.load().get("session_hours", 8))
    now = time.time()
    s = {"id": secrets.token_urlsafe(32), "csrf": secrets.token_urlsafe(24), "user": user,
         "exp": now + hours * 3600, "ttl": hours * 3600, "active": now, "beat": now}
    with _lock:
        for k in [k for k, v in _sessions.items() if _dead(v, now)]:
            del _sessions[k]
        _sessions[s["id"]] = s
    return s


def _dead(s: Dict[str, Any], now: float) -> bool:
    idle, leave = limits()
    return s["exp"] < now or now - s["active"] > idle or now - s["beat"] > leave


def session(sid: str, activity: bool = False) -> Optional[Dict[str, Any]]:
    """Возвращает живую сессию. Любой запрос страницы — признак того, что вкладка открыта (обновляет «пульс»);
    действия пользователя (activity=True) продлевают ещё и таймер бездействия. Фоновые опросы его не продлевают."""
    s = _sessions.get(sid or "")
    now = time.time()
    if not s:
        return None
    if _dead(s, now):
        _sessions.pop(sid, None)
        return None
    s["beat"] = now
    if activity:
        s["active"] = now
        s["exp"] = now + s["ttl"]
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
