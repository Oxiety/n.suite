"""Бот «Сайт» (внутренний id «northling») — загрузка артов, фото и музыки на сайт в пару нажатий, без админки.

Что умеет менять: data/arts.json, data/photos.json, data/music.json и картинки в img/uploads/.
Тексты сайта (data/site.json и остальные) бот НЕ трогает — это сделано намеренно, список путей зашит ниже.
Каждая загрузка — один атомарный коммит (картинка + JSON вместе), как в админке, так что Vercel собирает сайт один раз.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import os
import random
import re
import string
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

from .. import core, deps
from ..bot import Bot
from ..tg import TgError, TgNetError, esc, kb

GH = os.environ.get("NBOTS_GITHUB_API", "https://api.github.com")
MEDIA_DIR = "img/uploads"
WRITABLE_JSON = {"arts": "data/arts.json", "photos": "data/photos.json", "music": "data/music.json"}   # только эти
IMG_EXT = {"jpg", "jpeg", "png", "gif", "webp", "avif", "bmp"}
KIND = {"arts": ("🎨", "арт", "Арт"), "photos": ("📷", "фотка", "Фотка")}
FIELDS = [("title", "Название"), ("alt", "Описание"), ("date", "Дата"), ("location", "Место"), ("caption", "Подпись")]
PAGE = 6
MAX_SIDE = 2400        # как в админке: большие картинки ужимаются (нужен Pillow, без него заливаем как есть)


class GhError(Exception):
    def __init__(self, code: int, msg: str) -> None:
        super().__init__(f"GitHub {code}: {msg}")
        self.code = code


# — мелочи —
def dumps(obj: Any) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def parse_date(text: str, today: dt.date) -> Optional[str]:
    """Принимает «сегодня», «вчера», 28.11, 28.11.26, 28.11.2026, 2026-11-28. Возвращает ДД.ММ.ГГГГ."""
    t = text.strip().lower()
    try:
        if t in ("сегодня", "сег", "today"):
            d = today
        elif t in ("вчера", "yesterday"):
            d = today - dt.timedelta(days=1)
        elif re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", t):
            d = dt.date(*map(int, t.split("-")))
        else:
            m = re.fullmatch(r"(\d{1,2})[./-](\d{1,2})(?:[./-](\d{2}|\d{4}))?", t)
            if not m:
                return None
            y = int(m.group(3)) if m.group(3) else today.year
            d = dt.date(y + 2000 if y < 100 else y, int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None
    return d.strftime("%d.%m.%Y")


def media_name(ext: str) -> str:
    now = dt.datetime.now()
    rnd = "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(5))
    return f"{now:%Y-%m-%d-%H%M%S}{now.microsecond // 1000:03d}-{rnd}.{ext}"


def shrink(data: bytes, ext: str) -> bytes:
    """Ужать длинную сторону до MAX_SIDE, если установлен Pillow. Иначе вернуть как есть."""
    try:
        import io
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        if max(im.size) <= MAX_SIDE or getattr(im, "is_animated", False):
            return data
        im.thumbnail((MAX_SIDE, MAX_SIDE))
        out = io.BytesIO()
        fmt = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG", "webp": "WEBP"}.get(ext)
        if not fmt:
            return data
        im.save(out, fmt, **({"quality": 90} if fmt in ("JPEG", "WEBP") else {}))
        return out.getvalue()
    except Exception:  # noqa: BLE001
        return data


def media_of(msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Картинка из сообщения: фото (сжатое Телеграмом) или документ-картинка (оригинал)."""
    if msg.get("photo"):
        f = msg["photo"][-1]
        return {"id": f["file_id"], "ext": "jpg", "size": f.get("file_size", 0)}
    d = msg.get("document")
    if d:
        name = d.get("file_name") or ""
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if not ext and str(d.get("mime_type", "")).startswith("image/"):
            ext = str(d["mime_type"]).split("/")[1].replace("jpeg", "jpg")
        return {"id": d["file_id"], "ext": ext, "size": d.get("file_size", 0), "doc": True}
    return None


class Northling(Bot):
    id = "northling"
    title = "Сайт"
    COMMANDS = [("menu", "показать кнопки"), ("art", "залить арт"), ("photo", "залить фотку"),
                ("music", "добавить музыку"), ("edit", "править описания и даты"), ("id", "мой Telegram ID")]
    MENU = [["🎨 Арт", "📷 Фотка", "🎵 Музыка"], ["✏️ Править", "⚙️ Статус"]]
    BUTTONS = {"🎨 Арт": "cmd_art", "📷 Фотка": "cmd_photo", "🎵 Музыка": "cmd_music",
               "✏️ Править": "cmd_edit", "⚙️ Статус": "cmd_status"}
    PLACEHOLDER = "Или сразу отправьте картинку"
    WELCOME = ("Заливаю на сайт арты, фотки и музыку — без админки.\n"
               "Нажмите кнопку или просто отправьте картинку 👇.\n"
               "<i>Тексты и заголовки сайта отсюда не меняются.</i>")

    # — настройки —
    def site_link(self, kind: str) -> str:
        return f": {esc(self.site)}/{kind}" if self.site else ""

    @property
    def repo(self) -> str:
        return str(self.cfg.opt("repo", ""))

    @property
    def branch(self) -> str:
        return str(self.cfg.opt("branch", "main"))

    @property
    def site(self) -> str:
        return str(self.cfg.opt("site_url", "")).rstrip("/")

    @property
    def new_first(self) -> bool:
        return str(self.cfg.opt("new_first", "no")).lower() in ("yes", "y", "да", "true", "1")

    def today(self) -> dt.date:
        try:
            from zoneinfo import ZoneInfo
            return dt.datetime.now(ZoneInfo(str(self.cfg.opt("tz", core.system_tz_name())))).date()
        except Exception:  # noqa: BLE001
            return dt.date.today()

    # — GitHub —
    def gh(self, method: str, path: str, body: Optional[Dict[str, Any]] = None, raw: bool = False) -> Any:
        if not path.startswith("/user") and not self.repo:
            raise GhError(0, "не указан репозиторий сайта. Задайте его: sudo nbots, затем бот «Сайт», кнопка C (настроить)")
        url = GH + path if path.startswith("/user") else f"{GH}/repos/{self.repo}/{path.lstrip('/')}"
        req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, method=method, headers={
            "Authorization": "Bearer " + str(self.cfg.opt("github_token", "")),
            "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "n.bots-northling/1.1", "Content-Type": "application/json"})
        try:
            with self.tg.opener.open(req, timeout=60) as r:
                data = r.read()
                if raw:
                    return data
                return json.loads(data.decode("utf-8")) if data else {}
        except urllib.error.HTTPError as e:
            try:
                m = json.loads(e.read().decode()).get("message", "")
            except Exception:  # noqa: BLE001
                m = e.reason
            raise GhError(e.code, str(m))
        except (urllib.error.URLError, OSError) as e:
            raise GhError(0, str(e))

    def commit(self, message: str, files: Dict[str, bytes],
               edits: Dict[str, Callable[[Any], Any]]) -> str:
        """Один коммит: новые файлы (путь→байты) + правки JSON (ключ из WRITABLE_JSON → функция obj→obj)."""
        for p in files:
            if not p.startswith(MEDIA_DIR + "/") or ".." in p:
                raise GhError(0, f"запись в {p} запрещена")
        for k in edits:
            if k not in WRITABLE_JSON:
                raise GhError(0, f"правка {k} запрещена")
        blobs = {p: self.gh("POST", "git/blobs", {"content": base64.b64encode(b).decode(), "encoding": "base64"})["sha"]
                 for p, b in files.items()}
        last: Optional[GhError] = None
        for _ in range(3):                                   # если админка закоммитила параллельно — перечитываем и повторяем
            head = self.gh("GET", f"git/ref/heads/{urllib.parse.quote(self.branch)}")["object"]["sha"]
            base_tree = self.gh("GET", f"git/commits/{head}")["tree"]["sha"]
            entries = [{"path": p, "mode": "100644", "type": "blob", "sha": s} for p, s in blobs.items()]
            for key, fn in edits.items():
                path = WRITABLE_JSON[key]
                try:
                    cur = json.loads(self.gh("GET", f"contents/{path}?ref={head}", raw=True).decode("utf-8"))
                except GhError as e:
                    if e.code != 404:
                        raise
                    cur = {}
                new = self.gh("POST", "git/blobs", {"content": base64.b64encode(dumps(fn(cur))).decode(), "encoding": "base64"})["sha"]
                entries.append({"path": path, "mode": "100644", "type": "blob", "sha": new})
            tree = self.gh("POST", "git/trees", {"base_tree": base_tree, "tree": entries})["sha"]
            c = self.gh("POST", "git/commits", {"message": message, "tree": tree, "parents": [head]})["sha"]
            try:
                self.gh("PATCH", f"git/refs/heads/{urllib.parse.quote(self.branch)}", {"sha": c})
                return c
            except GhError as e:
                if e.code not in (409, 422):
                    raise
                last = e
        raise last or GhError(0, "не удалось записать коммит")

    def read_data(self, key: str) -> Dict[str, Any]:
        try:
            return json.loads(self.gh("GET", f"contents/{WRITABLE_JSON[key]}?ref={self.branch}", raw=True).decode("utf-8"))
        except GhError as e:
            if e.code == 404:
                return {}
            raise

    def tg_file(self, file_id: str) -> bytes:
        return self.tg.download(self.tg.get_file(file_id)["file_path"])

    # — вход в мастера —
    def cmd_art(self, msg: Dict[str, Any], args: str) -> None:
        self.start_upload(msg, "arts")

    def cmd_photo(self, msg: Dict[str, Any], args: str) -> None:
        self.start_upload(msg, "photos")

    def start_upload(self, msg: Dict[str, Any], kind: str) -> None:
        chat, user = msg["chat"]["id"], msg["from"]["id"]
        ic, word, _ = KIND[kind]
        self.prompt(chat, user, {"flow": "draft", "kind": kind, "f": {}}, "img",
                    f"<b>Новый{'ая' if kind == 'photos' else ''} {word}</b>\nОтправьте картинку.\n"
                    f"<i>Лучше отправлять «как файл» (скрепка → Файл): так картинка не сжимается.</i>")

    def prompt(self, chat: int, user: int, st: Dict[str, Any], step: str, text: str,
               rows: Optional[List[List[Tuple[str, str]]]] = None) -> None:
        st["step"] = step
        self.state[user] = st
        self.say(chat, text, kb((rows or []) + [[("✖️ Отмена", "x:cancel")]]))

    # — входящие сообщения —
    def on_message(self, msg: Dict[str, Any]) -> None:
        chat, user = msg["chat"]["id"], msg["from"]["id"]
        m = media_of(msg)
        if not m:
            self.home(chat, "Нажмите кнопку внизу или отправьте картинку 👇")
            return
        if not self.check_media(chat, m):
            return
        st = {"flow": "draft", "kind": None, "f": {}, "file": m}
        self.prompt(chat, user, st, "kind", "Куда добавить?",
                    [[("🎨 Арт", "nk:arts"), ("📷 Фотка", "nk:photos")], [("🎵 Обложка альбома", "nk:cover")]])

    def check_media(self, chat: int, m: Dict[str, Any]) -> bool:
        if m["ext"] not in IMG_EXT:
            self.say(chat, "❌ Это не картинка, которую покажет браузер. Нужны JPG, PNG, WEBP или GIF.\n"
                           "<i>Файл HEIC сначала переведите в JPG.</i>")
            return False
        if m.get("size", 0) > 20 * 1024 * 1024:
            self.say(chat, "❌ Файл больше 20 МБ: Telegram не позволяет ботам скачивать такие файлы.")
            return False
        return True

    def on_state(self, msg: Dict[str, Any], st: Dict[str, Any]) -> None:
        chat, user = msg["chat"]["id"], msg["from"]["id"]
        text = (msg.get("text") or "").strip()
        step, flow = st.get("step"), st.get("flow")
        m = media_of(msg)
        if flow == "draft":
            if step == "img":
                if m and self.check_media(chat, m):
                    st["file"] = m
                    self.ask_field(chat, user, st, "title")
                elif not m:
                    self.say(chat, "Жду картинку 🖼 (или /cancel для отмены).")
                return
            if step and step.startswith("f:") and text:
                self.set_field(chat, user, st, step[2:], text)
                return
        elif flow == "edit" and step and step.startswith("f:") and text:
            self.apply_edit(chat, user, st, step[2:], text)
            return
        elif flow == "music":
            self.music_input(chat, user, st, text, m)
            return
        self.say(chat, "Сейчас жду нажатия кнопки под сообщением выше 👆 (или /cancel для отмены).")

    # — черновик арта / фотки —
    def ask_field(self, chat: int, user: int, st: Dict[str, Any], field: str) -> None:
        label = dict(FIELDS)[field]
        extra: List[List[Tuple[str, str]]] = []
        hint = ""
        if field == "date":
            hint = "\n<i>28.11, 28.11.2026, «сегодня», «вчера»</i>"
            extra.append([("📅 Сегодня", "dr:today")])
        extra.append([("⏭ Пропустить", "dr:skip")])
        self.prompt(chat, user, st, "f:" + field, f"✍️ <b>{label}</b>{hint}", extra)

    FLOW = ["title", "alt", "date"]

    def set_field(self, chat: int, user: int, st: Dict[str, Any], field: str, text: str) -> None:
        if field == "date":
            d = parse_date(text, self.today())
            if not d:
                self.say(chat, "Не удалось разобрать дату 🤔. Пример: <code>28.11.2026</code>")
                return
            text = d
        if text != "-":
            st["f"][field] = text
        self.after_field(chat, user, st, field)

    def after_field(self, chat: int, user: int, st: Dict[str, Any], field: str) -> None:
        if st.get("editing"):                                 # правка одного поля из карточки
            st.pop("editing")
            self.draft_card(chat, user, st)
            return
        i = self.FLOW.index(field) if field in self.FLOW else len(self.FLOW)
        if i + 1 < len(self.FLOW):
            self.ask_field(chat, user, st, self.FLOW[i + 1])
        else:
            self.draft_card(chat, user, st)

    def card_text(self, kind: str, f: Dict[str, str], head: str) -> str:
        lines = [f"<b>{head}</b>"]
        for k, label in FIELDS:
            lines.append(f"{label}: " + (esc(f[k]) if f.get(k) else "<i>—</i>"))
        return "\n".join(lines)

    def draft_card(self, chat: int, user: int, st: Dict[str, Any]) -> None:
        st["step"] = "preview"
        self.state[user] = st
        rows = [[("✅ Залить на сайт", "dr:ok")],
                [(f"✏️ {label}", "dr:f:" + k) for k, label in FIELDS[:3]],
                [(f"✏️ {label}", "dr:f:" + k) for k, label in FIELDS[3:]],
                [("✖️ Отмена", "x:cancel")]]
        self.say(chat, self.card_text(st["kind"], st["f"], "Проверьте и загрузите") +
                 f"\n\n📄 Файл: <code>.{esc(st['file']['ext'])}</code>", kb(rows))

    def publish_draft(self, chat: int, user: int, st: Dict[str, Any]) -> None:
        kind, f = st["kind"], dict(st["f"])
        self.say(chat, "⏳ Загружаю на сайт, подождите.")
        try:
            data = shrink(self.tg_file(st["file"]["id"]), st["file"]["ext"])
            name = media_name(st["file"]["ext"])
            item: Dict[str, Any] = {"title": f.get("title") or "Без названия", "image": f"/{MEDIA_DIR}/{name}"}
            for k in ("alt", "date", "location", "caption"):
                if f.get(k):
                    item[k] = f[k]
            first = self.new_first

            def add(cur: Any) -> Any:
                cur = cur if isinstance(cur, dict) else {}
                items = cur.setdefault("items", [])
                items.insert(0, item) if first else items.append(item)
                return cur
            c = self.commit(f"{kind}: добавлено «{item['title']}» (n.bots)", {f"{MEDIA_DIR}/{name}": data}, {kind: add})
        except GhError as e:
            self.say(chat, f"❌ {esc(e)}")
            return
        except (TgError, TgNetError) as e:
            self.say(chat, f"❌ Telegram: {esc(e)}")
            return
        self.state.pop(user, None)
        self.home(chat, f"✅ <b>Загружено.</b> {esc(item['title'])}\n"
                        f"Сайт обновится примерно через две минуты{self.site_link(kind)}.\n"
                        f"<a href=\"https://github.com/{esc(self.repo)}/commit/{c}\">коммит</a>")

    # — правка существующего —
    def cmd_edit(self, msg: Dict[str, Any], args: str) -> None:
        self.say(msg["chat"]["id"], "✏️ <b>Что правим?</b>",
                 kb([[("🎨 Арты", "ed:l:arts:0"), ("📷 Фотки", "ed:l:photos:0")]]))

    def edit_list(self, chat: int, user: int, kind: str, page: int, mid: Optional[int]) -> None:
        try:
            items = self.read_data(kind).get("items", [])
        except GhError as e:
            self.say(chat, f"❌ {esc(e)}")
            return
        order = list(reversed(range(len(items)))) if not self.new_first else list(range(len(items)))   # свежие сверху
        pages = max(1, (len(order) + PAGE - 1) // PAGE)
        page = max(0, min(page, pages - 1))
        self.state[user] = {"flow": "edit", "kind": kind, "step": "list",
                            "paths": [it.get("image", "") for it in items]}
        rows = []
        for idx in order[page * PAGE:(page + 1) * PAGE]:
            it = items[idx]
            rows.append([(f"{(it.get('title') or '—')[:34]} · {it.get('date', '')}".strip(" ·"), f"ed:i:{idx}")])
        nav = []
        if page > 0:
            nav.append(("◀️", f"ed:l:{kind}:{page - 1}"))
        nav.append((f"{page + 1}/{pages}", "ed:noop"))
        if page < pages - 1:
            nav.append(("▶️", f"ed:l:{kind}:{page + 1}"))
        rows.append(nav)
        rows.append([("✖️ Закрыть", "x:cancel")])
        text = f"<b>{'Арты' if kind == 'arts' else 'Фотки'}</b> — выберите, что править"
        if not items:
            text = "Здесь пока пусто."
        if mid:
            try:
                self.tg.edit_message(chat, mid, text, kb(rows))
                return
            except TgError:
                pass
        self.say(chat, text, kb(rows))

    def find_item(self, st: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
        cur = self.read_data(st["kind"])
        for it in cur.get("items", []):
            if it.get("image") == st["image"]:
                return cur, it
        return cur, None

    def edit_card(self, chat: int, user: int, st: Dict[str, Any], mid: Optional[int] = None) -> None:
        try:
            _, it = self.find_item(st)
        except GhError as e:
            self.say(chat, f"❌ {esc(e)}")
            return
        if it is None:
            self.say(chat, "Этот пункт уже изменён или удалён — откройте список заново.")
            return
        st["step"] = "card"
        self.state[user] = st
        rows = [[(f"✏️ {label}", "ed:f:" + k) for k, label in FIELDS[:3]],
                [(f"✏️ {label}", "ed:f:" + k) for k, label in FIELDS[3:]],
                [("🗑 Удалить", "ed:del"), ("⬅️← Назад", f"ed:l:{st['kind']}:0")],
                [("✖️ Закрыть", "x:cancel")]]
        text = self.card_text(st["kind"], it, "Правка") + f"\n\n<code>{esc(st['image'])}</code>"
        if mid:
            try:
                self.tg.edit_message(chat, mid, text, kb(rows))
                return
            except TgError:
                pass
        self.say(chat, text, kb(rows))

    def apply_edit(self, chat: int, user: int, st: Dict[str, Any], field: str, text: str) -> None:
        if field == "date":
            d = parse_date(text, self.today())
            if not d:
                self.say(chat, "Не удалось разобрать дату 🤔. Пример: <code>28.11.2026</code>")
                return
            text = d
        image = st["image"]

        def mut(cur: Any) -> Any:
            for it in (cur or {}).get("items", []):
                if it.get("image") == image:
                    if text == "-":
                        it.pop(field, None)
                    else:
                        it[field] = text
                    return cur
            raise GhError(0, "пункт не найден: возможно, его уже изменили")
        try:
            self.commit(f"{st['kind']}: правка поля {field} (n.bots)", {}, {st["kind"]: mut})
        except GhError as e:
            self.say(chat, f"❌ {esc(e)}")
            return
        self.say(chat, "✅ Сохранено.")
        self.edit_card(chat, user, st)

    def delete_item(self, chat: int, user: int, st: Dict[str, Any]) -> None:
        image = st["image"]

        def mut(cur: Any) -> Any:
            items = (cur or {}).get("items", [])
            left = [it for it in items if it.get("image") != image]
            if len(left) == len(items):
                raise GhError(0, "пункт не найден")
            cur["items"] = left
            return cur
        try:
            self.commit(f"{st['kind']}: удалён пункт (n.bots)", {}, {st["kind"]: mut})
        except GhError as e:
            self.say(chat, f"❌ {esc(e)}")
            return
        self.say(chat, "🗑 Удалено с сайта. <i>Файл картинки остался в репозитории.</i>")
        self.state.pop(user, None)

    # — музыка —
    def cmd_music(self, msg: Dict[str, Any], args: str) -> None:
        chat, user = msg["chat"]["id"], msg["from"]["id"]
        self.music_artists(chat, user)

    def music_artists(self, chat: int, user: int, mid: Optional[int] = None) -> None:
        keep = (self.state.get(user) or {}).get("cover_first")     # картинка, присланная первой, ждёт альбома
        try:
            arts = self.read_data("music").get("artists", [])
        except GhError as e:
            self.say(chat, f"❌ {esc(e)}")
            return
        self.state[user] = {"flow": "music", "step": "pick", "names": [a.get("name", "?") for a in arts]}
        if keep:
            self.state[user]["cover_first"] = keep
        rows = [[(a.get("name", "?")[:30], f"ma:{i}") for i, a in list(enumerate(arts))[j:j + 2]] for j in range(0, len(arts), 2)]
        rows += [[("➕ Новый исполнитель", "mn")], [("✖️ Закрыть", "x:cancel")]]
        text = "🎵 <b>Музыка</b> — выберите исполнителя"
        if mid:
            try:
                self.tg.edit_message(chat, mid, text, kb(rows))
                return
            except TgError:
                pass
        self.say(chat, text, kb(rows))

    def music_albums(self, chat: int, user: int, artist: str, mid: Optional[int] = None) -> None:
        keep = (self.state.get(user) or {}).get("cover_first")
        try:
            arts = self.read_data("music").get("artists", [])
        except GhError as e:
            self.say(chat, f"❌ {esc(e)}")
            return
        a = next((x for x in arts if x.get("name") == artist), None)
        albums = [al.get("title", "?") for al in (a or {}).get("albums", [])]
        self.state[user] = {"flow": "music", "step": "pick_album", "artist": artist, "albums": albums}
        if keep:
            self.state[user]["cover_first"] = keep
        rows = [[(al[:30] + f" ({len((a['albums'][i]).get('tracks', []))})", f"mb:{i}")] for i, al in enumerate(albums)]
        rows += [[("➕ Новый альбом", "mbn")], [("⬅️← Назад", "mback")], [("✖️ Закрыть", "x:cancel")]]
        text = f"🎵 <b>{esc(artist)}</b> — выберите альбом"
        if mid:
            try:
                self.tg.edit_message(chat, mid, text, kb(rows))
                return
            except TgError:
                pass
        self.say(chat, text, kb(rows))

    def music_tracks_prompt(self, chat: int, user: int, st: Dict[str, Any]) -> None:
        st["step"] = "tracks"
        self.state[user] = st
        n = len(st.get("tracks", []))
        rows = [[(f"✅ Залить ({n})", "mt:ok")]] if n else []
        cover = "\n🖼 Обложка альбома: " + ("<b>будет загружена</b>" if st.get("cover") else "<i>не задана — можно прислать картинку</i>")
        self.prompt(chat, user, st, "tracks",
                    f"🎵 <b>{esc(st['artist'])} — {esc(st['album'])}</b>{cover}\n\n"
                    "Отправьте треки, по одному в строке:\n<code>Название | https://example.com/track.mp3</code>\n"
                    "Можно списком или просто ссылкой: тогда я спрошу название." +
                    (f"\n\nВ очереди: <b>{n}</b>" if n else ""), rows)

    def music_input(self, chat: int, user: int, st: Dict[str, Any], text: str, m: Optional[Dict[str, Any]]) -> None:
        step = st.get("step")
        if step == "new_artist" and text:
            st["artist"] = text.strip()[:80]
            st["new_artist"] = True
            self.prompt(chat, user, st, "new_album", f"💿 Название первого альбома для <b>{esc(st['artist'])}</b>:")
        elif step == "new_album" and text:
            st["album"], st["tracks"], st["new_album"] = text.strip()[:100], [], True
            self.prompt(chat, user, st, "album_year", "📅 Год выхода альбома:", [[("⏭ Пропустить", "ms:skip")]])
        elif step == "album_year":
            st["year"] = text.strip()[:8] if text and text != "-" else ""
            self.music_tracks_prompt(chat, user, st)
        elif step == "title_for_url" and text:
            url = st["pending_urls"].pop(0)
            st["tracks"].append({"title": text.strip()[:150], "file": url})
            self.music_next_url(chat, user, st)
        elif step == "tracks":
            if m:
                if self.check_media(chat, m):
                    st["cover"] = m
                    self.music_tracks_prompt(chat, user, st)
                return
            self.music_parse(chat, user, st, text)
        else:
            self.say(chat, "Сейчас жду нажатия кнопки под сообщением выше 👆 (или /cancel для отмены).")

    def music_parse(self, chat: int, user: int, st: Dict[str, Any], text: str) -> None:
        added, bare = 0, []
        for line in text.splitlines():
            u = re.search(r"https?://\S+", line)
            if not u:
                continue
            url = u.group(0).rstrip(",;)")
            title = re.sub(r"^[\s|:–—-]+|[\s|:–—-]+$", "", line.replace(u.group(0), "")).strip()
            if title:
                st["tracks"].append({"title": title[:150], "file": url})
                added += 1
            else:
                bare.append(url)
        if not added and not bare:
            self.say(chat, "Ссылки не найдены 🤔 Формат: <code>Название | https://example.com/track.mp3</code>")
            return
        st["pending_urls"] = bare
        self.music_next_url(chat, user, st)

    def music_next_url(self, chat: int, user: int, st: Dict[str, Any]) -> None:
        if st.get("pending_urls"):
            self.prompt(chat, user, st, "title_for_url", f"✍️ Как назвать трек?\n<code>{esc(st['pending_urls'][0])}</code>")
        else:
            self.music_tracks_prompt(chat, user, st)

    def publish_music(self, chat: int, user: int, st: Dict[str, Any]) -> None:
        self.say(chat, "⏳ Загружаю на сайт, подождите.")
        artist, album, tracks = st["artist"], st["album"], list(st.get("tracks", []))
        files: Dict[str, bytes] = {}
        cover_path = ""
        try:
            if st.get("cover"):
                name = media_name(st["cover"]["ext"])
                files[f"{MEDIA_DIR}/{name}"] = shrink(self.tg_file(st["cover"]["id"]), st["cover"]["ext"])
                cover_path = f"/{MEDIA_DIR}/{name}"
            year = st.get("year", "")

            def mut(cur: Any) -> Any:
                cur = cur if isinstance(cur, dict) else {}
                arts = cur.setdefault("artists", [])
                a = next((x for x in arts if x.get("name") == artist), None)
                if a is None:
                    a = {"name": artist, "albums": []}
                    arts.append(a)
                al = next((x for x in a.setdefault("albums", []) if x.get("title") == album), None)
                if al is None:
                    al = {"title": album}
                    if year:
                        al["year"] = year
                    al["tracks"] = []
                    a["albums"].append(al)
                if cover_path:
                    al["cover"] = cover_path
                have = {t.get("file") for t in al.setdefault("tracks", [])}
                al["tracks"].extend(t for t in tracks if t["file"] not in have)
                return cur
            c = self.commit(f"music: {artist} — {album}, треков {len(tracks)} (n.bots)", files, {"music": mut})
        except GhError as e:
            self.say(chat, f"❌ {esc(e)}")
            return
        except (TgError, TgNetError) as e:
            self.say(chat, f"❌ Telegram: {esc(e)}")
            return
        self.state.pop(user, None)
        self.home(chat, f"✅ <b>Загружено.</b> {esc(artist)} — {esc(album)}: {len(tracks)} тр.\n"
                        f"Плеер обновится через пару минут.\n<a href=\"https://github.com/{esc(self.repo)}/commit/{c}\">коммит</a>")

    # — статус —
    def cmd_status(self, msg: Dict[str, Any], args: str) -> None:
        chat = msg["chat"]["id"]
        try:
            me = self.gh("GET", "/user")
            repo = self.gh("GET", "")
            can = (repo.get("permissions") or {}).get("push")
            na = len(self.read_data("arts").get("items", []))
            np_ = len(self.read_data("photos").get("items", []))
            nt = sum(len(al.get("tracks", [])) for a in self.read_data("music").get("artists", []) for al in a.get("albums", []))
        except GhError as e:
            self.say(chat, f"❌ {esc(e)}")
            return
        self.say(chat, f"⚙️ <b>Статус</b>\nТокен: <b>{esc(me.get('login'))}</b>\n"
                       f"Репозиторий: <code>{esc(self.repo)}</code> · <code>{esc(self.branch)}</code>\n"
                       f"Запись: {'✅ есть' if can else '❌ НЕТ: проверьте права токена'}\n\n"
                       f"🎨 артов: {na}  📷 фоток: {np_}  🎵 треков: {nt}\n"
                       f"Новые {'сверху' if self.new_first else 'снизу'} · Pillow: {'есть' if self.has_pillow() else 'нет, картинки загружаются без сжатия'}",
                 self.menu_markup())
        if not self.has_pillow():
            self.say(chat, "<i>" + esc(deps.hint("pillow")) + "</i>")

    @staticmethod
    def has_pillow() -> bool:
        try:
            import PIL  # noqa: F401
            return True
        except ImportError:
            return False

    # — кнопки под сообщениями —
    def on_callback(self, cb: Dict[str, Any]) -> None:
        data, m = cb.get("data", ""), cb["message"]
        chat, user, mid = m["chat"]["id"], cb["from"]["id"], m["message_id"]
        self.tg.answer_callback(cb["id"])
        st = self.state.get(user)
        try:
            self.route_callback(data, chat, user, mid, st)
        except GhError as e:
            self.say(chat, f"❌ {esc(e)}")
        except (TgError, TgNetError) as e:
            self.say(chat, f"❌ Telegram: {esc(e)}")

    def route_callback(self, data: str, chat: int, user: int, mid: int, st: Optional[Dict[str, Any]]) -> None:
        if data in ("ed:noop",):
            return
        if data.startswith("nk:") and st and st.get("flow") == "draft":           # выбор раздела для присланной картинки
            what = data[3:]
            if what == "cover":
                self.state[user] = {"flow": "music", "cover_first": st["file"]}
                self.music_artists(chat, user)
                return
            st["kind"] = what
            self.ask_field(chat, user, st, "title")
        elif data.startswith("dr:") and st and st.get("flow") == "draft":
            act = data[3:]
            step = st.get("step", "")
            if act == "ok":
                self.publish_draft(chat, user, st)
            elif act.startswith("f:"):
                st["editing"] = True
                self.ask_field(chat, user, st, act[2:])
            elif act == "today" and step == "f:date":
                self.set_field(chat, user, st, "date", "сегодня")
            elif act == "skip" and step.startswith("f:"):
                self.after_field(chat, user, st, step[2:])
        elif data.startswith("ed:"):
            self.route_edit(data, chat, user, mid, st)
        elif data.startswith(("ma:", "mn", "mb:", "mbn", "mt:", "ms:", "mback")):
            self.route_music(data, chat, user, mid, st)

    def route_edit(self, data: str, chat: int, user: int, mid: int, st: Optional[Dict[str, Any]]) -> None:
        p = data.split(":")
        if p[1] == "l":
            self.edit_list(chat, user, p[2], int(p[3]), mid)
        elif p[1] == "i" and st and st.get("flow") == "edit":
            idx = int(p[2])
            paths = st.get("paths", [])
            if 0 <= idx < len(paths):
                st["image"] = paths[idx]
                self.edit_card(chat, user, st, mid)
        elif p[1] == "f" and st and st.get("flow") == "edit" and st.get("image"):
            label = dict(FIELDS)[p[2]]
            hint = "\n<i>28.11, 28.11.2026, «сегодня», «вчера»</i>" if p[2] == "date" else ""
            self.prompt(chat, user, st, "f:" + p[2], f"✍️ <b>{label}</b>: отправьте новое значение{hint}\n<i>Чтобы очистить поле, отправьте «-».</i>")
        elif p[1] == "del" and st and st.get("image"):
            self.say(chat, "🗑  Убрать с сайта?", kb([[("Да, удалить", "ed:delok"), ("Нет", "ed:i:" + str(st["paths"].index(st["image"]) if st["image"] in st["paths"] else 0))]]))
        elif p[1] == "delok" and st and st.get("image"):
            self.delete_item(chat, user, st)

    def route_music(self, data: str, chat: int, user: int, mid: int, st: Optional[Dict[str, Any]]) -> None:
        if not st or st.get("flow") != "music":
            self.say(chat, "Сессия устарела. Нажмите «🎵 Музыка» заново.")
            return
        cover_first = st.get("cover_first")
        if data.startswith("ma:"):
            i = int(data[3:])
            names = st.get("names", [])
            if 0 <= i < len(names):
                self.music_albums(chat, user, names[i], mid)
        elif data == "mn":
            st["step"] = "new_artist"
            self.prompt(chat, user, st, "new_artist", "🎤 Как зовут исполнителя?")
        elif data == "mback":
            self.music_artists(chat, user, mid)
        elif data.startswith("mb:"):
            i = int(data[3:])
            albums = st.get("albums", [])
            if 0 <= i < len(albums):
                new = {"flow": "music", "artist": st["artist"], "album": albums[i], "tracks": []}
                if cover_first:
                    new["cover"] = cover_first
                self.music_tracks_prompt(chat, user, new)
        elif data == "mbn":
            new = {"flow": "music", "artist": st["artist"]}
            if cover_first:
                new["cover"] = cover_first
            self.prompt(chat, user, new, "new_album", f"💿 Название нового альбома у <b>{esc(st['artist'])}</b>:")
        elif data == "ms:skip" and st.get("step") == "album_year":
            st["year"] = ""
            self.music_tracks_prompt(chat, user, st)
        elif data == "mt:ok" and st.get("step") == "tracks":
            if st.get("tracks") or st.get("cover"):
                self.publish_music(chat, user, st)
