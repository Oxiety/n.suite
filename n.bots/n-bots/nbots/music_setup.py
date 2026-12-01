"""nbots music setup | doctor | bench — настройка, диагностика и замер n.music.

Логика (apply_setup, doctor, probe_proxy, bench) не зависит от терминала и покрыта тестами; TUI — тонкая обёртка.
Секреты (пароль прокси, содержимое cookies, токен) нигде не печатаются.
"""
from __future__ import annotations

import base64
import os
import pwd
import shutil
import socket
import struct
import tempfile
import time
import urllib.parse
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import core, deps
from .audio import (EXTRA_PATH, Engine, EngineError, parse_conf, redact, update_conf, ytdlp_cmd)

PROBE_HOST = "www.youtube.com"
TEST_VIDEO = "jNQXAC9IAmE"            # первое видео на YouTube, 19 секунд — безобидный тестовый запрос
PASS, WARN, FAIL = "PASS", "WARN", "FAIL"


def find_bin(name: str) -> Optional[str]:
    p = shutil.which(name, path=os.pathsep.join([os.environ.get("PATH", ""), *EXTRA_PATH]))
    return p


def mkurl(kind: str, host: str, port: int, user: str = "", password: str = "") -> str:
    """URL прокси; спецсимволы в логине и пароле кодируются."""
    auth = ""
    if user:
        auth = urllib.parse.quote(user, safe="") + (":" + urllib.parse.quote(password, safe="") if password else "") + "@"
    return f"{kind}://{auth}{host}:{port}"


def probe_proxy(url: str, timeout: float = 8.0) -> Tuple[bool, str]:
    """Настоящая проверка: авторизация + открытие туннеля до YouTube. Одного «порт открыт» мало."""
    u = urllib.parse.urlsplit(url)
    if not u.hostname or not u.port:
        return False, "в адресе прокси нет хоста или порта"
    user, pw = urllib.parse.unquote(u.username or ""), urllib.parse.unquote(u.password or "")
    try:
        sock = socket.create_connection((u.hostname, u.port), timeout=timeout)
    except OSError as exc:
        return False, f"не удалось подключиться к {u.hostname}:{u.port} ({exc.strerror or exc})"
    try:
        sock.settimeout(timeout)
        if u.scheme.startswith("socks5"):
            return _probe_socks5(sock, user, pw)
        if u.scheme in ("http", "https"):
            return _probe_http(sock, user, pw)
        return False, f"схема «{u.scheme}» не поддерживается (нужны http, https, socks5)"
    except (OSError, struct.error) as exc:
        return False, f"прокси разорвал соединение: {getattr(exc, 'strerror', None) or type(exc).__name__}"
    finally:
        sock.close()


def _recv(sock: socket.socket, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise OSError("соединение закрыто")
        buf += chunk
    return buf


def _probe_socks5(sock: socket.socket, user: str, pw: str) -> Tuple[bool, str]:
    sock.sendall(b"\x05\x02\x00\x02" if user else b"\x05\x01\x00")
    ver, method = _recv(sock, 2)
    if ver != 5:
        return False, "это не SOCKS5-прокси"
    if method == 0xFF:
        return False, "прокси не принял ни один способ входа (нужен логин и пароль?)"
    if method == 2:
        if not user:
            return False, "прокси требует логин и пароль, а они не заданы"
        u, p = user.encode(), pw.encode()
        sock.sendall(b"\x01" + bytes([len(u)]) + u + bytes([len(p)]) + p)
        _, status = _recv(sock, 2)
        if status != 0:
            return False, "прокси отклонил логин/пароль"
    host = PROBE_HOST.encode()
    sock.sendall(b"\x05\x01\x00\x03" + bytes([len(host)]) + host + struct.pack(">H", 443))
    rep = _recv(sock, 4)[1]
    if rep != 0:
        names = {1: "общий сбой", 2: "запрещено правилами прокси", 3: "сеть недоступна", 4: "хост недоступен", 5: "соединение отклонено"}
        return False, f"прокси не открыл туннель до YouTube: {names.get(rep, 'код ' + str(rep))}"
    return True, "авторизация прошла, туннель до YouTube открывается"


def _probe_http(sock: socket.socket, user: str, pw: str) -> Tuple[bool, str]:
    hdr = f"CONNECT {PROBE_HOST}:443 HTTP/1.1\r\nHost: {PROBE_HOST}:443\r\n"
    if user:
        hdr += "Proxy-Authorization: Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode() + "\r\n"
    sock.sendall((hdr + "\r\n").encode())
    first = sock.recv(256).split(b"\r\n", 1)[0].decode("latin-1", "replace")
    parts = first.split()
    code = parts[1] if len(parts) > 1 else ""
    if code == "200":
        return True, "авторизация прошла, туннель до YouTube открывается"
    if code == "407":
        return False, "прокси отклонил логин/пароль (407)"
    return False, f"прокси ответил «{first[:60]}» вместо открытия туннеля"


# — запуск от имени службы —
def service_prefix(state: str) -> List[str]:
    """Команды проверки гоняем от пользователя nbots (как работает сам бот), если мы root и он есть."""
    if os.geteuid() == 0 and shutil.which("runuser"):
        try:
            pwd.getpwnam(core.SERVICE_USER)
            return ["runuser", "-u", core.SERVICE_USER, "--", "env", "HOME=" + state]
        except KeyError:
            pass
    return []


def extraction_test(e: Engine, timeout: float = 90) -> Tuple[bool, str, int]:
    """Получаем прямую ссылку на звук: проверяет прокси, cookies, JS-проверку (Deno) и сам YouTube разом."""
    t0 = time.time()
    r = e._run([*service_prefix(e.state), *e.base_args(), "-g", "-f", "bestaudio", "https://www.youtube.com/watch?v=" + TEST_VIDEO], timeout)
    ms = int((time.time() - t0) * 1000)
    if r.ok and r.out.strip().startswith("http"):
        return True, f"ссылка на звук получена за {ms} мс", ms
    return False, e.explain(r.err or r.out), ms


# — доктор —
Line = Tuple[str, str, str]            # (PASS|WARN|FAIL, проверка, пояснение)


def tool_version(cmd: List[str]) -> str:
    r = core.run(cmd, 15)
    return (r.out or r.err).strip().splitlines()[0][:60] if r.ok and (r.out or r.err).strip() else ""


def doctor(e: Engine, cfg: Optional[core.BotConfig] = None, deep: bool = True) -> List[Line]:
    out: List[Line] = []
    add = lambda st, name, text: out.append((st, name, text))      # noqa: E731

    cmd = ytdlp_cmd()
    if cmd:
        add(PASS, "yt-dlp", tool_version([*cmd, "--version"]) or "установлен")
    else:
        add(FAIL, "yt-dlp", "не найден. " + deps.hint("yt-dlp") + " (или: sudo nbots music setup)")

    deno = find_bin("deno")
    conf = parse_conf(e.conf_path) if os.path.isfile(e.conf_path) else {}
    if deno:
        add(PASS, "Deno", tool_version([deno, "--version"]) or "установлен")
    else:
        add(FAIL if "remote-components" in conf or not conf else WARN, "Deno", "не найден: без него YouTube не пройдёт JS-проверку. " + deps.hint("deno") + " (или: sudo nbots music setup)")

    ff, fp = find_bin("ffmpeg"), find_bin("ffprobe")
    add(PASS if ff else WARN, "FFmpeg", "ffmpeg есть" + (", ffprobe есть" if fp else ", ffprobe нет") if ff else
        "не найден: m4a отправится как есть, но перекодирование (если понадобится) не сработает. " + deps.hint("ffmpeg"))

    # конфиг
    if not os.path.isfile(e.conf_path):
        add(WARN, "Конфиг yt-dlp", f"{e.conf_path} нет — работаю на встроенных настройках → sudo nbots music setup")
    else:
        miss = [k for k in ("cookies", "remote-components") if k not in conf]
        add(WARN if miss else PASS, "Конфиг yt-dlp", ("нет ключей: " + ", ".join("--" + k for k in miss)) if miss else "ключевые параметры на месте")
        if "cookies" in conf and os.path.abspath(conf["cookies"]) != os.path.abspath(e.cookies_path):
            add(WARN, "Конфиг: cookies", "указывает на другой файл, не на " + e.cookies_path)

    # прокси
    proxy = conf.get("proxy") or (e.proxy_fallback() if e.proxy_fallback else "")
    if proxy:
        ok, why = probe_proxy(proxy)
        add(PASS if ok else FAIL, "Прокси", redact(why))
    else:
        add(PASS, "Прокси", "не используется")

    # cookies
    st, why = e.cookies_status()
    add({"ok": PASS, "bad": WARN}.get(st, FAIL), "Cookies", why + ("" if st == "ok" else " → sudo nbots music setup"))
    if os.path.isfile(e.cookies_path):
        mode = os.stat(e.cookies_path).st_mode & 0o777
        add(PASS if mode & 0o077 == 0 else WARN, "Права cookies", f"{mode:o}" + ("" if mode & 0o077 == 0 else " — должно быть 600"))

    # права и кэш
    perm = []
    try:
        owner = pwd.getpwuid(os.stat(e.state).st_uid).pw_name
        if owner != core.SERVICE_USER and not core.ROOT:
            perm.append(f"папка состояния принадлежит {owner}, а не {core.SERVICE_USER}")
    except (KeyError, OSError):
        pass
    if not os.access(e.audio_dir, os.W_OK):
        perm.append("в кэш аудио нельзя писать")
    add(WARN if perm else PASS, "Права", "; ".join(perm) or "папка состояния и кэш доступны")
    n, size = e.cache_info()
    add(PASS if size <= e.cache_mb * 1024 * 1024 else WARN, "Кэш аудио", f"{n} файлов, {size / 1048576:.0f} МБ из {e.cache_mb}")
    fid = len(e._load("fileids.json"))
    add(PASS, "Кэш file_id", f"{fid} треков отправляются мгновенно")

    # служба
    r = core.run(["systemctl", "is-active", "n-bot@music.service"], 10)
    state = r.out.strip()
    add(PASS if state == "active" else WARN, "Служба n-bot@music", state or "systemctl недоступен")

    # Telegram
    if cfg and cfg.token:
        try:
            from .tg import Telegram
            me = Telegram(cfg.token).get_me()
            add(PASS, "Отправка в Telegram", f"@{me.get('username')} отвечает")
        except Exception as exc:  # noqa: BLE001
            add(FAIL, "Отправка в Telegram", redact(str(exc))[:120])
    else:
        add(WARN, "Отправка в Telegram", "токен не задан → sudo nbots")

    if deep and cmd and st != "missing":
        ok, why, _ = extraction_test(e)
        add(PASS if ok else FAIL, "YouTube + звук", why)
    elif deep and cmd:
        add(FAIL, "YouTube + звук", "пропущено: нет cookies")
    return out


def format_doctor(lines: List[Line]) -> str:
    mark = {PASS: "[ OK ]", WARN: "[WARN]", FAIL: "[FAIL]"}
    w = max(len(n) for _, n, _ in lines)
    body = "\n".join(f"{mark[s]} {n:<{w}}  {t}" for s, n, t in lines)
    bad = sum(1 for s, _, _ in lines if s == FAIL)
    warn = sum(1 for s, _, _ in lines if s == WARN)
    return body + f"\n\nИтог: {len(lines) - bad - warn} ок, {warn} предупреждений, {bad} ошибок"


# — применение настроек —
class SetupResult:
    def __init__(self) -> None:
        self.ok = False
        self.steps: List[Line] = []
        self.changed = False
        self.restarted = False

    def add(self, st: str, name: str, text: str) -> None:
        self.steps.append((st, name, text))


def apply_setup(e: Engine, proxy_url: Optional[str], cookies_src: Optional[str], verify: bool = True,
                restart: Optional[Callable[[], bool]] = None) -> SetupResult:
    """Кандидата собираем рядом, проверяем и только потом подменяем рабочие файлы. Любая ошибка — прежний конфиг цел.
    proxy_url: None — не менять, "" — убрать прокси. cookies_src: None — не менять."""
    res = SetupResult()
    stage = tempfile.mkdtemp(dir=e.tmp_dir, prefix="setup-")
    try:
        cand_conf = os.path.join(stage, "yt-dlp.conf")
        cand_cookies = os.path.join(stage, "cookies.txt")
        if os.path.isfile(e.conf_path):
            shutil.copy2(e.conf_path, cand_conf)
        # cookies
        if cookies_src:
            probe = Engine(e.bot_id, log=lambda s: None, conf_path=cand_conf, cookies_path=cookies_src)
            st, why = probe.cookies_status(cookies_src)
            if st not in ("ok",):
                res.add(FAIL, "Cookies", why + ". Нужен экспорт в формате Netscape из залогиненного YouTube; сам файл не изменён.")
                return res
            shutil.copy2(cookies_src, cand_cookies)
            os.chmod(cand_cookies, 0o600)
            res.add(PASS, "Cookies", why)
        elif os.path.isfile(e.cookies_path):
            shutil.copy2(e.cookies_path, cand_cookies)
            st, why = e.cookies_status()
            res.add(PASS if st == "ok" else FAIL, "Cookies", why)
            if st != "ok":
                return res
        else:
            res.add(FAIL, "Cookies", "файла нет — без cookies.txt n.music не работает")
            return res
        # прокси
        if proxy_url:
            ok, why = probe_proxy(proxy_url)
            res.add(PASS if ok else FAIL, "Прокси", redact(why))
            if not ok:
                return res
        # конфиг (без дублирования параметров: они живут только здесь)
        final_cookies = e.cookies_path if e._cookies is None else cand_cookies
        updates: Dict[str, Optional[str]] = {"cookies": final_cookies, "remote-components": "ejs:github", "cache-dir": e.cache_path}
        if proxy_url is not None:
            updates["proxy"] = proxy_url or None
        update_conf(cand_conf, updates)
        os.chmod(cand_conf, 0o640)
        res.add(PASS, "Конфиг", "собран (старый сохранится как .bak)")
        # проверка кандидата до подмены
        if verify:
            cand = Engine(e.bot_id, e.cache_mb, lambda s: None, e.proxy_fallback, cand_conf, cand_cookies)
            update_conf(cand_conf, {"cookies": cand_cookies})          # на время проверки — кандидат
            ok, why, _ = extraction_test(cand)
            update_conf(cand_conf, {"cookies": final_cookies})
            res.add(PASS if ok else FAIL, "Проверка YouTube", why)
            if not ok:
                return res
        os.makedirs(e.audio_dir, exist_ok=True)
        if not os.access(e.audio_dir, os.W_OK):
            res.add(FAIL, "Кэш", "в папку кэша нельзя писать")
            return res
        res.add(PASS, "Кэш", e.audio_dir)
        # применение
        real_conf, real_cookies = os.path.join(e.state, "yt-dlp.conf"), os.path.join(e.state, "cookies.txt")
        changed = False
        for src, dst in ((cand_cookies, real_cookies), (cand_conf, real_conf)):
            if _same(src, dst):
                os.chmod(dst, 0o600 if dst.endswith("cookies.txt") else 0o640)      # содержимое то же, а права подтянем
                _chown(dst)
                continue
            if os.path.isfile(dst):
                shutil.copy2(dst, dst + ".bak")
                os.chmod(dst + ".bak", 0o600)
            shutil.move(src, dst)
            os.chmod(dst, 0o600 if dst.endswith("cookies.txt") else 0o640)
            _chown(dst)
            changed = True
        res.changed = changed
        res.ok = True
        res.add(PASS, "Применено" if changed else "Без изменений", "рабочие файлы обновлены" if changed else "всё уже так и было — службу не трогаю")
        if changed and restart:
            res.restarted = restart()
            res.add(PASS if res.restarted else WARN, "Служба", "перезапущена" if res.restarted else "не перезапускал (она не запущена или нет systemctl)")
        return res
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def _same(a: str, b: str) -> bool:
    try:
        with open(a, "rb") as fa, open(b, "rb") as fb:
            return fa.read() == fb.read()
    except OSError:
        return False


def _chown(path: str) -> None:
    if os.geteuid() != 0:
        return
    try:
        pw = pwd.getpwnam(core.SERVICE_USER)
        os.chown(path, pw.pw_uid, pw.pw_gid)
    except (KeyError, OSError):
        pass


def restart_if_active() -> bool:
    if core.run(["systemctl", "is-active", "--quiet", "n-bot@music.service"], 10).ok:
        return core.run(["systemctl", "restart", "n-bot@music.service"], 60).ok
    return False


# — замер —
def bench(e: Engine, query: str, say: Callable[[str], None]) -> List[Tuple[str, int]]:
    """Честные замеры на этом сервере: поиск, холодная и тёплая выдача. Загрузку в Telegram не включает."""
    rows: List[Tuple[str, int]] = []
    key = " ".join(query.lower().split())[:200]
    e._update("search.json", lambda d: d.pop(key, None))
    t0 = time.time()
    items, _ = e.search(query)
    rows.append(("поиск, холодный кэш", int((time.time() - t0) * 1000)))
    t0 = time.time()
    e.search(query)
    rows.append(("поиск, из кэша", int((time.time() - t0) * 1000)))
    vid = items[0]["id"]
    for ext in (".m4a", ".mp3"):
        try:
            os.unlink(os.path.join(e.audio_dir, vid + ext))
        except OSError:
            pass
    t0 = time.time()
    r = e.get(vid, title=items[0]["title"], by=items[0]["by"])
    rows.append((f"скачивание нового трека ({r['ext']})", int((time.time() - t0) * 1000)))
    for k, v in r["timings"].items():
        if k not in ("total",):
            rows.append((f"  · {k}", v))
    t0 = time.time()
    e.get(vid)
    rows.append(("повторный запрос (кэш файла)", int((time.time() - t0) * 1000)))
    say(f"Трек: {items[0]['title'][:60]}")
    return rows


# — интерфейс —
def tui_setup(term: Any, ui: Any) -> None:
    e = Engine(log=lambda s: None)
    lines = []
    for name, found in (("yt-dlp", ytdlp_cmd()), ("Deno", find_bin("deno")), ("FFmpeg", find_bin("ffmpeg"))):
        lines.append(f"{'✓' if found else '✗'} {name}")
    try:
        pwd.getpwnam(core.SERVICE_USER)
        lines.append(f"✓ пользователь {core.SERVICE_USER}")
    except KeyError:
        lines.append(f"✗ пользователь {core.SERVICE_USER} (создаётся установщиком n.bots)")
    ui.message(term, "Шаг 1 из 5 · Зависимости", lines, "info")
    missing = [n for n, f in (("ffmpeg", find_bin("ffmpeg")), ("yt-dlp", ytdlp_cmd()), ("deno", find_bin("deno"))) if not f]
    if missing and os.geteuid() == 0 and ui.confirm(term, ["Не хватает: " + ", ".join(missing), "",
                                                          "Установить автоматически? Будут выполнены:", *install_plan(missing)], "Установка"):
        for cmd in install_cmds(missing):
            r = ui.spinner(term, "Выполняю: " + cmd[:50], lambda c=cmd: core.run(["sh", "-c", c], 600))
            if not r.ok:
                ui.message(term, "Не получилось", [redact(r.text[-300:]), "", "Установите вручную (команды в README, раздел n.music)."], "err")
                break

    # шаг 2: прокси
    cur = parse_conf(e.conf_path).get("proxy", "")
    kind = ui.menu(term, "Шаг 2 из 5 · Прокси для YouTube", [
        ("keep", "Оставить как сейчас", "прокси не менять" + (" (сейчас задан)" if cur else " (сейчас нет)")),
        ("none", "Без прокси", "ходить в YouTube напрямую"),
        ("socks5", "SOCKS5", ""), ("http", "HTTP", ""), ("https", "HTTPS", "")])
    if kind is None:
        return
    proxy_url: Optional[str] = None
    if kind == "none":
        proxy_url = ""
    elif kind in ("socks5", "http", "https"):
        host = ui.prompt_text(term, "Прокси", "Адрес (host или IP)", validator=lambda v: None if v.strip() else "Нужен адрес")
        port = host and ui.prompt_text(term, "Прокси", "Порт", validator=lambda v: None if v.strip().isdigit() and 0 < int(v) < 65536 else "Число 1–65535")
        user = port and ui.prompt_text(term, "Прокси", "Логин (пусто — без авторизации)", allow_empty=True)
        pw = (user or "") and ui.prompt_text(term, "Прокси", "Пароль", secret=True, allow_empty=True)
        if host is None or port is None or user is None or pw is None:
            return
        proxy_url = mkurl(kind, host.strip(), int(port), user.strip() if user else "", pw or "")

    # шаг 3: cookies
    src = None
    st, why = e.cookies_status()
    pick = ui.menu(term, "Шаг 3 из 5 · cookies.txt", [
        ("keep", "Оставить текущий", f"сейчас: {why}"), ("new", "Указать путь к новому файлу", "формат Netscape, из залогиненного YouTube")])
    if pick is None:
        return
    if pick == "new":
        src = ui.prompt_text(term, "cookies.txt", "Путь к файлу", validator=lambda v: None if os.path.isfile(os.path.expanduser(v.strip())) else "Файл не найден")
        if src is None:
            return
        src = os.path.expanduser(src.strip())

    # шаги 4–5
    ui.message(term, "Шаги 4–5 · Конфиг и проверка", ["Собираю конфиг и пробую настоящий запрос к YouTube.", "Рабочие файлы не тронуты, пока всё не пройдёт."], "info", wait=False)
    res = ui.spinner(term, "Проверка", lambda: apply_setup(e, proxy_url, src, True, restart_if_active))
    ui.message(term, "Готово" if res.ok else "Не применено — прежний конфиг цел",
               [f"{'✓' if s == PASS else ('!' if s == WARN else '✗')} {n}: {t}" for s, n, t in res.steps], "ok" if res.ok else "err")


def install_cmds(missing: List[str]) -> List[str]:
    out = []
    if "ffmpeg" in missing or "yt-dlp" in missing:
        out.append("DEBIAN_FRONTEND=noninteractive apt-get install -y ffmpeg pipx unzip curl")
    if "yt-dlp" in missing:
        out.append("PIPX_HOME=/opt/pipx PIPX_BIN_DIR=/usr/local/bin pipx install yt-dlp")
    if "deno" in missing:
        out.append('f=$(mktemp) && curl -fsSL https://deno.land/install.sh -o "$f" && DENO_INSTALL=/usr/local sh "$f"; rm -f "$f"')
    return out


def install_plan(missing: List[str]) -> List[str]:
    return ["  " + c for c in install_cmds(missing)]


def tui_doctor(term: Any, ui: Any) -> None:
    from .core import BotConfig
    e = Engine(log=lambda s: None)
    lines = ui.spinner(term, "Диагностика", lambda: doctor(e, BotConfig.load("music")))
    ui.pager(term, "n.music · доктор", format_doctor(lines).splitlines())
