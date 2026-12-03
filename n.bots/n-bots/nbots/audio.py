"""Движок аудио для n.music: поиск, скачивание, кэши, замеры. Без Telegram — поэтому его можно мерить и проверять отдельно.

Что быстрее, чем в 1.1:
  • один запуск yt-dlp на скачивание (метаданные приходят вместе с файлом), без предварительного запроса;
  • родной m4a без перекодирования (mp3 — только если m4a нет);
  • кэш файлов по id видео с атомарной записью, лимитом размера и блокировкой от параллельной загрузки одного трека;
  • кэш поиска и метаданных с TTL;
  • file_id Telegram: повторная отправка — без скачивания и без загрузки файла.
Секреты (cookies, пароли прокси, токены) не попадают ни в логи, ни в сообщения: всё идёт через redact().
"""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import core, deps

STATE_ID = "music"
SEARCH_N = 15
MAX_SEARCH_SEC = 900
MAX_DIRECT_SEC = 720
SEARCH_TTL = 6 * 3600
DEFAULT_CACHE_MB = 500
MAX_PARALLEL = 2
NATIVE_EXT = (".m4a", ".mp3")
FORMAT = "bestaudio[ext=m4a]/bestaudio[acodec^=mp4a]/bestaudio"
VID_RE = re.compile(r"(?:v=|youtu\.be/|shorts/|embed/|live/)([A-Za-z0-9_-]{11})")
EXTRA_PATH = deps.EXTRA_PATH

_SECRET_PATTERNS = [
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)([^/\s:@]+):([^/\s@]*)@"), r"\1***:***@"),            # proxy://user:pass@host
    (re.compile(r"(?i)\b(cookie|authorization|proxy-authorization)\s*[:=]\s*[^\r\n]+"), r"\1: ***"),
    (re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{30,}\b"), "<token>"),                                       # токен бота
    (re.compile(r"(?i)\b(SAPISID|APISID|HSID|SSID|SID|LOGIN_INFO|__Secure-[0-9A-Z]+PSID[A-Z]*)\s+\S+"), r"\1 ***"),
]


def redact(text: str) -> str:
    for pat, rep in _SECRET_PATTERNS:
        text = pat.sub(rep, text)
    return text


def ytdlp_cmd() -> Optional[List[str]]:
    exe = shutil.which("yt-dlp")
    if exe:
        return [exe]
    try:
        import yt_dlp  # noqa: F401
        return [sys.executable, "-m", "yt_dlp"]
    except ImportError:
        return None


def video_id(text: str) -> Optional[str]:
    m = VID_RE.search(text)
    return m.group(1) if m else None


def parse_conf(path: str) -> Dict[str, str]:
    """Ключи yt-dlp.conf (--proxy, --cookies, ...). Значения нужны для проверок, наружу не печатаются."""
    out: Dict[str, str] = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                k, _, v = line.partition(" ")
                out[k.lstrip("-").strip().lower()] = v.strip().strip('"')
    except OSError:
        pass
    return out


def update_conf(path: str, updates: Dict[str, Optional[str]]) -> None:
    """Меняет только перечисленные ключи, остальные строки и комментарии оставляет как есть. Старый файл — в .bak.
    updates[key] = None удаляет ключ."""
    lines: List[str] = []
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        pass
    done = set()
    out: List[str] = []
    for line in lines:
        s = line.strip()
        key = s.split(" ", 1)[0].lstrip("-").lower() if s and not s.startswith("#") else ""
        if key in updates:
            done.add(key)
            if updates[key] is not None:
                out.append(f"--{key} {updates[key]}" if updates[key] != "" else f"--{key}")
            continue
        out.append(line)
    for key, val in updates.items():
        if key not in done and val is not None:
            out.append(f"--{key} {val}" if val != "" else f"--{key}")
    if lines and os.path.exists(path):
        try:
            shutil.copy2(path, path + ".bak")
            os.chmod(path + ".bak", 0o600)
        except OSError:
            pass
    core.atomic_write(path, "\n".join(out) + "\n", 0o640, core.SERVICE_USER)


class EngineError(Exception):
    """Ошибка с понятным людям текстом (уже без секретов)."""


class Engine:
    def __init__(self, bot_id: str = STATE_ID, cache_mb: int = DEFAULT_CACHE_MB,
                 log: Callable[[str], None] = lambda s: print(s, flush=True), proxy_fallback: Optional[Callable[[], str]] = None,
                 conf_path: Optional[str] = None, cookies_path: Optional[str] = None) -> None:
        self.bot_id = bot_id
        self._conf, self._cookies = conf_path, cookies_path      # подмена путей: проверка кандидата до применения
        self.state = core.state_dir(bot_id)
        self.cache_mb = max(50, int(cache_mb))
        self.log = log
        self.proxy_fallback = proxy_fallback
        self._glock = threading.Lock()
        self._vlocks: Dict[str, List[Any]] = {}           # id -> [Lock, счётчик ожидающих]
        self._sem = threading.BoundedSemaphore(MAX_PARALLEL)
        self._fio = threading.Lock()                       # запись json-кэшей
        os.makedirs(self.audio_dir, exist_ok=True)
        os.makedirs(self.tmp_dir, exist_ok=True)

    # — пути —
    @property
    def audio_dir(self) -> str:
        return os.path.join(self.state, "audio")

    @property
    def tmp_dir(self) -> str:
        return os.path.join(self.state, "tmp")

    @property
    def conf_path(self) -> str:
        return self._conf or os.path.join(self.state, "yt-dlp.conf")

    @property
    def cookies_path(self) -> str:
        return self._cookies or os.path.join(self.state, "cookies.txt")

    @property
    def cache_path(self) -> str:
        return os.path.join(self.state, "ytcache")

    def _json_path(self, name: str) -> str:
        return os.path.join(self.state, name)

    # — cookies —
    def cookies_status(self, path: Optional[str] = None) -> Tuple[str, str]:
        """('ok'|'missing'|'empty'|'bad', объяснение). Содержимое не читается в вывод — только проверяется форма."""
        path = path or self.cookies_path
        if not os.path.isfile(path):
            return "missing", "файла cookies.txt нет"
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                raw = fh.read()
        except OSError as exc:
            return "bad", f"не читается ({exc.strerror or 'ошибка доступа'})"
        rows = [ln for ln in raw.splitlines() if ln.strip() and not ln.startswith("#") or ln.startswith("#HttpOnly_")]
        if not rows:
            return "empty", "файл пустой — в нём нет ни одной cookie"
        good = [ln.split("\t") for ln in rows if len(ln.split("\t")) >= 7]
        if not good:
            return "bad", "это не формат Netscape (7 колонок через табуляцию)"
        yt = [r for r in good if "youtube.com" in r[0] or "google.com" in r[0]]
        if not yt:
            return "bad", "нет cookie для youtube.com / google.com"
        names = {r[5] for r in yt}
        if not names & {"SID", "SAPISID", "__Secure-3PSID", "__Secure-1PSID", "LOGIN_INFO", "__Secure-3PAPISID"}:
            return "bad", "нет сессионных cookie (SID/SAPISID/__Secure-*PSID) — вход в аккаунт не виден"
        return "ok", f"{len(yt)} cookie для YouTube/Google"

    def require_cookies(self) -> None:
        st, why = self.cookies_status()
        if st == "ok" or st == "bad":                      # «bad» пробуем: yt-dlp сам скажет, достаточно ли
            return
        raise EngineError("Нужен файл cookies.txt: " + why + f".\nПоместите экспорт cookies YouTube в {self.cookies_path} "
                          "(или выполните: sudo nbots music setup).")

    # — запуск yt-dlp —
    def conf_values(self) -> Dict[str, str]:
        return parse_conf(self.conf_path)

    def base_args(self) -> List[str]:
        cmd = ytdlp_cmd()
        if not cmd:
            raise EngineError(deps.need("yt-dlp") + "\nЛибо выполните: sudo nbots music setup")
        args = [*cmd, "--no-warnings", "--no-playlist", "--socket-timeout", "20", "--retries", "2",
                "--extractor-retries", "2"]
        conf = self.conf_values() if os.path.isfile(self.conf_path) else {}
        if os.path.isfile(self.conf_path):
            args += ["--config-locations", self.conf_path]
        else:
            args += ["--remote-components", "ejs:github"]             # без центрального конфига — разумный минимум
        if "cache-dir" not in conf:
            args += ["--cache-dir", self.cache_path]
        if "cookies" not in conf and os.path.isfile(self.cookies_path):
            args += ["--cookies", self.cookies_path]
        if "proxy" not in conf and self.proxy_fallback:
            p = self.proxy_fallback()
            if p:
                args += ["--proxy", p]
        return args

    def env(self) -> Dict[str, str]:
        e = dict(os.environ)
        e["PATH"] = os.pathsep.join([e.get("PATH", ""), *EXTRA_PATH])
        e.setdefault("HOME", self.state)
        return e

    def _run(self, cmd: List[str], timeout: float) -> core.Result:
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace", env=self.env())
            return core.Result(p.returncode, p.stdout, redact(p.stderr))
        except subprocess.TimeoutExpired:
            return core.Result(124, "", "превышено время ожидания")
        except OSError as exc:
            return core.Result(126, "", redact(str(exc)))

    def explain(self, err: str) -> str:
        """Короткая человеческая причина вместо простыни из yt-dlp."""
        low = err.lower()
        if "sign in to confirm" in low or "not a bot" in low or "cookies" in low and "invalid" in low:
            return "YouTube просит подтвердить, что запрос идёт не от бота: cookies устарели или не подходят. Обновите cookies.txt (sudo nbots music setup)."
        if "proxy" in low and ("refused" in low or "unable" in low or "timed out" in low or "407" in low):
            return "Не удалось подключиться через прокси. Проверьте адрес, порт, логин и пароль (sudo nbots proxy)."
        if "javascript" in low or "n challenge" in low or "ejs" in low or "deno" in low:
            return "Не прошла JS-проверка YouTube: нужен Deno и параметр remote-components ejs:github. " + deps.hint("deno") + "; затем: sudo nbots music doctor"
        if "private video" in low or "members-only" in low:
            return "Это закрытое видео."
        if "unavailable" in low or "not available" in low:
            return "Видео недоступно (удалено или закрыто в регионе)."
        if "does not pass filter" in low or "duration" in low and "filter" in low:
            return f"Слишком длинное: дольше {MAX_SEARCH_SEC // 60} минут."
        if "ffmpeg" in low and ("not found" in low or "no such file" in low):
            return deps.need("ffmpeg")
        if "timed out" in low or "превышено" in low:
            return "Превышено время ожидания ответа."
        return redact(err.strip().splitlines()[-1] if err.strip() else "неизвестная ошибка")[:200]

    # — json-кэши —
    def _load(self, name: str) -> Dict[str, Any]:
        try:
            with open(self._json_path(name), encoding="utf-8") as fh:
                d = json.load(fh)
                return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _store(self, name: str, data: Dict[str, Any]) -> None:
        try:
            core.atomic_write(self._json_path(name), json.dumps(data, ensure_ascii=False), 0o600)
        except OSError as exc:
            self.log(f"[cache] не смог записать {name}: {exc.strerror}")

    def _update(self, name: str, fn: Callable[[Dict[str, Any]], None], cap: int = 2000) -> None:
        with self._fio:
            d = self._load(name)
            fn(d)
            while len(d) > cap:
                d.pop(next(iter(d)))
            self._store(name, d)

    # — метаданные и file_id —
    def meta(self, vid: str) -> Optional[Dict[str, Any]]:
        return self._load("meta.json").get(vid)

    def put_meta(self, vid: str, title: str, by: str, dur: Any) -> None:
        self._update("meta.json", lambda d: d.__setitem__(vid, {"title": title, "by": by, "dur": dur, "ts": int(time.time())}))

    def file_id(self, vid: str) -> Optional[str]:
        e = self._load("fileids.json").get(vid)
        return e.get("file_id") if isinstance(e, dict) else None

    def put_file_id(self, vid: str, file_id: str) -> None:
        self._update("fileids.json", lambda d: d.__setitem__(vid, {"file_id": file_id, "ts": int(time.time())}))

    def drop_file_id(self, vid: str) -> None:
        self._update("fileids.json", lambda d: d.pop(vid, None))

    # — поиск (с кэшем) —
    def search(self, query: str) -> Tuple[List[Dict[str, Any]], bool]:
        """(результаты, из_кэша)."""
        key = re.sub(r"\s+", " ", query.strip().lower())[:200]
        hit = self._load("search.json").get(key)
        if hit and time.time() - hit.get("ts", 0) < SEARCH_TTL and hit.get("items"):
            return hit["items"], True
        t0 = time.time()
        r = self._run([*self.base_args(), "--flat-playlist", "--dump-json", f"ytsearch{SEARCH_N}:{query}"], 60)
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
        self.log(f"[perf] search ms={int((time.time() - t0) * 1000)} results={len(items)} ok={r.ok}")
        if not items:
            raise EngineError("Ничего не нашлось 🤷" if r.ok else self.explain(r.err))
        for it in items:
            self.put_meta(it["id"], it["title"], it["by"], it["dur"])
        self._update("search.json", lambda d: d.__setitem__(key, {"ts": int(time.time()), "items": items}), 300)
        return items, False

    # — кэш файлов —
    def cached(self, vid: str) -> Optional[str]:
        for ext in NATIVE_EXT:
            p = os.path.join(self.audio_dir, vid + ext)
            if os.path.isfile(p) and os.path.getsize(p) > 1024:
                try:
                    os.utime(p)                              # «свежесть» для вытеснения
                except OSError:
                    pass
                return p
        return None

    def _vlock(self, vid: str) -> Any:
        with self._glock:
            ent = self._vlocks.setdefault(vid, [threading.Lock(), 0])
            ent[1] += 1
            return ent

    def _vunlock(self, vid: str, ent: Any) -> None:
        with self._glock:
            ent[1] -= 1
            if ent[1] <= 0:
                self._vlocks.pop(vid, None)

    def busy(self, vid: str) -> bool:
        with self._glock:
            return vid in self._vlocks

    def evict(self, keep: Optional[str] = None) -> int:
        """Удаляет самые давно использованные файлы, пока кэш больше лимита. Возвращает число удалённых."""
        files = []
        for f in os.listdir(self.audio_dir):
            p = os.path.join(self.audio_dir, f)
            if f.endswith(NATIVE_EXT) and os.path.isfile(p):
                files.append((os.path.getmtime(p), os.path.getsize(p), p, os.path.splitext(f)[0]))
        total, removed = sum(s for _, s, _, _ in files), 0
        for _, size, p, vid in sorted(files):
            if total <= self.cache_mb * 1024 * 1024:
                break
            if vid == keep or self.busy(vid):
                continue
            try:
                os.unlink(p)
                total -= size
                removed += 1
            except OSError:
                pass
        return removed

    def cache_info(self) -> Tuple[int, int]:
        n = size = 0
        try:
            for f in os.listdir(self.audio_dir):
                if f.endswith(NATIVE_EXT):
                    n += 1
                    size += os.path.getsize(os.path.join(self.audio_dir, f))
        except OSError:
            pass
        return n, size

    def clean_tmp(self, older_than: float = 3600) -> None:
        for d in glob.glob(os.path.join(self.tmp_dir, "*")):
            try:
                if time.time() - os.path.getmtime(d) > older_than:
                    shutil.rmtree(d, ignore_errors=True)
            except OSError:
                pass

    # — скачивание —
    def get(self, vid: str, url: Optional[str] = None, title: str = "", by: str = "") -> Dict[str, Any]:
        """Возвращает {path, title, by, dur, cached, timings}. Повторный запрос читает кэш и ничего не качает."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{6,20}", vid):
            raise EngineError("Странный идентификатор видео.")
        timings: Dict[str, int] = {}
        t_all = time.time()
        hit = self.cached(vid)
        if hit:
            return self._result(vid, hit, True, title, by, timings)
        ent = self._vlock(vid)
        try:
            with ent[0]:                                     # тот же трек уже качает другой запрос — подождём его
                hit = self.cached(vid)
                if hit:
                    timings["wait"] = int((time.time() - t_all) * 1000)
                    return self._result(vid, hit, True, title, by, timings)
                self.require_cookies()
                with self._sem:                              # не больше MAX_PARALLEL тяжёлых загрузок сразу
                    path = self._download(vid, url or f"https://www.youtube.com/watch?v={vid}", title, by, timings)
        finally:
            self._vunlock(vid, ent)
        self.evict(keep=vid)
        timings["total"] = int((time.time() - t_all) * 1000)
        self.log(f"[perf] {vid} " + " ".join(f"{k}={v}ms" for k, v in timings.items()))
        return self._result(vid, path, False, title, by, timings)

    def _result(self, vid: str, path: str, cached: bool, title: str, by: str, timings: Dict[str, int]) -> Dict[str, Any]:
        m = self.meta(vid) or {}
        return {"path": path, "title": m.get("title") or title, "by": m.get("by") or by, "dur": m.get("dur"),
                "cached": cached, "timings": timings, "ext": os.path.splitext(path)[1]}

    def _download(self, vid: str, url: str, title: str, by: str, timings: Dict[str, int]) -> str:
        work = tempfile.mkdtemp(dir=self.tmp_dir, prefix=vid + "-")
        try:
            t0 = time.time()
            r = self._run([*self.base_args(), "-f", FORMAT, "--match-filter", f"duration<={MAX_SEARCH_SEC}",
                           "--no-simulate", "--dump-single-json", "-o", os.path.join(work, "%(id)s.%(ext)s"), url], 420)
            timings["yt-dlp"] = int((time.time() - t0) * 1000)
            files = [f for f in os.listdir(work) if not f.endswith((".part", ".ytdl", ".json"))]
            if not files:
                raise EngineError(self.explain(r.err or r.out))
            src = os.path.join(work, files[0])
            info: Dict[str, Any] = {}
            for line in reversed(r.out.splitlines()):
                if line.startswith("{"):
                    try:
                        info = json.loads(line)
                    except ValueError:
                        pass
                    break
            self.put_meta(vid, info.get("title") or title or vid, info.get("channel") or info.get("uploader") or by, info.get("duration"))
            ext = os.path.splitext(src)[1].lower()
            if ext not in NATIVE_EXT:                        # webm/opus и т.п. Telegram как музыку не примет → mp3
                t1 = time.time()
                dst = os.path.join(work, vid + ".mp3")
                if not deps.find_bin("ffmpeg"):
                    raise EngineError(deps.need("ffmpeg"))
                ff = self._run(["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-vn", "-codec:a", "libmp3lame", "-q:a", "2", dst], 300)
                timings["ffmpeg"] = int((time.time() - t1) * 1000)
                if not ff.ok or not os.path.isfile(dst):
                    raise EngineError("ffmpeg не справился: " + self.explain(ff.err))
                src, ext = dst, ".mp3"
            final = os.path.join(self.audio_dir, vid + ext)
            os.replace(src, final)                           # атомарно: в кэше не бывает недокачанных файлов
            return final
        finally:
            shutil.rmtree(work, ignore_errors=True)
