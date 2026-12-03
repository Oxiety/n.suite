"""n.music — обложки, тексты (ссылки) и аудио (поиск на YouTube через yt-dlp → mp3).

Аудио-часть сделана по мотивам стороннего бота refinderbot: поиск, страницы результатов, лимиты по длительности,
ротация скачанных файлов. Но без telebot/sqlite — только yt-dlp и ffmpeg, а доступ — по белому списку n.bots.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

from .. import core
from ..audio import DEFAULT_CACHE_MB, Engine, EngineError, redact, video_id
from ..bot import Bot, log as core_log
from ..tg import TgError, TgNetError, esc, kb

ITUNES = os.environ.get("NBOTS_ITUNES_API", "https://itunes.apple.com")
UA = {"User-Agent": "n.music/1.2 (+n.suite)"}

PAGE = 5                 # на странице
YT_URL = re.compile(r"(https?://)?(www\.|m\.|music\.)?(youtube\.com|youtu\.be|youtube-nocookie\.com)/\S+", re.I)


def http_json(url: str, opener: Optional[urllib.request.OpenerDirector] = None,
              headers: Optional[Dict[str, str]] = None, timeout: float = 15) -> Any:
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    op = opener.open if opener else urllib.request.urlopen
    with op(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def hires(url: str, size: int = 3000) -> str:
    return re.sub(r"/\d+x\d+(bb)?\.(jpg|png)$", f"/{size}x{size}bb.jpg", url)


def fmt_dur(sec: Any) -> str:
    try:
        m, s = divmod(int(sec), 60)
    except (TypeError, ValueError):
        return "?"
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class Music(Bot):
    id = "music"
    title = "n.music"
    COMMANDS = [("menu", "показать кнопки"), ("cover", "обложка альбома"), ("lyrics", "текст песни"),
                ("audio", "найти и скачать трек"), ("uwu", "uwu-режим вкл/выкл"), ("id", "мой Telegram ID")]
    MENU = [["🖼 Обложка", "📝 Текст"], ["🎧 Аудио", "🎀 uwu-режим"]]
    BUTTONS = {"🖼 Обложка": "cmd_cover", "📝 Текст": "cmd_lyrics", "🎧 Аудио": "cmd_audio", "🎀 uwu-режим": "cmd_uwu"}
    PLACEHOLDER = "Или просто напишите название"
    PHRASES = {
        "welcome": {"n": "Ищу обложки, ссылки на тексты и скачиваю треки.\nНажмите кнопку или просто напишите название: я спрошу, что с ним сделать 👇",
                    "u": "Приветик~ Я найду для вас обложки, тексты и треки, вам только сказать :3\nНажмите кнопочку или просто напишите название, я уже жду 👇 ♡"},
        "ask_cover": {"n": "🖼 <b>Обложка</b>\nНапишите исполнителя и альбом:\n<code>Daft Punk Discovery</code>",
                      "u": "🖼 <b>Обложка</b>\nНапишите, кого и что ищем~ UwU\n<code>Daft Punk Discovery</code>"},
        "ask_lyrics": {"n": "📝 <b>Текст песни</b>\nНапишите так:\n<code>Oasis - Live Forever</code>",
                       "u": "📝 <b>Текст песни</b>\nНапишите вот так, пожалуйста~ :3\n<code>Oasis - Live Forever</code>"},
        "ask_audio": {"n": "🎧 <b>Аудио</b>\nНапишите название трека или отправьте ссылку на YouTube:",
                      "u": "🎧 <b>Аудио</b>\nНапишите название трека или отправьте ссылочку на YouTube, я мигом~ ♡"},
        "what": {"n": "Что сделать с «<b>{text}</b>»?", "u": "Что сделаем с «<b>{text}</b>»? :3"},
        "pick": {"n": "🎧 <b>Выберите трек</b>", "u": "🎧 <b>Выбирайте, что вам по душе~</b> ♡"},
        "downloading": {"n": ["⏳ Скачиваю трек, это займёт немного времени.", "⏳ Уже достаю трек, подождите немного."], "u": ["⏳ Достаю для вас трек~ :3", "⏳ Секундочку, я старательно качаю UwU"]},
        "a_fail": {"n": "❌ Не получилось: {err}", "u": "❌ Не получилось ><: {err}"},
        "none": {"n": "Ничего не нашлось 🤷 Попробуйте написать иначе.", "u": "Ничего не нашлось >< Давайте попробуем написать иначе? :3"},
        "uwu_on": {"n": "🎀 Режим uwu включён.", "u": "🎀 Режим uwu включён!! Теперь я буду очень милым, и вы лучший пользователь на свете >:3 ♡"},
        "uwu_off": {"n": "Режим uwu выключен. Говорю как обычно 🙂", "u": "Ладно-ладно, выключаю uwu... вы всё равно мой любимый пользователь :3"},
    }

    def __init__(self, *a: Any, **k: Any) -> None:
        super().__init__(*a, **k)
        self.cache: Dict[str, Dict[str, Any]] = {}
        self.results: Dict[int, List[Dict[str, Any]]] = {}
        self.pending: Dict[int, str] = {}
        self._engine: Optional[Engine] = None
        self.prefs.defaults = {"uwu": str(self.cfg.opt("uwu", "no")).lower() in ("yes", "y", "true", "1", "on", "да")}
        self.refresh_voice()

    def uwu_on(self) -> bool:
        try:
            return bool(self.prefs.get("uwu", False))
        except AttributeError:            # вызывается из Bot.__init__ до создания prefs
            return False

    def welcome(self) -> str:
        return self.v("welcome")

    def cmd_uwu(self, msg: Dict[str, Any], args: str) -> None:
        on = not self.uwu_on()
        if args.strip().lower() in ("on", "вкл", "yes"):
            on = True
        elif args.strip().lower() in ("off", "выкл", "no"):
            on = False
        self.prefs.set("uwu", on)
        self.refresh_voice()
        self.say(msg["chat"]["id"], self.v("uwu_on" if on else "uwu_off"))

    def country(self) -> str:
        return str(self.cfg.opt("country", "ru")).lower()

    def itunes(self, entity: str, term: str, limit: int = 5) -> List[Dict[str, Any]]:
        q = urllib.parse.urlencode({"term": term, "entity": entity, "limit": limit, "country": self.country()})
        return http_json(f"{ITUNES}/search?{q}", self.tg.opener).get("results", [])

    # — ввод —
    def on_message(self, msg: Dict[str, Any]) -> None:
        text = (msg.get("text") or "").strip()
        chat = msg["chat"]["id"]
        if not text:
            return
        if YT_URL.search(text):
            self.audio_url(chat, YT_URL.search(text).group(0))
            return
        self.pending[chat] = text
        self.say(chat, self.v("what", text=esc(text[:80])),
                 kb([[("🖼 Обложка", "q:cover"), ("📝 Текст", "q:lyrics"), ("🎧 Аудио", "q:audio")]]))

    def on_state(self, msg: Dict[str, Any], st: Dict[str, Any]) -> None:
        user, chat = msg["from"]["id"], msg["chat"]["id"]
        text = (msg.get("text") or "").strip()
        if not text:
            self.say(chat, "Нужен текст: напишите название.")
            return
        self.state.pop(user, None)
        self.run_kind(st.get("kind", ""), chat, text)

    def run_kind(self, kind: str, chat: int, text: str) -> None:
        if kind == "cover":
            self.do_cover(chat, text)
        elif kind == "lyrics":
            self.do_lyrics(chat, text)
        elif kind == "audio":
            if YT_URL.search(text):
                self.audio_url(chat, YT_URL.search(text).group(0))
            else:
                self.audio_search(chat, text)

    def _cmd(self, kind: str, msg: Dict[str, Any], args: str) -> None:
        chat, user = msg["chat"]["id"], msg["from"]["id"]
        if args:
            self.run_kind(kind, chat, args)
        else:
            self.ask(chat, user, self.v("ask_" + kind), kind=kind)

    def cmd_cover(self, msg: Dict[str, Any], args: str) -> None:
        self._cmd("cover", msg, args)

    def cmd_lyrics(self, msg: Dict[str, Any], args: str) -> None:
        self._cmd("lyrics", msg, args)

    def cmd_audio(self, msg: Dict[str, Any], args: str) -> None:
        self._cmd("audio", msg, args)

    # — обложки —
    def do_cover(self, chat: int, term: str) -> None:
        try:
            res = [r for r in self.itunes("album", term) if r.get("artworkUrl100")]
        except Exception as exc:  # noqa: BLE001
            self.say(chat, f"❌ Поиск не удался: {esc(type(exc).__name__)}")
            return
        if not res:
            self.say(chat, self.v("none"))
            return
        if len(res) == 1:
            self.send_cover(chat, res[0])
            return
        rows = []
        for r in res:
            self.cache[f"{chat}:{r.get('collectionId')}"] = r
            rows.append([(f"{r.get('artistName', '?')} — {r.get('collectionName', '?')}"[:60], f"cv:{r.get('collectionId')}")])
        while len(self.cache) > 200:
            self.cache.pop(next(iter(self.cache)))
        self.say(chat, "🖼 <b>Какой именно альбом?</b>", kb(rows))

    def send_cover(self, chat: int, r: Dict[str, Any]) -> None:
        url = hires(r["artworkUrl100"])
        cap = f"💿 <b>{esc(r.get('collectionName', ''))}</b>\n{esc(r.get('artistName', ''))}"
        if r.get("releaseDate"):
            cap += f" · {esc(r['releaseDate'][:4])}"
        if r.get("primaryGenreName"):
            cap += f"\n<i>{esc(r['primaryGenreName'])}</i>"
        try:
            self.tg.send_photo(chat, url, cap)
            self.tg.send_document(chat, url, "Оригинал без сжатия")
        except (TgError, TgNetError):
            try:
                with self.tg.opener.open(urllib.request.Request(url, headers=UA), timeout=30) as resp:
                    data = resp.read()
                self.tg.send_document(chat, ("cover.jpg", data), cap)
            except Exception as exc:  # noqa: BLE001
                self.say(chat, f"❌ Не удалось получить картинку: {esc(type(exc).__name__)}")

    # — тексты (только ссылки: полный текст защищён авторским правом) —
    def do_lyrics(self, chat: int, args: str) -> None:
        artist, track = "", args
        if re.search(r"\s[-–—]\s", args):
            artist, track = re.split(r"\s+[-–—]\s+", args, maxsplit=1)
        try:
            songs = self.itunes("song", args, 1)
            if songs:
                artist, track = songs[0].get("artistName", artist), songs[0].get("trackName", track)
        except Exception:  # noqa: BLE001
            pass
        name = f"{artist} {track}".strip()
        rows = [[("🎵 Genius", "https://genius.com/search?q=" + urllib.parse.quote_plus(name)),
                 ("🔎 Google", "https://www.google.com/search?q=" + urllib.parse.quote_plus(name + " lyrics"))]]
        head = f"📝 <b>{esc(track or name)}</b>" + (f"\n{esc(artist)}" if artist else "")
        snippet = self.licensed_snippet(artist, track) if (artist and track) else ""
        self.say(chat, head + ("\n\n" + snippet if snippet else "\n\n<i>Полный текст защищён авторским правом, поэтому даю ссылки на источники.</i>"),
                 kb(rows))

    def licensed_snippet(self, artist: str, track: str) -> str:
        key = str(self.cfg.opt("musixmatch_key", ""))
        if not key:
            return ""
        try:
            q = urllib.parse.urlencode({"q_track": track, "q_artist": artist, "apikey": key})
            d = http_json("https://api.musixmatch.com/ws/1.1/matcher.lyrics.get?" + q, self.tg.opener)
            lyr = d["message"]["body"]["lyrics"]["lyrics_body"].split("*******")[0].strip()
            return "<i>" + esc("\n".join(lyr.splitlines()[:4])) + "</i>\n…"
        except Exception:  # noqa: BLE001
            return ""

    # — аудио —
    def engine(self) -> Engine:
        if self._engine is None:
            def proxy() -> str:
                try:
                    import nproxy
                    from nproxy.proxy import proxy_url
                    c = nproxy.load_config()
                    return proxy_url(c) if c.enabled else ""
                except Exception:  # noqa: BLE001
                    return ""
            self._engine = Engine(self.id, int(self.cfg.opt("cache_mb", DEFAULT_CACHE_MB) or DEFAULT_CACHE_MB),
                                  core.log if hasattr(core, "log") else print, proxy)
            self._engine.clean_tmp()
        return self._engine

    def audio_search(self, chat: int, query: str) -> None:
        threading.Thread(target=self._search_worker, args=(chat, query), daemon=True).start()   # главный цикл не блокируем

    def _search_worker(self, chat: int, query: str) -> None:
        self.tg.chat_action(chat)
        try:
            items, _ = self.engine().search(query)
        except EngineError as exc:
            self.say(chat, self.v("a_fail", err=esc(str(exc))))
            return
        except Exception as exc:  # noqa: BLE001
            self.say(chat, self.v("a_fail", err=esc(redact(f"{type(exc).__name__}: {exc}"))))
            return
        self.results[chat] = items
        self.audio_page(chat, 0)

    def audio_page(self, chat: int, page: int, edit_id: Optional[int] = None) -> None:
        items = self.results.get(chat, [])
        pages = max(1, (len(items) + PAGE - 1) // PAGE)
        page = max(0, min(page, pages - 1))
        rows = []
        for i in range(page * PAGE, min(len(items), (page + 1) * PAGE)):
            it = items[i]
            rows.append([(f"{i + 1}. {it['title'][:48]} · {fmt_dur(it['dur'])}", f"au:{i}")])
        nav = []
        if page > 0:
            nav.append(("◀️", f"ap:{page - 1}"))
        nav.append((f"{page + 1}/{pages}", "ap:noop"))
        if page < pages - 1:
            nav.append(("▶️", f"ap:{page + 1}"))
        if pages > 1:
            rows.append(nav)
        text = self.v("pick")
        if edit_id:
            try:
                self.tg.edit_message(chat, edit_id, text, kb(rows))
                return
            except TgError:
                pass
        self.say(chat, text, kb(rows))

    def audio_url(self, chat: int, url: str) -> None:
        vid = video_id(url)
        if not vid:
            self.say(chat, self.v("a_fail", err="в ссылке не найден идентификатор видео"))
            return
        self.audio_get(chat, vid, "", "", url)

    def audio_get(self, chat: int, vid: str, title: str, by: str, url: Optional[str] = None) -> None:
        threading.Thread(target=self._audio_worker, args=(chat, vid, title, by, url), daemon=True).start()

    def _send_cached_id(self, chat: int, vid: str, e: Engine, title: str, by: str) -> bool:
        fid = e.file_id(vid)
        if not fid:
            return False
        m = e.meta(vid) or {}
        try:
            self.tg.send_audio(chat, fid, title=m.get("title") or title, performer=m.get("by") or by)
            return True
        except TgError as exc:
            if exc.code in (400, 404):                      # file_id протух/чужой — забываем и идём по локальному кэшу
                e.drop_file_id(vid)
                return False
            raise

    def _audio_worker(self, chat: int, vid: str, title: str, by: str, url: Optional[str]) -> None:
        e = self.engine()
        t0 = time.time()
        status = None
        try:
            self.tg.chat_action(chat, "upload_voice")
            if self._send_cached_id(chat, vid, e, title, by):
                core_log(f"[perf] {vid} send_file_id={int((time.time() - t0) * 1000)}ms")
                return
            status = self.say(chat, self.v("downloading"))
            res = e.get(vid, url, title, by)
            t1 = time.time()
            path = res["path"]
            if os.path.getsize(path) > 49 * 1024 * 1024:
                self.say(chat, self.v("a_fail", err="файл больше 50 МБ, а Telegram не позволяет ботам отправлять такие"))
                return
            with open(path, "rb") as fh:
                data = fh.read()
            name = (re.sub(r"[^\w .,()&'-]", "", res["title"] or vid)[:80].strip() or vid) + res["ext"]
            sent = self.tg.send_audio(chat, (name, data), title=res["title"], performer=res["by"])
            fid = ((sent or {}).get("audio") or {}).get("file_id")
            if fid:
                e.put_file_id(vid, fid)
            core_log(f"[perf] {vid} upload={int((time.time() - t1) * 1000)}ms total={int((time.time() - t0) * 1000)}ms "
                     f"cached_file={res['cached']} ext={res['ext']}")
        except EngineError as exc:
            self.say(chat, self.v("a_fail", err=esc(str(exc))))
        except (TgError, TgNetError) as exc:
            self.say(chat, self.v("a_fail", err="Telegram: " + esc(redact(str(exc)))))
        except Exception as exc:  # noqa: BLE001
            self.say(chat, self.v("a_fail", err=esc(redact(f"{type(exc).__name__}: {exc}"))))
        finally:
            if status:
                try:
                    self.tg.call("deleteMessage", {"chat_id": chat, "message_id": status["message_id"]}, timeout=10)
                except (TgError, TgNetError):
                    pass

    # — кнопки под сообщениями —
    def on_callback(self, cb: Dict[str, Any]) -> None:
        data = cb.get("data", "")
        m = cb["message"]
        chat = m["chat"]["id"]
        self.tg.answer_callback(cb["id"])
        if data.startswith("cv:"):
            r = self.cache.get(f"{chat}:{data[3:]}")
            self.send_cover(chat, r) if r else self.say(chat, "Результат устарел. Повторите поиск.")
        elif data.startswith("q:"):
            text = self.pending.get(chat)
            if text:
                self.run_kind(data[2:], chat, text)
            else:
                self.say(chat, "Запрос устарел. Напишите название ещё раз.")
        elif data.startswith("ap:"):
            if data != "ap:noop":
                self.audio_page(chat, int(data[3:]), m["message_id"])
        elif data.startswith("au:"):
            items = self.results.get(chat, [])
            i = int(data[3:])
            if 0 <= i < len(items):
                it = items[i]
                self.audio_get(chat, it["id"], it["title"], it["by"])
            else:
                self.say(chat, "Результат устарел. Повторите поиск.")
