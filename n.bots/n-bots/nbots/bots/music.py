"""n.music — обложки и тексты. Аудио — временная заглушка (по решению владельца)."""
from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

from ..bot import Bot
from ..tg import TgError, TgNetError, esc, kb

ITUNES = os.environ.get("NBOTS_ITUNES_API", "https://itunes.apple.com")
UA = {"User-Agent": "n.music/1.0 (+n.suite)"}


def http_json(url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 15) -> Any:
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def hires(url: str, size: int = 3000) -> str:
    return re.sub(r"/\d+x\d+(bb)?\.(jpg|png)$", f"/{size}x{size}bb.jpg", url)


class Music(Bot):
    id = "music"
    title = "n.music"
    COMMANDS = [("cover", "обложка альбома: /cover исполнитель альбом"),
                ("lyrics", "текст песни: /lyrics исполнитель - песня"),
                ("audio", "аудио (скоро)"), ("id", "мой Telegram ID"), ("help", "справка")]

    def __init__(self, *a: Any, **k: Any) -> None:
        super().__init__(*a, **k)
        self.cache: Dict[str, Dict[str, Any]] = {}

    def country(self) -> str:
        return str(self.cfg.opt("country", "ru")).lower()

    def search_albums(self, term: str, limit: int = 5) -> List[Dict[str, Any]]:
        q = urllib.parse.urlencode({"term": term, "entity": "album", "limit": limit, "country": self.country()})
        return http_json(f"{ITUNES}/search?{q}").get("results", [])

    def search_songs(self, term: str, limit: int = 5) -> List[Dict[str, Any]]:
        q = urllib.parse.urlencode({"term": term, "entity": "song", "limit": limit, "country": self.country()})
        return http_json(f"{ITUNES}/search?{q}").get("results", [])

    def on_message(self, msg: Dict[str, Any]) -> None:
        text = (msg.get("text") or "").strip()
        if text:
            self.say(msg["chat"]["id"], "Используй команды: /cover или /lyrics. Например:\n<code>/cover Daft Punk Discovery</code>")

    # — обложки —
    def cmd_cover(self, msg: Dict[str, Any], args: str) -> None:
        chat = msg["chat"]["id"]
        if not args:
            self.say(chat, "Напиши, что искать: <code>/cover исполнитель альбом</code>")
            return
        try:
            res = [r for r in self.search_albums(args) if r.get("artworkUrl100")]
        except Exception as exc:  # noqa: BLE001
            self.say(chat, f"Поиск не удался: {esc(type(exc).__name__)}")
            return
        if not res:
            self.say(chat, "Ничего не нашлось. Попробуй изменить запрос.")
            return
        if len(res) == 1:
            self.send_cover(chat, res[0])
            return
        rows = []
        for i, r in enumerate(res):
            key = f"{chat}:{r.get('collectionId')}"
            self.cache[key] = r
            rows.append([(f"{r.get('artistName', '?')} — {r.get('collectionName', '?')}"[:60], f"cv:{r.get('collectionId')}")])
        if len(self.cache) > 200:
            self.cache.pop(next(iter(self.cache)))
        self.say(chat, "Что именно?", kb(rows))

    def send_cover(self, chat: int, r: Dict[str, Any]) -> None:
        url = hires(r["artworkUrl100"])
        cap = f"<b>{esc(r.get('collectionName', ''))}</b>\n{esc(r.get('artistName', ''))}"
        if r.get("releaseDate"):
            cap += f" · {esc(r['releaseDate'][:4])}"
        if r.get("primaryGenreName"):
            cap += f"\n{esc(r['primaryGenreName'])}"
        try:
            self.tg.send_photo(chat, url, cap)
            self.tg.send_document(chat, url, "Оригинал без сжатия")
        except (TgError, TgNetError):
            try:
                data = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30).read()
                self.tg.send_document(chat, ("cover.jpg", data), cap)
            except Exception as exc:  # noqa: BLE001
                self.say(chat, f"Не удалось получить картинку: {esc(type(exc).__name__)}")

    def on_callback(self, cb: Dict[str, Any]) -> None:
        data = cb.get("data", "")
        chat = cb["message"]["chat"]["id"]
        self.tg.answer_callback(cb["id"])
        if data.startswith("cv:"):
            r = self.cache.get(f"{chat}:{data[3:]}")
            if r:
                self.send_cover(chat, r)
            else:
                self.say(chat, "Результат устарел — повтори поиск.")

    # — тексты —
    def cmd_lyrics(self, msg: Dict[str, Any], args: str) -> None:
        chat = msg["chat"]["id"]
        if not args:
            self.say(chat, "Формат: <code>/lyrics исполнитель - песня</code>")
            return
        artist, track = (re.split(r"\s+[-–—]\s+", args, maxsplit=1) + [""])[:2] if re.search(r"\s[-–—]\s", args) else ("", args)
        meta = None
        try:
            songs = self.search_songs(args, 1)
            meta = songs[0] if songs else None
        except Exception:  # noqa: BLE001
            pass
        if meta:
            artist, track = meta.get("artistName", artist), meta.get("trackName", track)
        name = f"{artist} {track}".strip()
        q = urllib.parse.quote_plus(f"{name} lyrics")
        rows = [[("Genius", "https://genius.com/search?q=" + urllib.parse.quote_plus(name))],
                [("Поиск в интернете", "https://www.google.com/search?q=" + q)]]
        head = f"🎤 <b>{esc(track or name)}</b>" + (f"\n{esc(artist)}" if artist else "")
        snippet = self.licensed_snippet(artist, track) if (artist and track) else ""
        body = head + ("\n\n" + snippet if snippet else
                       "\n\nПолный текст защищён авторским правом, поэтому бот даёт ссылки на источники.")
        self.say(chat, body, kb(rows))

    def licensed_snippet(self, artist: str, track: str) -> str:
        """Короткий фрагмент через лицензированный API Musixmatch (нужен ключ в настройках)."""
        key = str(self.cfg.opt("musixmatch_key", ""))
        if not key:
            return ""
        try:
            q = urllib.parse.urlencode({"q_track": track, "q_artist": artist, "apikey": key})
            d = http_json("https://api.musixmatch.com/ws/1.1/matcher.lyrics.get?" + q)
            lyr = d["message"]["body"]["lyrics"]["lyrics_body"]
            lyr = lyr.split("*******")[0].strip()
            return "<i>" + esc("\n".join(lyr.splitlines()[:4])) + "</i>\n…"
        except Exception:  # noqa: BLE001
            return ""

    # — аудио: заглушка —
    def cmd_audio(self, msg: Dict[str, Any], args: str) -> None:
        self.say(msg["chat"]["id"], "🎧 Аудио пока недоступно — функция в разработке.")
