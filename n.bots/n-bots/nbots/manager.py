"""Интерактивный менеджер ботов (TUI на n.ui)."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from nui import term as ui

from . import custom, registry
from .core import BotConfig, TOKEN_RE, UNIT, have, mask, run
from .tg import Telegram, TgError, TgNetError
import nproxy


# — systemd —
def unit(bot_id: str) -> str:
    return UNIT.format(bot_id)


def status(bot_id: str) -> Dict[str, str]:
    if not have("systemctl"):
        return {"active": "n/a", "enabled": "n/a"}
    a = run(["systemctl", "is-active", unit(bot_id)]).out.strip() or "unknown"
    e = run(["systemctl", "is-enabled", unit(bot_id)]).out.strip() or "disabled"
    return {"active": a, "enabled": e}


def ctl(action: str, bot_id: str) -> "Any":
    if action in ("enable", "disable"):
        return run(["systemctl", action, "--now", unit(bot_id)], 60)
    return run(["systemctl", action, unit(bot_id)], 60)


def logs(bot_id: str, n: int = 200) -> List[str]:
    r = run(["journalctl", "-u", unit(bot_id), "-n", str(n), "--no-pager", "-o", "short-iso"], 20)
    return (r.out or r.err or "Журнал пуст.").splitlines()


# — строки списка —
def rows() -> List[Dict[str, Any]]:
    out = []
    for s in registry.all_specs():
        c = BotConfig.load(s.id)
        st = status(s.id)
        out.append({"id": s.id, "title": s.title, "desc": s.desc, "configured": c.configured,
                    "active": st["active"], "enabled": st["enabled"], "ids": len(c.allowed_ids)})
    return out


def state_text(r: Dict[str, Any]) -> str:
    if not r["configured"]:
        return "не настроен"
    return {"active": "работает", "inactive": "остановлен", "failed": "упал", "activating": "запуск"}.get(r["active"], r["active"])


def state_color(r: Dict[str, Any]):
    if not r["configured"]:
        return ui.C.dim
    return {"active": ui.C.ok, "failed": ui.C.bad}.get(r["active"], ui.C.warn)


# — мастер настройки —
def configure(term: "ui.Term", row: Optional[Dict[str, Any]]) -> None:
    if not row:
        return
    spec = registry.spec(row["id"])
    cfg = BotConfig.load(spec.id)
    data = cfg.data
    data.setdefault("options", {})
    tok = ui.prompt_text(term, f"{spec.title}: токен бота", "Токен от @BotFather" + (f" (сейчас {mask(cfg.token)}, Enter — оставить)" if cfg.token else ""),
                         default="", secret=True, allow_empty=bool(cfg.token),   # Enter = оставить текущий токен
                         validator=lambda v: None if (not v and cfg.token) or TOKEN_RE.match(v.strip()) else "Токен указан неверно (формат: 123456789:AA...)")
    if tok is None:
        return
    if tok.strip():
        data["token"] = tok.strip()
    # проверка токена
    try:
        me = ui.spinner(term, "Проверка токена", lambda: Telegram(data["token"]).get_me())
    except (TgError, TgNetError) as exc:
        ui.message(term, "Токен не принят", [str(exc), "", "Настройки не сохранены. Проверьте токен и доступ сервера к api.telegram.org."], "err")
        return
    default_ids = ",".join(str(i) for i in cfg.allowed_ids) or _known_ids()
    ids = ui.prompt_text(term, "Кому разрешён доступ", "Telegram ID через запятую (узнать ID можно командой /id в чате с ботом)",
                         default=default_ids,
                         validator=lambda v: None if all(p.strip().lstrip("-").isdigit() for p in v.split(",") if p.strip()) and v.strip() else "Только числа через запятую")
    if ids is None:
        return
    data["allowed_ids"] = [int(p) for p in ids.split(",") if p.strip()]
    for f in spec.fields:
        cur = str(data["options"].get(f.key, f.default))
        label = f.label + (f" — {f.hint}" if f.hint else "")
        if f.secret and cur:
            label += f" (сейчас {mask(cur)}, Enter — оставить)"
        # пусто допустимо у секретов («оставить как есть») и у необязательных полей («не задано»); обязательные пустыми не бывают
        has_value = bool(cur.strip())
        if f.required and not has_value:
            label += " (обязательно)"
        v = ui.prompt_text(term, spec.title, label, default="" if f.secret else cur, secret=f.secret,
                           allow_empty=not f.required or (f.secret and has_value),
                           validator=_field_validator(f, has_value))
        if v is None:
            return
        if v.strip() or not f.secret:
            data["options"][f.key] = v.strip()
    cfg.save()
    ui.message(term, "Сохранено", [f"Бот @{me.get('username')} настроен.", "Конфиг: " + cfg.path], "ok")
    if ui.confirm(term, ["Запустить бота сейчас и включить автозапуск?"], "Запуск"):
        r = ctl("enable", spec.id)
        ui.message(term, "Готово" if r.ok else "Ошибка", [r.text or "Запущен."], "ok" if r.ok else "err")


def _field_validator(f: "registry.Field", has_value: bool):
    """Проверка поля в мастере: обязательное не пусто, формат (check) соблюдается; пустое необязательное допустимо."""
    def validate(v: str) -> Optional[str]:
        v = v.strip()
        if not v:
            if f.required and not (f.secret and has_value):
                return "Это поле обязательно"
            return None
        return f.check(v) if f.check else None
    return validate


def _restart_active_bots() -> List[str]:
    restarted: List[str] = []
    for spec in registry.all_specs():
        if status(spec.id)["active"] == "active":
            result = ctl("restart", spec.id)
            restarted.append(f"{spec.id}: {'перезапущен' if result.ok else 'ошибка'}")
    return restarted


def configure_proxy(term: "ui.Term", disable: bool = False) -> None:
    current = nproxy.load_config()
    if disable:
        nproxy.save_config(nproxy.ProxyConfig())
        restarted = _restart_active_bots()
        ui.message(term, "Прокси отключён", ["Все боты снова будут подключаться напрямую."] + restarted, "ok")
        return
    host = ui.prompt_text(term, "HTTP-прокси", "Адрес сервера (без http://)", default=current.host)
    if host is None or not host.strip():
        return
    port = ui.prompt_text(term, "HTTP-прокси", "Порт", default=str(current.port or ""),
                          validator=lambda v: None if v.isdigit() and 1 <= int(v) <= 65535 else "Порт: число от 1 до 65535")
    if port is None:
        return
    username = ui.prompt_text(term, "Авторизация", "Логин (оставьте пустым, если авторизация не нужна)",
                              default=current.username, allow_empty=True)
    if username is None:
        return
    password = ui.prompt_text(term, "Авторизация", "Пароль (Enter — оставить прежний)", default="", secret=True,
                               allow_empty=True)
    if password is None:
        return
    secret = password if password else (current.password if username == current.username else "")
    cfg = nproxy.ProxyConfig(True, host.strip(), int(port), username.strip(), secret)
    try:
        ui.spinner(term, "Проверка прокси и Telegram", lambda: nproxy.test_proxy(cfg))
    except nproxy.ProxyError as exc:
        if not ui.confirm(term, [str(exc), "Сохранить настройки несмотря на ошибку проверки?"], "Проверка не пройдена"):
            return
    try:
        nproxy.save_config(cfg)
    except (OSError, nproxy.ProxyError) as exc:
        ui.message(term, "Не удалось сохранить прокси", [str(exc)], "err")
        return
    restarted = _restart_active_bots()
    ui.message(term, "Прокси сохранён", ["Настройка общая для всех Telegram-ботов."] + (restarted or ["Активных ботов нет; новые запуски уже будут использовать прокси."]), "ok")


def _known_ids() -> str:
    seen: List[int] = []
    for s in registry.all_specs():
        for i in BotConfig.load(s.id).allowed_ids:
            if i not in seen:
                seen.append(i)
    return ",".join(map(str, seen))


def _need(term: "ui.Term", row: Optional[Dict[str, Any]]) -> bool:
    if row and not row["configured"]:
        ui.message(term, "Сначала настройте бота", ["У этого бота нет токена. Нажмите C, чтобы настроить."], "warn")
        return False
    return bool(row)


def act_ctl(action: str, verb: str):
    def fn(term: "ui.Term", row: Optional[Dict[str, Any]]) -> None:
        if not _need(term, row):
            return
        r = ctl(action, row["id"])  # type: ignore[index]
        ui.message(term, verb, [r.text or "Выполнено."], "ok" if r.ok else "err")
    return fn


def act_logs(term: "ui.Term", row: Optional[Dict[str, Any]]) -> None:
    if row:
        ui.pager(term, f"Журнал: {row['title']}", logs(row["id"]), extra={"r": ("обновить", lambda: logs(row["id"]))},
                 start_bottom=True)


def act_test(term: "ui.Term", row: Optional[Dict[str, Any]]) -> None:
    if not _need(term, row):
        return
    cfg = BotConfig.load(row["id"])  # type: ignore[index]
    try:
        me = ui.spinner(term, "Проверка связи с Telegram", lambda: Telegram(cfg.token).get_me())
        ui.message(term, "Связь есть", [f"@{me.get('username')} · {me.get('first_name')}"], "ok")
    except (TgError, TgNetError) as exc:
        ui.message(term, "Нет связи", [str(exc)], "err")


def act_forget(term: "ui.Term", row: Optional[Dict[str, Any]]) -> None:
    if not row or not row["configured"]:
        return
    if ui.confirm(term, [f"Остановить бота «{row['title']}» и удалить его токен с сервера?"], "Удаление", danger=True):
        ctl("disable", row["id"])
        BotConfig.load(row["id"]).delete()
        ui.message(term, "Удалено", ["Настройки бота стёрты."], "ok")


def act_remove_custom(term: "ui.Term", row: Optional[Dict[str, Any]]) -> None:
    if not row or not custom.is_custom(row["id"]):
        ui.message(term, "Только для собственных ботов", ["Встроенных ботов удалить нельзя: можно только забыть токен (D)."], "warn")
        return
    if ui.confirm(term, [f"Удалить собственный бот «{row['title']}» целиком: службу, токен и скрипт?"], "Удаление", danger=True):
        ctl("disable", row["id"])
        BotConfig.load(row["id"]).delete()
        custom.remove(row["id"])
        ui.message(term, "Удалено", ["Бот стёрт."], "ok")


def add_bot(term: "ui.Term", row: Optional[Dict[str, Any]] = None) -> None:
    """Добавить свой бот: сначала описание, затем обычная настройка токена."""
    kind = ui.menu(term, "Новый бот", [
        ("simple", "Кнопки и ответы", "без кода: каждая кнопка отвечает заготовленным текстом"),
        ("script", "Свой Python-скрипт", "шаблон класса Custom(Bot) для любой логики")],
        subtitle=["Какого бота создать? Токен от @BotFather понадобится на следующем шаге."])
    if kind is None:
        return
    bot_id = ui.prompt_text(term, "Новый бот", "Короткое имя (латиница, для службы и команд)", default="",
                            validator=lambda v: custom.valid_id(v.strip()) or (
                                "Такой бот уже есть" if any(s.id == v.strip() for s in registry.all_specs()) else None))
    if bot_id is None:
        return
    title = ui.prompt_text(term, "Новый бот", "Название для списка", default=bot_id.strip(), allow_empty=True)
    if title is None:
        return
    try:
        d = custom.create(bot_id.strip(), title or bot_id.strip(), kind)
    except (ValueError, OSError) as exc:
        ui.message(term, "Не получилось", [str(exc)], "err")
        return
    lines = ["Описание: " + custom.path_json(d["id"])]
    if kind == "script":
        lines += ["Скрипт:   " + custom.path_py(d["id"]), "Правьте его и перезапускайте: sudo nbots restart " + d["id"]]
    else:
        lines += ["Кнопки и ответы находятся в этом JSON (поле buttons); после правки выполните: sudo nbots restart " + d["id"]]
    ui.message(term, "Бот создан", lines, "ok")
    configure(term, next((r for r in rows() if r["id"] == d["id"]), None))


def detail(r: Dict[str, Any]) -> List[str]:
    return [ui.kv("Бот", r["title"], 12), ui.kv("Описание", r["desc"], 12), ui.kv("Состояние", state_text(r), 12),
            ui.kv("Автозапуск", r["enabled"], 12), ui.kv("Доступ", f"{r['ids']} Telegram ID", 12)]


def run_app(term: "ui.Term") -> None:
    ui.list_view(
        term, "Боты",
        [ui.Col("Бот", "title", 18), ui.Col("Состояние", state_text, 14, color=state_color),
         ui.Col("Описание", "desc")],
        rows,
        [ui.Act("c", "настроить", configure), ui.Act("s", "старт", act_ctl("start", "Старт")),
         ui.Act("x", "стоп", act_ctl("stop", "Стоп")), ui.Act("r", "рестарт", act_ctl("restart", "Рестарт")),
         ui.Act("l", "журнал", act_logs), ui.Act("t", "проверка", act_test), ui.Act("d", "забыть токен", act_forget),
         ui.Act("a", "добавить бота", add_bot), ui.Act("k", "убрать свой", act_remove_custom)],
        detail=detail, refresh=3, on_enter=lambda t, r: configure(t, r),
        card=lambda r: (r["title"], state_text(r) + " · " + r["desc"], state_color(r)))
