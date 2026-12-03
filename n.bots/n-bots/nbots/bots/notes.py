"""Заметки: кинул мысль, файл или голосовое — оно сохранено; можно напомнить («завтра в 9», «каждый понедельник в 10»).

Текст хранится на вашем VPS (/var/lib/n-bots/notes/notes.json), файлы и фото — как ссылки на Telegram (file_id): сами файлы остаются в Telegram.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from .. import core
from ..bot import Bot, log
from ..tg import TgError, TgNetError, esc, kb
from ..when import describe_repeat, human, next_repeat, parse_when

PAGE = 8
ATTACH = {"photo": "🖼 фото", "document": "📎 файл", "voice": "🎤 голосовое", "audio": "🎵 аудио", "video": "🎬 видео", "video_note": "⭕ кружок", "animation": "🎞 гифка"}
SEND = {"photo": ("sendPhoto", "photo"), "document": ("sendDocument", "document"), "voice": ("sendVoice", "voice"),
        "audio": ("sendAudio", "audio"), "video": ("sendVideo", "video"), "video_note": ("sendVideoNote", "video_note"),
        "animation": ("sendAnimation", "animation")}
TAG_RE = re.compile(r"(?<!\w)#([\w-]{1,24})", re.U)


class Store:
    """notes.json: атомарная запись, одна блокировка на все операции."""

    def __init__(self, bot_id: str) -> None:
        self.path = os.path.join(core.state_dir(bot_id), "notes.json")
        self.lock = threading.RLock()
        self.data: Dict[str, Any] = {"next": 1, "notes": []}
        try:
            with open(self.path, encoding="utf-8") as fh:
                d = json.load(fh)
            if isinstance(d, dict) and isinstance(d.get("notes"), list):
                self.data = d
        except (OSError, ValueError):
            pass

    def save(self) -> None:
        core.atomic_write(self.path, json.dumps(self.data, ensure_ascii=False), 0o600)

    def add(self, text: str, att: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        with self.lock:
            n = {"id": self.data["next"], "text": text, "tags": sorted(set(t.lower() for t in TAG_RE.findall(text))),
                 "ts": int(time.time()), "pin": False, "done": False, "att": att, "rem": None}
            self.data["next"] += 1
            self.data["notes"].append(n)
            self.save()
            return n

    def get(self, nid: int) -> Optional[Dict[str, Any]]:
        return next((n for n in self.data["notes"] if n["id"] == nid), None)

    def delete(self, nid: int) -> None:
        with self.lock:
            self.data["notes"] = [n for n in self.data["notes"] if n["id"] != nid]
            self.save()

    def all(self) -> List[Dict[str, Any]]:
        return list(self.data["notes"])


def title_of(n: Dict[str, Any], width: int = 40) -> str:
    t = re.sub(r"\s+", " ", n["text"]).strip() or (f"[{ATTACH.get((n.get('att') or {}).get('kind', ''), '📎 файл')}]")
    return t if len(t) <= width else t[:width - 1] + "…"


class Notes(Bot):
    id = "notes"
    title = "Заметки"
    COMMANDS = [("menu", "показать кнопки"), ("new", "новая заметка"), ("list", "все заметки"),
                ("reminders", "напоминания"), ("id", "мой Telegram ID")]
    MENU = [["➕ Новая", "📋 Заметки"], ["⏰ Напоминания", "🔎 Поиск"], ["🏷 Теги", "⚙️ Ещё"]]
    BUTTONS = {"➕ Новая": "cmd_new", "📋 Заметки": "cmd_list", "⏰ Напоминания": "cmd_reminders", "🔎 Поиск": "cmd_search",
               "🏷 Теги": "cmd_tags", "⚙️ Ещё": "cmd_more"}
    PLACEHOLDER = "Напишите заметку"
    tick_interval = 20

    PHRASES = {
        "welcome": ["Здравствуйте! Это блокнот 📝 : пишите сюда мысли, отправляйте фото, файлы и голосовые, и я всё сохраню.\n"
                    "Если написать «напомни завтра в 9 купить молоко», я ещё и напомню вовремя ⏰"],
        "saved": ["📝 Записано (№{id})", "📝 Готово, заметка сохранена (№{id})", "📝 Сохранено (№{id})"],
        "ask_new": ["Что записать? Подойдёт текст, фото, файл или голосовое. Теги добавляются через #, например #идеи."],
        "ask_when": ["⏰ Когда напомнить? Выберите кнопкой или напишите обычными словами:\n"
                     "<i>через 20 минут · завтра в 9 · в пятницу в 19:00 · 5.12 в 18:30 · каждый понедельник в 10</i>"],
        "when_fail": ["Не удалось понять  🤔 время. Попробуйте так: «через 30 минут», «завтра в 9», «в пятницу в 19:00» или «каждый день в 8:30»."],
        "rem_set": ["⏰ Напомню {when}."],
        "rem_set_rep": ["⏰ Буду напоминать {when}."],
        "fire": ["⏰ <b>Напоминаю!</b>"],
        "fire_late": ["⏰ <b>Напоминаю!</b> <i>(с опозданием на {late}: бот был недоступен)</i>"],
        "empty": ["Пока пусто. Напишите что-нибудь, и здесь появится заметка ✨"],
        "no_rem": ["Напоминаний нет. Откройте заметку и нажмите «⏰ Напомнить»."],
        "none_found": ["Ничего не найдено 🤷"],
        "ask_search": ["Что искать? Напишите слово или фразу."],
        "ask_edit": ["Отправьте новый текст заметки:"],
        "ask_tz": ["Отправьте часовой пояс, например <code>Europe/Berlin</code> или <code>America/New_York</code>:"],
        "tz_bad": ["Такой часовой пояс не найден. Формат: <code>Europe/Berlin</code>."],
        "deleted": ["🗑 Заметка удалена."], "done": ["✅ Отмечено как выполненное."],
    }

    def __init__(self, *a: Any, **k: Any) -> None:
        super().__init__(*a, **k)
        self.store = Store(self.id)
        self.lastq: Dict[int, List[int]] = {}
        self._media: set = set()
        self._search: Dict[int, List[Dict[str, Any]]] = {}

    def welcome(self) -> str:
        return self.v("welcome")

    # — время —
    def tz(self) -> ZoneInfo:
        for name in (self.prefs.get("tz"), self.cfg.opt("tz", core.system_tz_name()), "UTC"):
            try:
                return ZoneInfo(str(name))
            except Exception:  # noqa: BLE001
                continue
        return ZoneInfo("UTC")

    def now(self) -> dt.datetime:
        return dt.datetime.now(self.tz())

    def fmt_when(self, n: Dict[str, Any]) -> str:
        r = n.get("rem")
        if not r:
            return ""
        at = dt.datetime.fromtimestamp(r["at"], self.tz())
        base = human(at, self.now())
        return f"{base} ({describe_repeat(r['repeat'])})" if r.get("repeat") else base

    # — карточка заметки —
    def card_text(self, n: Dict[str, Any]) -> str:
        head = ("📌 " if n.get("pin") else "") + ("✅ " if n.get("done") else "")
        body = esc(n["text"]) if n["text"] else f"<i>[{ATTACH.get((n.get('att') or {}).get('kind', ''), '📎 файл')}] вложение без подписи</i>"
        lines = [f"{head}<b>№{n['id']}</b>\n{body}"]
        if n.get("tags"):
            lines.append("🏷 Теги: " + " ".join("#" + esc(t) for t in n["tags"]))
        if n.get("rem"):
            lines.append("⏰ Напоминание: " + esc(self.fmt_when(n)))
        lines.append("<i>создана " + dt.datetime.fromtimestamp(n["ts"], self.tz()).strftime("%d.%m.%Y %H:%M") + "</i>")
        return "\n".join(lines)[:1000]

    def card_markup(self, n: Dict[str, Any]) -> Dict[str, Any]:
        i = n["id"]
        return kb([[("⏰ Напомнить" if not n.get("rem") else "🔕 Снять напоминание", f"nr:{i}" if not n.get("rem") else f"nc:{i}"),
                    ("📍 Открепить" if n.get("pin") else "📌 Закрепить", f"np:{i}")],
                   [("✏️ Править", f"ne:{i}"), ("🏷 Теги", f"ng:{i}"), ("↩️← Вернуть" if n.get("done") else "✅ Готово", f"nd:{i}")],
                   [("🗑 Удалить", f"nx:{i}"), ("◀️ К списку", "l:0")]])

    def show_card(self, chat: int, n: Dict[str, Any], mid: Optional[int] = None) -> None:
        text, mk = self.card_text(n), self.card_markup(n)
        att = n.get("att")
        try:
            if mid:
                self.tg.call("editMessageCaption" if att and self._has_media(mid) else "editMessageText",
                             {"chat_id": chat, "message_id": mid, ("caption" if att and self._has_media(mid) else "text"): text,
                              "parse_mode": "HTML", "reply_markup": mk})
                return
        except (TgError, TgNetError):
            pass
        if att and att.get("kind") in SEND:
            method, field = SEND[att["kind"]]
            try:
                r = self.tg.call(method, {"chat_id": chat, field: att["file_id"], "caption": text, "parse_mode": "HTML", "reply_markup": mk})
                self._media.add(r.get("message_id") if isinstance(r, dict) else 0)
                return
            except (TgError, TgNetError) as exc:
                log(f"send attachment failed: {exc}")
        self.say(chat, text, mk)

    def _has_media(self, mid: int) -> bool:
        return mid in self._media

    # — приём сообщений —
    def on_message(self, msg: Dict[str, Any]) -> None:
        chat = msg["chat"]["id"]
        att = None
        for kind in ATTACH:
            if kind in msg:
                obj = msg[kind]
                fid = obj[-1]["file_id"] if kind == "photo" else obj.get("file_id")
                att = {"kind": kind, "file_id": fid, "name": (obj.get("file_name") if kind != "photo" else "") or ""}
                break
        text = (msg.get("text") or msg.get("caption") or "").strip()
        if not text and not att:
            return
        self.save_note(chat, text, att)

    def save_note(self, chat: int, text: str, att: Optional[Dict[str, str]]) -> None:
        reminder = None
        m = re.match(r"^\s*напомни(?:ть)?(?:\s+мне)?\s*[,:-]?\s*(.+)$", text, flags=re.I | re.S)
        if m:
            p = parse_when(m.group(1), self.now())
            if p.at:
                reminder, text = p, (p.rest or m.group(1))
        n = self.store.add(text, att)
        if reminder:
            self.set_reminder(n, reminder.at, reminder.repeat)
            key = "rem_set_rep" if reminder.repeat else "rem_set"
            self.say(chat, self.v("saved", id=n["id"]) + "\n" + self.v(key, when=esc(self.fmt_when(n))), self.card_markup(n))
        else:
            self.say(chat, self.v("saved", id=n["id"]), kb([[("⏰ Напомнить", f"nr:{n['id']}"), ("🏷 Теги", f"ng:{n['id']}"),
                                                              ("🗑 Удалить", f"nx:{n['id']}")]]))

    def set_reminder(self, n: Dict[str, Any], at: dt.datetime, repeat: Optional[Dict[str, Any]] = None) -> None:
        with self.store.lock:
            n["rem"] = {"at": int(at.timestamp()), "repeat": repeat, "sent": 0}
            self.store.save()

    # — кнопки меню —
    def cmd_new(self, msg: Dict[str, Any], args: str) -> None:
        if args.strip():
            self.save_note(msg["chat"]["id"], args.strip(), None)
        else:
            self.ask(msg["chat"]["id"], msg["from"]["id"], self.v("ask_new"), kind="new")

    def visible(self, flt: str = "") -> List[Dict[str, Any]]:
        out = [n for n in self.store.all() if not n.get("done")]
        return sorted(out, key=lambda n: (not n.get("pin"), -n["ts"]))

    def list_view(self, chat: int, ids: List[Dict[str, Any]], page: int, prefix: str, title: str, mid: Optional[int] = None) -> None:
        pages = max(1, (len(ids) + PAGE - 1) // PAGE)
        page = max(0, min(page, pages - 1))
        rows = []
        for n in ids[page * PAGE:(page + 1) * PAGE]:
            mark = ("📌 " if n.get("pin") else "") + ("⏰ " if n.get("rem") else "") + ("✅ " if n.get("done") else "")
            att = ("[" + ATTACH[(n.get("att") or {}).get("kind", "")] + "] ") if (n.get("att") or {}).get("kind", "") in ATTACH else ""
            rows.append([(f"{mark}{att}{title_of(n, 44)}".strip(), f"n:{n['id']}")])
        if pages > 1:
            nav = []
            if page > 0:
                nav.append(("◀️", f"{prefix}:{page - 1}"))
            nav.append((f"{page + 1}/{pages}", "noop"))
            if page < pages - 1:
                nav.append(("▶️", f"{prefix}:{page + 1}"))
            rows.append(nav)
        text = f"{title}\n<i>Всего: {len(ids)}</i>"
        if mid:
            try:
                self.tg.edit_message(chat, mid, text, kb(rows))
                return
            except TgError:
                pass
        self.say(chat, text, kb(rows))

    def cmd_list(self, msg: Dict[str, Any], args: str) -> None:
        items = self.visible()
        if not items:
            self.say(msg["chat"]["id"], self.v("empty"))
            return
        self.lastq[msg["chat"]["id"]] = [n["id"] for n in items]
        self.list_view(msg["chat"]["id"], items, 0, "l", "📋 <b>Заметки</b>")

    def reminders(self) -> List[Dict[str, Any]]:
        return sorted([n for n in self.store.all() if n.get("rem")], key=lambda n: n["rem"]["at"])

    def cmd_reminders(self, msg: Dict[str, Any], args: str) -> None:
        items = self.reminders()
        if not items:
            self.say(msg["chat"]["id"], self.v("no_rem"))
            return
        self.list_view(msg["chat"]["id"], items, 0, "lr", "⏰ <b>Напоминания</b>")

    def cmd_search(self, msg: Dict[str, Any], args: str) -> None:
        if args.strip():
            self.do_search(msg["chat"]["id"], args.strip())
        else:
            self.ask(msg["chat"]["id"], msg["from"]["id"], self.v("ask_search"), kind="search")

    def do_search(self, chat: int, q: str) -> None:
        ql = q.lower()
        found = [n for n in self.store.all() if ql in n["text"].lower() or ql.lstrip("#") in n.get("tags", [])]
        if not found:
            self.say(chat, self.v("none_found"))
            return
        found.sort(key=lambda n: -n["ts"])
        self.list_view(chat, found, 0, "ls", f"🔎 <b>«{esc(q[:30])}»</b>")
        self._search[chat] = found

    def tags(self) -> List[Tuple[str, int]]:
        cnt: Dict[str, int] = {}
        for n in self.store.all():
            for t in n.get("tags", []):
                cnt[t] = cnt.get(t, 0) + 1
        return sorted(cnt.items(), key=lambda x: (-x[1], x[0]))

    def cmd_tags(self, msg: Dict[str, Any], args: str) -> None:
        tg = self.tags()
        if not tg:
            self.say(msg["chat"]["id"], "Тегов пока нет. Добавьте в заметку слово с решёткой, например #идеи 🏷")
            return
        rows = [[(f"#{t} · {c}", f"lt:{t}:0")] for t, c in tg[:30]]
        self.say(msg["chat"]["id"], "🏷 <b>Теги</b>", kb(rows))

    def cmd_more(self, msg: Dict[str, Any], args: str) -> None:
        done = sum(1 for n in self.store.all() if n.get("done"))
        self.say(msg["chat"]["id"], f"⚙️ <b>Ещё</b>\nЧасовой пояс: <code>{esc(str(self.tz()))}</code>",
                 kb([[("✅ Выполненные", "ld:0"), ("📤 Экспорт в файл", "ex")],
                     [("🌍 Часовой пояс", "tz"), (f"🧹 Удалить выполненные ({done})", "cd")]]))

    # — ответы на вопросы —
    def on_state(self, msg: Dict[str, Any], st: Dict[str, Any]) -> None:
        user, chat = msg["from"]["id"], msg["chat"]["id"]
        text = (msg.get("text") or msg.get("caption") or "").strip()
        kind = st.get("kind")
        if kind == "new":
            self.state.pop(user, None)
            self.on_message(msg)
            return
        if not text:
            return
        if kind == "search":
            self.state.pop(user, None)
            self.do_search(chat, text)
        elif kind == "edit":
            n = self.store.get(st["id"])
            self.state.pop(user, None)
            if n:
                with self.store.lock:
                    n["text"] = text
                    n["tags"] = sorted(set(t.lower() for t in TAG_RE.findall(text)))
                    self.store.save()
                self.show_card(chat, n)
        elif kind == "tags":
            n = self.store.get(st["id"])
            self.state.pop(user, None)
            if n:
                new = [] if text.strip() == "-" else sorted(set(re.sub(r"[^\w-]", "", t.lower().lstrip("#"))[:24] for t in re.split(r"[\s,]+", text) if t.strip("#")))
                with self.store.lock:
                    n["tags"] = [t for t in new if t]
                    self.store.save()
                self.show_card(chat, n)
        elif kind == "when":
            n = self.store.get(st["id"])
            p = parse_when(text, self.now())
            if not p.at or not n:
                self.say(chat, self.v("when_fail"))
                return                                    # состояние оставляем — можно написать ещё раз
            self.state.pop(user, None)
            self.set_reminder(n, p.at, p.repeat)
            self.say(chat, self.v("rem_set_rep" if p.repeat else "rem_set", when=esc(self.fmt_when(n))), self.card_markup(n))
        elif kind == "tz":
            try:
                ZoneInfo(text)
            except Exception:  # noqa: BLE001
                self.say(chat, self.v("tz_bad"))
                return
            self.state.pop(user, None)
            self.prefs.set("tz", text)
            self.say(chat, f"Готово. Часовой пояс: <code>{esc(text)}</code> 🌍")

    # — нажатия —
    def on_callback(self, cb: Dict[str, Any]) -> None:
        d, m = cb.get("data", ""), cb["message"]
        chat, mid, user = m["chat"]["id"], m["message_id"], cb["from"]["id"]
        p = d.split(":")
        k = p[0]
        if k == "noop":
            self.tg.answer_callback(cb["id"])
            return
        n = self.store.get(int(p[1])) if len(p) > 1 and p[1].isdigit() and k not in ("l", "lr", "ls", "ld", "lt") else None
        self.tg.answer_callback(cb["id"])
        if k in ("l", "lr", "ls", "ld", "lt"):
            self.on_list(k, p, chat, mid)
        elif k == "n" and n:
            self.show_card(chat, n, None)
        elif k == "nr" and n:
            self.say(chat, self.v("ask_when"), kb([[("⏱ Через 10 минут", f"nq:{n['id']}:600"), ("⏱ Через час", f"nq:{n['id']}:3600")],
                                                  [("🌆 Сегодня 19:00", f"nt:{n['id']}:19"), ("🌅 Завтра 9:00", f"nm:{n['id']}")],
                                                  [("✏️ Ввести вручную", f"nw:{n['id']}")]]))
        elif k == "nq" and n:
            self.quick(chat, n, self.now() + dt.timedelta(seconds=int(p[2])))
        elif k == "nt" and n:
            at = self.now().replace(hour=int(p[2]), minute=0, second=0, microsecond=0)
            self.quick(chat, n, at if at > self.now() else at + dt.timedelta(days=1))
        elif k == "nm" and n:
            self.quick(chat, n, (self.now() + dt.timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0))
        elif k == "nw" and n:
            self.ask(chat, user, self.v("ask_when"), kind="when", id=n["id"])
        elif k == "nc" and n:
            with self.store.lock:
                n["rem"] = None
                self.store.save()
            self.show_card(chat, n, mid)
        elif k == "np" and n:
            with self.store.lock:
                n["pin"] = not n.get("pin")
                self.store.save()
            self.show_card(chat, n, mid)
        elif k == "nd" and n:
            with self.store.lock:
                n["done"] = not n.get("done")
                if n["done"]:
                    n["rem"] = None
                self.store.save()
            self.show_card(chat, n, mid)
        elif k == "ne" and n:
            self.ask(chat, user, self.v("ask_edit"), kind="edit", id=n["id"])
        elif k == "ng" and n:
            self.ask(chat, user, "Отправьте теги через пробел, например: <code>идеи работа</code>. Чтобы очистить, отправьте «-».", kind="tags", id=n["id"])
        elif k == "nx" and n:
            self.say(chat, f"Точно удалить заметку №{n['id']}?", kb([[("🗑 Да, удалить", f"ny:{n['id']}"), ("Нет", f"n:{n['id']}")]]))
        elif k == "ny":
            self.store.delete(int(p[1]))
            self.say(chat, self.v("deleted"))
        elif k == "rd" and n:                             # из напоминания: готово
            with self.store.lock:
                n["done"], n["rem"] = True, None
                self.store.save()
            self.edit_plain(chat, mid, self.v("done"))
        elif k == "rs" and n:                             # отложить
            self.set_reminder(n, self.now() + dt.timedelta(seconds=int(p[2])), None)
            self.edit_plain(chat, mid, "💤 Хорошо, напомню " + esc(self.fmt_when(n)) + ".")
        elif k == "rm" and n:
            self.set_reminder(n, (self.now() + dt.timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0), None)
            self.edit_plain(chat, mid, "🌅 Напомню " + esc(self.fmt_when(n)) + ".")
        elif k == "ex":
            self.export(chat)
        elif k == "tz":
            self.ask(chat, user, self.v("ask_tz"), kind="tz")
        elif k == "cd":
            with self.store.lock:
                before = len(self.store.data["notes"])
                self.store.data["notes"] = [x for x in self.store.data["notes"] if not x.get("done")]
                self.store.save()
            self.say(chat, f"🧹 Удалено выполненных: {before - len(self.store.data['notes'])}")

    def quick(self, chat: int, n: Dict[str, Any], at: dt.datetime) -> None:
        self.set_reminder(n, at.replace(second=0, microsecond=0), None)
        self.say(chat, self.v("rem_set", when=esc(self.fmt_when(n))), self.card_markup(n))

    def edit_plain(self, chat: int, mid: int, text: str) -> None:
        try:
            self.tg.edit_message(chat, mid, text, kb([]))
        except (TgError, TgNetError):
            self.say(chat, text)

    def on_list(self, k: str, p: List[str], chat: int, mid: int) -> None:
        if k == "l":
            self.list_view(chat, self.visible(), int(p[1]), "l", "📋 <b>Заметки</b>", mid)
        elif k == "lr":
            self.list_view(chat, self.reminders(), int(p[1]), "lr", "⏰ <b>Напоминания</b>", mid)
        elif k == "ls":
            self.list_view(chat, self._search.get(chat, []), int(p[1]), "ls", "🔎 <b>Результаты</b>", mid)
        elif k == "ld":
            done = sorted([n for n in self.store.all() if n.get("done")], key=lambda n: -n["ts"])
            if done:
                self.list_view(chat, done, int(p[1]), "ld", "✅ <b>Выполненные</b>", mid)
            else:
                self.say(chat, "Выполненных пока нет.")
        elif k == "lt":
            tag = p[1]
            items = sorted([n for n in self.store.all() if tag in n.get("tags", [])], key=lambda n: -n["ts"])
            self._search[chat] = items
            self.list_view(chat, items, int(p[2]), "ls", f"🏷 <b>#{esc(tag)}</b>", mid if int(p[2]) else None)

    def export(self, chat: int) -> None:
        lines = ["# Заметки", ""]
        for n in sorted(self.store.all(), key=lambda x: x["ts"]):
            when = dt.datetime.fromtimestamp(n["ts"], self.tz()).strftime("%Y-%m-%d %H:%M")
            lines += [f"## №{n['id']} · {when}" + (" · ✅" if n.get("done") else ""), n["text"] or "(вложение)", ""]
            if n.get("rem"):
                lines += [f"⏰ {self.fmt_when(n)}", ""]
        self.tg.send_document(chat, ("notes.md", "\n".join(lines).encode()), "📤 Все ваши заметки")

    # — напоминания —
    def tick(self) -> None:
        now = time.time()
        for n in self.store.all():
            r = n.get("rem")
            if not r or r.get("sent") or r["at"] > now:
                continue
            late = int(now - r["at"])
            txt = self.v("fire_late", late=self.human_late(late)) if late > 150 else self.v("fire")
            body = txt + "\n\n" + (esc(n["text"]) or "<i>вложение</i>")
            i = n["id"]
            mk = kb([[("✅ Готово", f"rd:{i}"), ("💤 +10 мин", f"rs:{i}:600")], [("💤 +1 час", f"rs:{i}:3600"), ("🌅 Завтра", f"rm:{i}")]])
            try:
                for uid in self.owners():
                    self.tg.send_message(uid, body, mk)
                    if n.get("att") and n["att"].get("kind") in SEND:
                        method, field = SEND[n["att"]["kind"]]
                        self.tg.call(method, {"chat_id": uid, field: n["att"]["file_id"]})
            except (TgError, TgNetError) as exc:
                log(f"reminder send failed: {exc}")
                continue                                   # не отметили отправленным — повторим на следующем тике
            with self.store.lock:
                if r.get("repeat"):
                    nxt = next_repeat(r["repeat"], dt.datetime.fromtimestamp(max(now, r["at"]), self.tz()))
                    r["at"], r["sent"] = int(nxt.timestamp()), 0
                else:
                    r["sent"] = int(now)
                self.store.save()

    @staticmethod
    def human_late(sec: int) -> str:
        if sec < 3600:
            return f"{sec // 60} мин"
        if sec < 86400:
            return f"{sec // 3600} ч"
        return f"{sec // 86400} дн"
