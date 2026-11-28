"""n.music — обложки, тексты (ссылки) и аудио (поиск на YouTube через yt-dlp → mp3).

Аудио-часть сделана по мотивам стороннего бота refinderbot: поиск, страницы результатов, лимиты по длительности,
ротация скачанных файлов. Но без telebot/sqlite — только yt-dlp и ffmpeg, а доступ — по белому списку n.bots.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import threading
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

from .. import core
from ..bot import Bot
from ..tg import TgError, TgNetError, esc, kb

ITUNES = os.environ.get("NBOTS_ITUNES_API", "https://itunes.apple.com")
UA = {"User-Agent": "n.music/1.1 (+n.suite)"}

SEARCH_N = 15            # сколько результатов спрашивать у YouTube
PAGE = 5                 # на странице
MAX_SEARCH_SEC = 900     # в поиске пропускаем всё длиннее 15 минут
MAX_DIRECT_SEC = 720     # по прямой ссылке — не длиннее 12 минут
KEEP_FILES = 30          # сколько mp3 держать на диске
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


def ytdlp_cmd() -> Optional[List[str]]:
    """Как запускать yt-dlp: бинарь в PATH либо модуль Python. None — не установлен."""
    exe = shutil.which("yt-dlp")
    if exe:
        return [exe]
    try:
        import yt_dlp  # noqa: F401
        return [sys.executable, "-m", "yt_dlp"]
    except ImportError:
        return None


class Music(Bot):
    id = "music"
    title = "n.music"
    COMMANDS = [("menu", "показать кнопки"), ("cover", "обложка альбома"), ("lyrics", "текст песни"),
                ("audio", "найти и скачать трек"), ("id", "мой Telegram ID")]
    MENU = [["🖼 Обложка", "📝 Текст"], ["🎧 Аудио"]]
    BUTTONS = {"🖼 Обложка": "cmd_cover", "📝 Текст": "cmd_lyrics", "🎧 Аудио": "cmd_audio"}
    PLACEHOLDER = "Или просто напиши название…"
    WELCOME = ("Ищу обложки, ссылки на тексты и качаю треки.\n"
               "Жми кнопку или просто напиши название — спрошу, что с ним сделать 👇")

    def __init__(self, *a: Any, **k: Any) -> None:
        super().__init__(*a, **k)
        self.cache: Dict[str, Dict[str, Any]] = {}
        self.results: Dict[int, List[Dict[str, Any]]] = {}
        self.pending: Dict[int, str] = {}
        self.dl_lock = threading.Lock()

    def country(self) -> str:
        return str(self.cfg.opt("country", "ru")).lower()

    def audio_dir(self) -> str:
        d = os.path.join(core.state_dir(self.id), "audio")
        os.makedirs(d, exist_ok=True)
        return d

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
        self.say(chat, f"Что сделать с «<b>{esc(text[:80])}</b>»?",
                 kb([[("🖼 Обложка", "q:cover"), ("📝 Текст", "q:lyrics"), ("🎧 Аудио", "q:audio")]]))

    def on_state(self, msg: Dict[str, Any], st: Dict[str, Any]) -> None:
        user, chat = msg["from"]["id"], msg["chat"]["id"]
        text = (msg.get("text") or "").strip()
        if not text:
            self.say(chat, "Нужен текст — напиши название.")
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

    def _cmd(self, kind: str, prompt: str, msg: Dict[str, Any], args: str) -> None:
        chat, user = msg["chat"]["id"], msg["from"]["id"]
        if args:
            self.run_kind(kind, chat, args)
        else:
            self.ask(chat, user, prompt, kind=kind)

    def cmd_cover(self, msg: Dict[str, Any], args: str) -> None:
        self._cmd("cover", "🖼 <b>Обложка</b>\nНапиши исполнителя и альбом:\n<code>Daft Punk Discovery</code>", msg, args)

    def cmd_lyrics(self, msg: Dict[str, Any], args: str) -> None:
        self._cmd("lyrics", "📝 <b>Текст песни</b>\nНапиши так:\n<code>Oasis - Live Forever</code>", msg, args)

    def cmd_audio(self, msg: Dict[str, Any], args: str) -> None:
        self._cmd("audio", "🎧 <b>Аудио</b>\nНапиши название трека или кинь ссылку на YouTube:", msg, args)

    # — обложки —
    def do_cover(self, chat: int, term: str) -> None:
        try:
            res = [r for r in self.itunes("album", term) if r.get("artworkUrl100")]
        except Exception as exc:  # noqa: BLE001
            self.say(chat, f"❌ Поиск не удался: {esc(type(exc).__name__)}")
            return
        if not res:
            self.say(chat, "Ничего не нашлось 🤷 Попробуй написать иначе.")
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
        self.say(chat, "🖼 <b>Какая именно?</b>", kb(rows))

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
        self.say(chat, head + ("\n\n" + snippet if snippet else "\n\n<i>Полный текст защищён авторским правом — даю ссылки на источники.</i>"),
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
    def _yt(self, args: List[str], timeout: float) -> "core.Result":
        cmd = ytdlp_cmd()
        if not cmd:
            return core.Result(127, "", "yt-dlp не установлен")
        pc = []
        try:
            import nproxy
            cfg = nproxy.load_config()
            if cfg.enabled:
                from nproxy.proxy import proxy_url
                pc = ["--proxy", proxy_url(cfg)]
        except Exception:  # noqa: BLE001
            pass
        cache = os.path.join(core.state_dir(self.id), "ytcache")      # домашней папки у службы нет
        return core.run([*cmd, "--no-warnings", "--no-playlist", "--cache-dir", cache, *pc, *args], timeout)

    NO_YT = ("❌ <b>yt-dlp не установлен на сервере.</b>\nНа VPS:\n"
             "<code>sudo apt install ffmpeg pipx\nsudo PIPX_HOME=/opt/pipx PIPX_BIN_DIR=/usr/local/bin pipx install yt-dlp</code>")

    def audio_search(self, chat: int, query: str) -> None:
        if not ytdlp_cmd():
            self.say(chat, self.NO_YT)
            return
        self.tg.chat_action(chat)
        r = self._yt(["--flat-playlist", "--dump-json", f"ytsearch{SEARCH_N}:{query}"], 60)
        items: List[Dict[str, Any]] = []
        for line in r.out.splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            dur = d.get("duration")
            if d.get("id") and (dur is None or dur <= MAX_SEARCH_SEC):
                items.append({"id": d["id"], "title": d.get("title") or "?", "dur": dur,
                              "by": d.get("channel") or d.get("uploader") or ""})
        if not items:
            self.say(chat, "Ничего не нашлось 🤷" if r.ok else f"❌ Поиск не удался:\n<pre>{esc(r.text[-300:])}</pre>")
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
        text = "🎧 <b>Выбери трек</b>"
        if edit_id:
            try:
                self.tg.edit_message(chat, edit_id, text, kb(rows))
                return
            except TgError:
                pass
        self.say(chat, text, kb(rows))

    def audio_url(self, chat: int, url: str) -> None:
        if not ytdlp_cmd():
            self.say(chat, self.NO_YT)
            return
        r = self._yt(["--dump-single-json", "--skip-download", url], 60)
        try:
            d = json.loads(r.out.splitlines()[-1])
        except (ValueError, IndexError):
            self.say(chat, "❌ Не удалось получить информацию о видео.")
            return
        if (d.get("duration") or 0) > MAX_DIRECT_SEC:
            self.say(chat, f"❌ Длиннее {MAX_DIRECT_SEC // 60} минут — не качаю.")
            return
        self.audio_get(chat, d["id"], d.get("title") or "", d.get("channel") or d.get("uploader") or "")

    def audio_get(self, chat: int, vid: str, title: str, by: str) -> None:
        if not re.fullmatch(r"[\w-]{6,20}", vid):
            self.say(chat, "❌ Странный идентификатор видео.")
            return
        threading.Thread(target=self._audio_worker, args=(chat, vid, title, by), daemon=True).start()

    def _audio_worker(self, chat: int, vid: str, title: str, by: str) -> None:
        path = os.path.join(self.audio_dir(), vid + ".mp3")
        status = self.say(chat, "⏳ Качаю…")
        try:
            with self.dl_lock:                          # по одному, чтобы не уронить маленький VPS
                if not os.path.exists(path):
                    self.tg.chat_action(chat, "upload_document")
                    r = self._yt(["-x", "--audio-format", "mp3", "--audio-quality", "256K",
                                  "--match-filter", f"duration<={MAX_SEARCH_SEC}",
                                  "-o", os.path.join(self.audio_dir(), "%(id)s.%(ext)s"),
                                  "https://www.youtube.com/watch?v=" + vid], 420)
                    if not os.path.exists(path):
                        self.say(chat, f"❌ Не удалось скачать.\n<pre>{esc(r.text[-300:])}</pre>")
                        return
            if os.path.getsize(path) > 49 * 1024 * 1024:
                self.say(chat, "❌ Файл больше 50 МБ — Telegram не даёт ботам отправлять такие.")
                return
            with open(path, "rb") as fh:
                data = fh.read()
            self.tg.send_audio(chat, (re.sub(r"[^\w .,()&'-]", "", title)[:80] + ".mp3" if title else vid + ".mp3", data),
                               title=title, performer=by)
            self.rotate()
        except (TgError, TgNetError) as exc:
            self.say(chat, f"❌ Telegram: {esc(exc)}")
        except Exception as exc:  # noqa: BLE001
            self.say(chat, f"❌ {esc(type(exc).__name__)}: {esc(exc)}")
        finally:
            if status:
                try:
                    self.tg.call("deleteMessage", {"chat_id": chat, "message_id": status["message_id"]}, timeout=10)
                except (TgError, TgNetError):
                    pass

    def rotate(self) -> None:
        d = self.audio_dir()
        files = sorted((os.path.join(d, f) for f in os.listdir(d) if f.endswith(".mp3")), key=os.path.getmtime)
        for f in files[:-KEEP_FILES]:
            try:
                os.unlink(f)
            except OSError:
                pass

    # — кнопки под сообщениями —
    def on_callback(self, cb: Dict[str, Any]) -> None:
        data = cb.get("data", "")
        m = cb["message"]
        chat = m["chat"]["id"]
        self.tg.answer_callback(cb["id"])
        if data.startswith("cv:"):
            r = self.cache.get(f"{chat}:{data[3:]}")
            self.send_cover(chat, r) if r else self.say(chat, "Результат устарел — повтори поиск.")
        elif data.startswith("q:"):
            text = self.pending.get(chat)
            if text:
                self.run_kind(data[2:], chat, text)
            else:
                self.say(chat, "Запрос устарел — напиши название ещё раз.")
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
                self.say(chat, "Результат устарел — повтори поиск.")
