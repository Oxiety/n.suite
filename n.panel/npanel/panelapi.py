"""Настройки самой панели: учётные записи панели, пароль, тема, параметры, журнал действий."""
from __future__ import annotations

from typing import Any, Dict

from . import __version__, auth, config
from .util import ApiError, need, opt

THEMES = ("xp", "classic")


def get_settings(q: dict) -> Dict[str, Any]:
    cfg = config.load()
    return {"config": cfg, "accounts": auth.list_users(), "version": __version__, "themes": list(THEMES)}


def set_settings(body: dict, ctx) -> Dict[str, Any]:
    cfg = config.load()
    if "theme" in body:
        if body["theme"] not in THEMES:
            raise ApiError("Неизвестная тема.")
        cfg["theme"] = body["theme"]
    if "session_hours" in body:
        try:
            h = float(body["session_hours"])
        except (TypeError, ValueError):
            raise ApiError("Часы сессии — число.")
        if not 0.25 <= h <= 168:
            raise ApiError("Сессия: от 15 минут до 7 суток.")
        cfg["session_hours"] = h
    if "allowed_hosts" in body:
        hosts = [str(h).strip().lower() for h in body["allowed_hosts"] if str(h).strip()]
        if any(not all(c.isalnum() or c in ".-:" for c in h) for h in hosts):
            raise ApiError("Некорректное имя сервера.")
        cfg["allowed_hosts"] = hosts[:20]
    if "max_upload_mb" in body:
        try:
            cfg["max_upload_mb"] = max(1, min(10240, int(body["max_upload_mb"])))
        except (TypeError, ValueError):
            raise ApiError("Лимит загрузки — число.")
    config.save(cfg)
    ctx.audit("settings", ", ".join(k for k in body))
    return {"ok": True, "note": "Параметры хоста и порта меняются в /etc/n-panel/config.json, затем перезапуск службы n-panel."}


def password(body: dict, ctx) -> Dict[str, Any]:
    old, new = need(body, "old"), need(body, "new")
    if auth.login(ctx.user, old, "panel-internal:" + ctx.user) is None:
        raise ApiError("Текущий пароль неверен.", 403)
    err = auth.set_password(ctx.user, new)
    if err:
        raise ApiError(err)
    ctx.audit("panel-password", ctx.user)
    return {"ok": True}


def account_add(body: dict, ctx) -> Dict[str, Any]:
    name = need(body, "name")
    err = auth.set_password(name, need(body, "password"))
    if err:
        raise ApiError(err)
    ctx.audit("panel-account-add", name)
    return {"ok": True}


def account_delete(body: dict, ctx) -> Dict[str, Any]:
    name = need(body, "name")
    if name == ctx.user:
        raise ApiError("Свою учётную запись удалить нельзя.", 403)
    err = auth.delete_user(name)
    if err:
        raise ApiError(err)
    auth.drop_user_sessions(name)
    ctx.audit("panel-account-delete", name)
    return {"ok": True}


def power(body: dict, ctx) -> Dict[str, Any]:
    from .util import run
    act = need(body, "action")
    if act not in ("reboot", "poweroff"):
        raise ApiError("Неизвестное действие.")
    if opt(body, "confirm") != act:
        raise ApiError("Нужно подтверждение.", 409)
    ctx.audit("power", act)
    rc, out, err = run(["systemctl", act, "--no-block"], 15)
    if rc:
        raise ApiError(err.strip() or "Не удалось выполнить.", 500)
    return {"ok": True}


def audit(q: dict) -> Dict[str, Any]:
    return {"items": auth.read_audit(500)}


GET = {"settings": get_settings, "audit": audit}
POST = {"settings": set_settings, "password": password, "account_add": account_add, "account_delete": account_delete, "power": power}
