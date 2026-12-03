"""Базовый класс бота: long polling, белый список ID, команды, колбэки, периодические задачи."""
from __future__ import annotations

import re
import signal
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from .core import BotConfig, Prefs
from .voice import Phrase, Voice
from .tg import Telegram, TgError, TgNetError, esc, kb, rkb


def log(msg: str) -> None:
    print(msg, flush=True)


_LEGACY_ICON = re.compile("[\U0001F000-\U0001FAFF\u2190-\u21FF\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF\ufe0f]+")


class Bot:
    id = "bot"
    title = "Бот"
    COMMANDS: List[Tuple[str, str]] = []          # (команда, описание) — попадает в меню Telegram
    tick_interval = 0                             # секунд; 0 — периодических задач нет
    PUBLIC = {"id", "start"}                      # команды, доступные и чужим (только безопасный ответ)
    MENU: List[List[str]] = []                    # постоянная клавиатура: строки подписей кнопок
    BUTTONS: Dict[str, str] = {}                  # подпись кнопки -> имя метода (cmd_*), вызывается как fn(msg, "")
    PLACEHOLDER = ""                              # подсказка в поле ввода
    WELCOME = "Выберите действие кнопкой внизу 👇"
    PHRASES: Dict[str, Phrase] = {}               # фразы бота (см. voice.py); общие берутся из voice.BASE

    def __init__(self, cfg: BotConfig, tg: Telegram) -> None:
        self.cfg, self.tg = cfg, tg
        self.stop = threading.Event()
        self._offset = 0
        self._last_tick = 0.0
        self._denied: Dict[int, float] = {}
        self.state: Dict[int, Dict[str, Any]] = {}   # диалоговое состояние: кто что сейчас вводит
        self.prefs = Prefs(self.id)                  # то, что бот меняет сам из чата
        self.v = Voice(self.PHRASES, self.uwu_on())

    # — права —
    def allowed(self, user_id: int) -> bool:
        return user_id in self.cfg.allowed_ids

    def uwu_on(self) -> bool:
        return False

    def refresh_voice(self) -> None:
        self.v = Voice(self.PHRASES, self.uwu_on())

    def owners(self) -> List[int]:
        return self.cfg.allowed_ids

    # — отправка —
    def say(self, chat_id: int, text: str, markup: Optional[Dict[str, Any]] = None, preview: bool = False,
            silent: bool = False) -> Optional[Dict[str, Any]]:
        try:
            return self.tg.send_message(chat_id, text, markup, preview, silent=silent)
        except (TgError, TgNetError) as exc:
            log(f"send_message failed: {exc}")
            return None

    def menu_markup(self) -> Optional[Dict[str, Any]]:
        return rkb(self.MENU, self.PLACEHOLDER) if self.MENU else None

    def home(self, chat_id: int, text: Optional[str] = None) -> None:
        """Показать главное меню (постоянная клавиатура)."""
        self.say(chat_id, text or self.WELCOME, self.menu_markup())

    def ask(self, chat_id: int, user: int, prompt: str, markup: Optional[Dict[str, Any]] = None, **state: Any) -> None:
        """Задать вопрос и запомнить, что следующее сообщение — ответ на него."""
        self.state[user] = state
        rows = list((markup or {}).get("inline_keyboard", []))
        rows.append([{"text": "✖️ Отмена", "callback_data": "x:cancel"}])
        self.say(chat_id, prompt, {"inline_keyboard": rows})

    def notify_owners(self, text: str, silent: bool = False, markup: Optional[Dict[str, Any]] = None) -> None:
        for uid in self.owners():
            self.say(uid, text, markup, silent=silent)

    # — разбор апдейтов —
    def handle_update(self, upd: Dict[str, Any]) -> None:
        try:
            if "message" in upd:
                self._on_message(upd["message"])
            elif "callback_query" in upd:
                self._on_callback(upd["callback_query"])
        except (TgError, TgNetError) as exc:
            log(f"telegram error: {exc}")
        except Exception as exc:  # noqa: BLE001
            log(f"handler error: {type(exc).__name__}: {exc}")

    def _on_message(self, msg: Dict[str, Any]) -> None:
        user = (msg.get("from") or {}).get("id", 0)
        chat = (msg.get("chat") or {}).get("id", 0)
        if (msg.get("chat") or {}).get("type") != "private":
            return                                   # боты работают только в личке
        text = (msg.get("text") or msg.get("caption") or "").strip()
        cmd, args = "", ""
        if text.startswith("/"):
            head, _, args = text.partition(" ")
            cmd = head[1:].split("@")[0].lower()
            args = args.strip()
        if not self.allowed(user):
            self._denied_reply(chat, user, cmd)
            return
        if cmd:
            self.state.pop(user, None)
            fn = getattr(self, "cmd_" + cmd, None)
            log(f"cmd /{cmd} from {user}")
            if fn:
                fn(msg, args)
            else:
                self.say(chat, self.v("unknown_cmd"))
            return
        legacy = _LEGACY_ICON.sub("", text).strip() if _LEGACY_ICON.search(text) else ""
        if legacy in self.BUTTONS:                    # старая клавиатура с иконками в подписях продолжает работать
            text = legacy
        if text in self.BUTTONS:                      # нажата кнопка меню — сбрасывает любой незаконченный ввод
            self.state.pop(user, None)
            log(f"button {text!r} from {user}")
            getattr(self, self.BUTTONS[text])(msg, "")
            return
        if user in self.state:
            self.on_state(msg, self.state[user])
            return
        self.on_message(msg)

    def _denied_reply(self, chat: int, user: int, cmd: str) -> None:
        if cmd in self.PUBLIC:
            now = time.time()
            if now - self._denied.get(user, 0) > 30:
                self._denied[user] = now
                self.say(chat, self.v("private", user=user))
        else:
            log(f"denied message from {user}")

    def _on_callback(self, cb: Dict[str, Any]) -> None:
        user = (cb.get("from") or {}).get("id", 0)
        if not self.allowed(user):
            self.tg.answer_callback(cb["id"], "Нет доступа", True)
            return
        if cb.get("data") == "x:cancel":
            self.state.pop(user, None)
            self.tg.answer_callback(cb["id"], "Отменено")
            m = cb.get("message") or {}
            try:
                self.tg.edit_message(m["chat"]["id"], m["message_id"], self.v("cancelled"), kb([]))
            except (TgError, TgNetError, KeyError):
                pass
            return
        self.on_callback(cb)

    # — переопределяются ботами —
    def cmd_id(self, msg: Dict[str, Any], args: str) -> None:
        self.say(msg["chat"]["id"], f"Ваш Telegram ID: <code>{msg['from']['id']}</code>")

    def cmd_start(self, msg: Dict[str, Any], args: str) -> None:
        self.home(msg["chat"]["id"], f"<b>{esc(self.title)}</b>\n{self.welcome()}")

    def welcome(self) -> str:
        return self.WELCOME

    def cmd_menu(self, msg: Dict[str, Any], args: str) -> None:
        self.home(msg["chat"]["id"])

    def cmd_cancel(self, msg: Dict[str, Any], args: str) -> None:
        self.state.pop(msg["from"]["id"], None)
        self.home(msg["chat"]["id"], self.v("cancelled"))

    def cmd_help(self, msg: Dict[str, Any], args: str) -> None:
        self.cmd_start(msg, args)

    def on_state(self, msg: Dict[str, Any], st: Dict[str, Any]) -> None:
        """Ответ на вопрос, заданный через ask(). Переопределяется ботами."""
        self.state.pop(msg["from"]["id"], None)

    def on_message(self, msg: Dict[str, Any]) -> None:
        pass

    def on_callback(self, cb: Dict[str, Any]) -> None:
        self.tg.answer_callback(cb["id"])

    def tick(self) -> None:
        pass

    def on_start(self) -> None:
        pass

    def on_stop(self) -> None:
        pass

    # — цикл —
    def run(self) -> int:
        me = self.tg.get_me()
        log(f"{self.title}: @{me.get('username')} запущен, разрешённых ID: {len(self.cfg.allowed_ids)}")
        if not self.cfg.allowed_ids:
            log("ВНИМАНИЕ: белый список пуст — бот отвечает только на /id. Добавьте ID в настройках бота.")
        try:
            self.tg.set_commands(self.COMMANDS)
        except (TgError, TgNetError) as exc:
            log(f"setMyCommands: {exc}")
        self.on_start()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                signal.signal(sig, lambda *_: self.stop.set())
            except ValueError:
                pass
        backoff = 1
        poll = 10 if self.tick_interval else 25
        while not self.stop.is_set():
            if self.tick_interval and time.time() - self._last_tick >= self.tick_interval:
                self._last_tick = time.time()
                try:
                    self.tick()
                except Exception as exc:  # noqa: BLE001
                    log(f"tick error: {type(exc).__name__}: {exc}")
            try:
                updates = self.tg.get_updates(self._offset, poll)
                backoff = 1
            except TgError as exc:
                if exc.code == 401:
                    log("Токен недействителен (401). Остановка.")
                    return 78
                log(f"getUpdates: {exc}")
                self.stop.wait(backoff)
                backoff = min(backoff * 2, 60)
                continue
            except TgNetError as exc:
                log(f"сеть: {exc}")
                self.stop.wait(backoff)
                backoff = min(backoff * 2, 60)
                continue
            for u in updates:
                self._offset = max(self._offset, int(u["update_id"]) + 1)
                self.handle_update(u)
        try:
            self.on_stop()
        except Exception as exc:  # noqa: BLE001
            log(f"on_stop error: {type(exc).__name__}: {exc}")
        log("остановлен")
        return 0
