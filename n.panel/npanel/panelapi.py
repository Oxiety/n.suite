"""Настройки самой панели: учётные записи панели, пароль, тема, параметры, журнал действий."""
from __future__ import annotations

from typing import Any, Dict

from . import __version__, auth, config
from .util import ApiError, need, opt

THEMES = ("nui", "xp", "classic")


def get_settings(q: dict) -> Dict[str, Any]:
    cfg = config.load()
    return {"config": cfg, "accounts": auth.list_users(), "keys": {u: auth.list_keys(u) for u in auth.list_users()}, "version": __version__, "themes": list(THEMES)}


def set_settings(body: dict, ctx) -> Dict[str, Any]:
    cfg = config.load()
    if "theme" in body:
        if body["theme"] not in THEMES:
            raise ApiError("Неизвестная тема.")
        cfg["theme"] = body["theme"]
    for key, lo, hi, what in (("idle_minutes", 1, 1440, "Простой: от 1 минуты до суток."), ("leave_seconds", 15, 3600, "После закрытия вкладки: от 15 секунд до часа.")):
        if key in body:
            try:
                v = float(body[key])
            except (TypeError, ValueError):
                raise ApiError(what)
            if not lo <= v <= hi:
                raise ApiError(what)
            cfg[key] = v
    if "allow_password" in body:
        if not body["allow_password"] and not auth.has_keys():
            raise ApiError("Сначала добавьте ключ SSH, иначе войти будет нельзя.", 409)
        cfg["allow_password"] = bool(body["allow_password"])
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


def key_add(body: dict, ctx) -> Dict[str, Any]:
    name = need(body, "name")
    if name not in auth.list_users():
        raise ApiError("Нет такой учётной записи панели.", 404)
    err = auth.add_key(name, need(body, "key"))
    if err:
        raise ApiError(err)
    ctx.audit("panel-key-add", name)
    return {"ok": True, "keys": auth.list_keys(name)}


def key_del(body: dict, ctx) -> Dict[str, Any]:
    name = need(body, "name")
    try:
        idx = int(body.get("index"))
    except (TypeError, ValueError):
        raise ApiError("Нужен номер ключа.")
    if not config.load().get("allow_password", True) and sum(len(auth.list_keys(u)) for u in auth.list_users()) <= 1:
        raise ApiError("Это последний ключ, а вход по паролю отключён: удаление закроет доступ.", 409)
    err = auth.del_key(name, idx)
    if err:
        raise ApiError(err)
    ctx.audit("panel-key-delete", f"{name} #{idx + 1}")
    return {"ok": True, "keys": auth.list_keys(name)}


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
POST = {"settings": set_settings, "password": password, "account_add": account_add, "account_delete": account_delete, "key_add": key_add, "key_del": key_del, "power": power}
