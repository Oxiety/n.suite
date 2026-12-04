"""n.ui — терминальный UI-движок n.suite: цвета, рамки, меню, формы, списки.

Только стандартная библиотека. Работает в truecolor / 256 цветов / без цвета,
в UTF-8 и в ASCII-режиме. Горячие клавиши работают и в русской раскладке.
"""
from __future__ import annotations

import codecs
import os
import re
import select
import shutil
import signal
import sys
import termios
import threading
import time
import tty
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

from . import __version__


def _env(name: str) -> str:
    """Переменная окружения интерфейса: NUI_<имя> (общая для n.suite), для совместимости — STK_<имя>."""
    return os.environ.get("NUI_" + name) or os.environ.get("STK_" + name, "")


# ── настройка приложением: имя в шапке, версия, загрузчик конфига (для режима экрана) ──
APP_NAME = "n.suite"
APP_TAGLINE = ""
APP_VERSION = ""
_CONFIG_LOADER: Optional[Callable[[], Dict[str, Any]]] = None


def configure(name: str, version: str = "", tagline: str = "",
              config_loader: Optional[Callable[[], Dict[str, Any]]] = None) -> None:
    """Приложение сообщает движку своё имя и откуда читать настройки ui.mode / ui.mouse."""
    global APP_NAME, APP_VERSION, APP_TAGLINE, _CONFIG_LOADER
    APP_NAME, APP_VERSION, APP_TAGLINE, _CONFIG_LOADER = name, version, tagline, config_loader


def _ui_cfg() -> Dict[str, Any]:
    try:
        return (_CONFIG_LOADER() if _CONFIG_LOADER else {}).get("ui", {}) or {}
    except Exception:  # noqa: BLE001
        return {}

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
RESET = "\x1b[0m"


# ───────────────────────── окружение ─────────────────────────

def _detect_color() -> bool:
    if os.environ.get("NO_COLOR") or os.environ.get("TERM") == "dumb":
        return False
    return sys.stdout.isatty()


def _detect_unicode() -> bool:
    if _env("ASCII"):
        return False
    enc = (sys.stdout.encoding or "").lower()
    return "utf" in enc


COLOR = _detect_color()
UNICODE = _detect_unicode()
TRUECOLOR = bool(_env("TRUECOLOR")) or any(
    x in os.environ.get("COLORTERM", "").lower() for x in ("truecolor", "24bit")
)


def set_color(flag: bool) -> None:
    global COLOR
    COLOR = flag


# ───────────────────────── режим: компьютер / мобильный ─────────────────────────

MODE = "auto"                    # auto | mobile | desktop
MODES = ("auto", "mobile", "desktop")
MODE_TITLES = {"auto": "авто", "mobile": "мобильный", "desktop": "компьютер"}


def init_mode() -> None:
    """Режим берём из STK_MODE, иначе из config.json (ui.mode)."""
    global MODE
    m = _env("MODE")
    if m not in MODES:
        m = _ui_cfg().get("mode", "auto")
    MODE = m if m in MODES else "auto"


def is_compact(w: Optional[int] = None) -> bool:
    """Компактная раскладка: мобильный режим или узкое окно (меньше 80 колонок)."""
    if MODE == "mobile":
        return True
    if MODE == "desktop":
        return False
    if w is None:
        w = shutil.get_terminal_size((100, 30)).columns
    return w < 80


# ───────────────────────── палитра (чёрный → синий → фиолетовый → лаванда) ─────────────────────────

class C:
    text = (226, 226, 245)
    dim = (121, 126, 168)
    faint = (80, 84, 122)
    acc = (183, 168, 255)     # лаванда
    acc2 = (139, 109, 255)    # фиолетовый
    blue = (96, 140, 255)
    ok = (112, 230, 184)
    bad = (255, 107, 140)
    warn = (255, 159, 128)
    border = (84, 78, 150)
    selbg = (45, 38, 110)
    badge = (139, 109, 255)
    black = (12, 10, 30)
    white = (255, 255, 255)


def _to256(rgb: Tuple[int, int, int]) -> int:
    r, g, b = rgb
    if abs(r - g) < 10 and abs(g - b) < 10:
        gray = round((r + g + b) / 3)
        if gray < 8:
            return 16
        if gray > 248:
            return 231
        return 232 + round((gray - 8) / 247 * 23)
    q = lambda v: round(v / 255 * 5)
    return 16 + 36 * q(r) + 6 * q(g) + q(b)


def _esc(rgb: Tuple[int, int, int], bg: bool = False) -> str:
    if TRUECOLOR:
        return f"\x1b[{48 if bg else 38};2;{rgb[0]};{rgb[1]};{rgb[2]}m"
    return f"\x1b[{48 if bg else 38};5;{_to256(rgb)}m"


def st(text: str, fg: Optional[Tuple[int, int, int]] = None, bg: Optional[Tuple[int, int, int]] = None,
       bold: bool = False, dim: bool = False, italic: bool = False, rev: bool = False) -> str:
    if not COLOR or text == "":
        return text
    pre = ""
    if bold:
        pre += "\x1b[1m"
    if dim:
        pre += "\x1b[2m"
    if italic:
        pre += "\x1b[3m"
    if rev:
        pre += "\x1b[7m"
    if fg:
        pre += _esc(fg)
    if bg:
        pre += _esc(bg, True)
    return pre + text + RESET if pre else text


def lerp(c1: Tuple[int, int, int], c2: Tuple[int, int, int], t: float) -> Tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (int(c1[0] + (c2[0] - c1[0]) * t), int(c1[1] + (c2[1] - c1[1]) * t), int(c1[2] + (c2[2] - c1[2]) * t))


def grad(text: str, c1=C.acc, c2=C.blue, bold: bool = False) -> str:
    if not COLOR or not text:
        return text
    n = max(len(text) - 1, 1)
    return "".join(st(ch, lerp(c1, c2, i / n), bold=bold) if ch != " " else ch for i, ch in enumerate(text))


# ───────────────────────── глифы ─────────────────────────

if UNICODE:
    G = dict(tl="╭", tr="╮", bl="╰", br="╯", h="─", v="│", hh="━", dot="●", ring="○", arrow="›", fill="█",
             empty="░", up="↑", down="↓", ok="✓", bad="✗", warn="▲", info="•", sel="▌", sep="·",
             spin="⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏", spark="▁▂▃▄▅▆▇█", lt="←", rt="→", bullet="•", ell="…",
             part=" ▏▎▍▌▋▊▉")
else:
    G = dict(tl="+", tr="+", bl="+", br="+", h="-", v="|", hh="=", dot="*", ring="o", arrow=">", fill="#",
             empty=".", up="^", down="v", ok="+", bad="x", warn="!", info="-", sel=">", sep="|",
             spin="|/-\\", spark="_.-~=", lt="<", rt=">", bullet="-", ell="~", part=" ")


# ───────────────────────── измерение / обрезка ─────────────────────────

def cw(ch: str) -> int:
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def vlen(s: str) -> int:
    return sum(cw(c) for c in ANSI_RE.sub("", s))


def clip(s: str, w: int, ell: str = "") -> str:
    ell = G["ell"] if ell == "" else ell
    if w <= 0:
        return ""
    if vlen(s) <= w:
        return s
    out: List[str] = []
    n, i, target = 0, 0, max(w - vlen(ell), 0)
    while i < len(s):
        m = ANSI_RE.match(s, i)
        if m:
            out.append(m.group())
            i = m.end()
            continue
        c = cw(s[i])
        if n + c > target:
            break
        out.append(s[i])
        n += c
        i += 1
    return "".join(out) + ell + (RESET if COLOR else "")


def pad(s: str, w: int, align: str = "l") -> str:
    s = clip(s, w)
    gap = w - vlen(s)
    if gap <= 0:
        return s
    if align == "r":
        return " " * gap + s
    if align == "c":
        left = gap // 2
        return " " * left + s + " " * (gap - left)
    return s + " " * gap


def _split_cells(word: str, n: int) -> Tuple[str, str]:
    """Делит слово так, чтобы голова занимала не больше n ячеек (широкие символы считаются за две)."""
    used = 0
    for i, ch in enumerate(word):
        c = cw(ch)
        if used + c > n:
            return word[:i], word[i:]
        used += c
    return word, ""


def wrap(text: str, width: int) -> List[str]:
    """Перенос обычного текста по словам (без ANSI). Слишком длинное слово режется по ширине экрана:
    сначала оно дописывается в остаток текущей строки, так что значок перед длинным именем не остаётся один."""
    width = max(width, 1)
    out: List[str] = []
    for para in text.split("\n"):
        line = ""
        for word in para.split(" "):
            if vlen(line) + vlen(word) + (1 if line else 0) <= width:
                line = (line + " " + word) if line else word
                continue
            if vlen(word) > width and line and width - vlen(line) - 1 >= 4:
                head, word = _split_cells(word, width - vlen(line) - 1)
                out.append(line + " " + head)
                line = ""
            elif line:
                out.append(line)
                line = ""
            while vlen(word) > width:
                head, word = _split_cells(word, width)
                if not head:
                    head, word = word[:1], word[1:]
                out.append(head)
            line = word
        out.append(line)
    return out


def wrap_ansi(s: str, w: int) -> List[str]:
    """Жёсткий перенос строки с ANSI-стилями (стиль продолжается на следующей строке)."""
    if w <= 0 or vlen(s) <= w:
        return [s]
    out: List[str] = []
    cur, n, active, i = "", 0, "", 0
    while i < len(s):
        m = ANSI_RE.match(s, i)
        if m:
            seq = m.group()
            cur += seq
            active = "" if seq in ("\x1b[0m", "\x1b[m") else active + seq
            i = m.end()
            continue
        c = cw(s[i])
        if n + c > w:
            out.append(cur + (RESET if active else ""))
            cur, n = active, 0
        cur += s[i]
        n += c
        i += 1
    out.append(cur)
    return out


# ───────────────────────── примитивы ─────────────────────────

def box(lines: Sequence[str], width: int, title: str = "", height: Optional[int] = None,
        color=C.border, title_color=C.acc) -> List[str]:
    width = max(width, 6)
    inner = width - 2
    t = f" {title} " if title else ""
    top = st(G["tl"] + G["h"], color) + st(t, title_color, bold=True) + st(
        G["h"] * max(inner - 1 - vlen(t), 0) + G["tr"], color)
    body = list(lines)
    if height is not None:
        body = body[: max(height - 2, 0)]
        body += [""] * (height - 2 - len(body))
    out = [top]
    for ln in body:
        out.append(st(G["v"], color) + " " + pad(ln, inner - 2) + " " + st(G["v"], color))
    out.append(st(G["bl"] + G["h"] * inner + G["br"], color))
    return out


def hjoin(left: Sequence[str], right: Sequence[str], wl: int, gap: int = 1) -> List[str]:
    n = max(len(left), len(right))
    out = []
    for i in range(n):
        a = left[i] if i < len(left) else ""
        b = right[i] if i < len(right) else ""
        out.append(pad(a, wl) + " " * gap + b)
    return out


def rule(width: int) -> str:
    if not COLOR:
        return G["hh"] * width
    n = max(width - 1, 1)
    return "".join(st(G["hh"], lerp(C.acc2, C.blue, i / n)) for i in range(width))


def gauge(frac: float, width: int, warn: float = 0.80, crit: float = 0.92) -> str:
    frac = max(0.0, min(1.0, frac))
    width = max(width, 4)
    total = frac * width
    full = int(total)
    rest = total - full
    col_end = C.bad if frac >= crit else C.warn if frac >= warn else C.blue
    col_start = C.acc2
    cells = []
    for i in range(width):
        t = i / max(width - 1, 1)
        if i < full:
            cells.append(st(G["fill"], lerp(col_start, col_end, t)))
        elif i == full and rest > 0.12 and UNICODE:
            idx = min(int(rest * 8), 7)
            cells.append(st(G["part"][idx], lerp(col_start, col_end, t)))
        else:
            cells.append(st(G["empty"], C.faint))
    return "".join(cells)


def spark(values: Sequence[float], width: int, vmax: Optional[float] = None) -> str:
    vals = list(values)[-width:]
    if not vals:
        return ""
    top = vmax if vmax else (max(vals) or 1)
    chars = G["spark"]
    out = []
    for v in vals:
        idx = min(int(max(v, 0) / top * (len(chars) - 1) + 0.5), len(chars) - 1)
        out.append(st(chars[idx], lerp(C.acc2, C.blue, idx / (len(chars) - 1))))
    return " " * (width - len(vals)) + "".join(out)


def dot(state: str) -> str:
    """Цветной индикатор состояния."""
    s = (state or "").lower()
    if s in ("active", "running", "started", "ok", "up", "healthy", "запущен", "работает"):
        return st(G["dot"], C.ok)
    if s in ("failed", "error", "dead-failed", "unhealthy", "ошибка"):
        return st(G["dot"], C.bad)
    if s in ("inactive", "stopped", "exited", "остановлен", "dead", "created", "not-found", "unknown"):
        return st(G["ring"], C.dim)
    return st(G["dot"], C.warn)


def kv(key: str, value: str, kw: int = 14) -> str:
    return st(pad(key, kw), C.dim) + value


def badge_text(t: str, fg=C.black, bg=C.acc) -> str:
    return st(f" {t} ", fg, bg, bold=True)


# ───────────────────────── раскладка клавиш ─────────────────────────

_RU = dict(zip("йцукенгшщзхъфывапролджэячсмитьбюё", "qwertyuiop[]asdfghjkl;'zxcvbnm,.`"))


def hk(key: Optional[str]) -> str:
    """Нормализация клавиши для горячих клавиш: русская раскладка → латиница."""
    if not key or len(key) != 1:
        return key or ""
    k = key.lower()
    return _RU.get(k, k)


_SEQ = {
    "[A": "up", "[B": "down", "[C": "right", "[D": "left", "[H": "home", "[F": "end",
    "OA": "up", "OB": "down", "OC": "right", "OD": "left", "OH": "home", "OF": "end",
    "[5~": "pgup", "[6~": "pgdn", "[3~": "delete", "[1~": "home", "[4~": "end", "[7~": "home", "[8~": "end",
    "[Z": "btab", "[1;5C": "ctrl-right", "[1;5D": "ctrl-left", "[2~": "insert",
}


class NotInteractive(RuntimeError):
    pass


class Term:
    """Управление терминалом: raw-режим, alt-screen, ввод клавиш, отрисовка кадров."""

    def __init__(self) -> None:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise NotInteractive("Интерактивный режим требует терминал (TTY).")
        self.fd = sys.stdin.fileno()
        self._old: Any = None
        self._buf = b""
        self._dec = codecs.getincrementaldecoder("utf-8")("ignore")
        self.resized = False
        self.active = False
        self.crumbs: List[str] = []
        self._prev_winch: Any = None
        self._mouse = False
        self.hit: List[Tuple[int, int, int, str]] = []   # тап-зоны подсказок в футере: (строка, x0, x1, клавиша)
        init_mode()

    # — жизненный цикл —
    def enter(self) -> None:
        if self.active:
            return
        self._old = termios.tcgetattr(self.fd)
        tty.setcbreak(self.fd)
        self._w("\x1b[?1049h\x1b[?25l\x1b[?7l\x1b[2J\x1b[H")
        self._prev_winch = signal.signal(signal.SIGWINCH, lambda *_: setattr(self, "resized", True))
        self.active = True

    def _sync_mouse(self) -> None:
        """Мышь/тапы включаем только в компактном режиме (иначе мешает выделять текст)."""
        want = False
        if MODE != "desktop" and is_compact(self.size()[0]):
            want = bool(_ui_cfg().get("mouse", True))
        if want != self._mouse:
            self._w("\x1b[?1000h\x1b[?1006h" if want else "\x1b[?1000l\x1b[?1006l")
            self._mouse = want

    def leave(self) -> None:
        if not self.active:
            return
        self._w("\x1b[?1000l\x1b[?1006l")
        self._mouse = False
        self._w("\x1b[0m\x1b[?7h\x1b[?25h\x1b[?1049l")
        try:
            termios.tcsetattr(self.fd, termios.TCSADRAIN, self._old)
        except termios.error:
            pass
        if self._prev_winch is not None:
            signal.signal(signal.SIGWINCH, self._prev_winch)
        self.active = False

    def __enter__(self) -> "Term":
        self.enter()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.leave()

    @contextmanager
    def suspended(self, wait: bool = True):
        """Временно отдать терминал внешней программе (редактор, apt, journalctl -f)."""
        self.leave()
        sys.stdout.write("\x1b[2J\x1b[H")
        sys.stdout.flush()
        try:
            yield
        finally:
            if wait:
                try:
                    input("\n" + st("— Нажмите Enter, чтобы вернуться в STK —", C.dim) + " ")
                except (EOFError, KeyboardInterrupt):
                    pass
            self.enter()
            self._buf = b""
            try:
                termios.tcflush(self.fd, termios.TCIFLUSH)
            except termios.error:
                pass

    @contextmanager
    def section(self, name: str):
        self.crumbs.append(name)
        try:
            yield
        finally:
            self.crumbs.pop()

    # — вывод —
    @staticmethod
    def _w(s: str) -> None:
        sys.stdout.write(s)
        sys.stdout.flush()

    def size(self) -> Tuple[int, int]:
        s = shutil.get_terminal_size((100, 30))
        return s.columns, s.lines

    def render(self, lines: Sequence[str]) -> None:
        self._sync_mouse()
        w, h = self.size()
        buf = ["\x1b[H"]
        for i in range(h):
            ln = lines[i] if i < len(lines) else ""
            buf.append(clip(ln, w, "") + RESET + "\x1b[K")
            if i < h - 1:
                buf.append("\r\n")
        self._w("".join(buf))
        self.resized = False

    # — ввод —
    def _parse(self, final: bool) -> Optional[str]:
        b = self._buf
        if not b:
            return None
        c = b[0]
        if c == 0x1B:
            if len(b) == 1:
                if not final:
                    return None
                self._buf = b""
                return "esc"
            if b[1:2] in (b"[", b"O"):
                j = 2
                while j < len(b) and not (0x40 <= b[j] <= 0x7E):
                    j += 1
                if j >= len(b):
                    if final:
                        self._buf = b""
                        return "unknown"
                    return None
                seq = b[1:j + 1].decode("latin-1")
                self._buf = b[j + 1:]
                if seq.startswith("[<"):                      # SGR-мышь: тап / колесо
                    try:
                        bt, mx, my = (int(v) for v in seq[2:-1].split(";"))
                    except ValueError:
                        return "unknown"
                    if seq[-1] == "M":
                        if bt == 0:
                            return f"click:{mx}:{my}"
                        if bt == 64:
                            return "up"
                        if bt == 65:
                            return "down"
                    return "unknown"
                return _SEQ.get(seq, "unknown")
            self._buf = b[1:]
            return "esc"
        if c in (10, 13):
            self._buf = b[1:]
            return "enter"
        if c == 9:
            self._buf = b[1:]
            return "tab"
        if c in (127, 8):
            self._buf = b[1:]
            return "backspace"
        if c == 3:
            self._buf = b""
            raise KeyboardInterrupt
        if c < 32:
            self._buf = b[1:]
            return "ctrl-" + chr(c + 96)
        need = 1 if c < 0x80 else 2 if c < 0xE0 else 3 if c < 0xF0 else 4
        if len(b) < need:
            return None if not final else self._drop()
        chunk, self._buf = b[:need], b[need:]
        return chunk.decode("utf-8", "ignore") or "unknown"

    def _drop(self) -> str:
        self._buf = b""
        return "unknown"

    def key(self, timeout: Optional[float] = None) -> Optional[str]:
        """Следующая клавиша. None — истёк таймаут. 'resize' — изменился размер окна."""
        deadline = None if timeout is None else time.time() + timeout
        while True:
            tok = self._parse(False)
            if tok is not None:
                if tok == "unknown":
                    continue
                if tok.startswith("click:"):
                    _c, cx, cy = tok.split(":")
                    if any(y == int(cy) for y, _a, _b, _k in self.hit):   # тап по строке подсказок = нажатие клавиши
                        mapped = next((k for y, x0, x1, k in self.hit if y == int(cy) and x0 <= int(cx) - 1 < x1), None)
                        if mapped is None:
                            continue
                        return mapped
                return tok
            if self.resized:
                self.resized = False
                return "resize"
            slice_t = 0.2
            if deadline is not None:
                left = deadline - time.time()
                if left <= 0:
                    return None
                slice_t = min(slice_t, left)
            r, _, _ = select.select([self.fd], [], [], slice_t)
            if not r:
                continue
            data = os.read(self.fd, 1024)
            if not data:
                raise EOFError
            self._buf += data
            if self._buf == b"\x1b":
                r2, _, _ = select.select([self.fd], [], [], 0.05)
                if r2:
                    self._buf += os.read(self.fd, 1024)
                else:
                    self._buf = b""
                    return "esc"


# ───────────────────────── каркас экрана ─────────────────────────

def _hostname() -> str:
    try:
        return os.uname().nodename
    except Exception:
        return "vps"


def frame(term: Term, body: Sequence[str], hints: Optional[Sequence[Tuple[str, str]]] = None,
          status: Optional[Tuple[str, str]] = None, crumbs: Optional[Sequence[str]] = None) -> List[str]:
    w, h = term.size()
    comp = is_compact(w)
    cr = list(crumbs if crumbs is not None else term.crumbs)
    if comp:
        left = st(" n. ", C.black, C.badge, bold=True) + " " + (st(cr[-1], C.acc, bold=True) if cr else st(APP_NAME, C.text, bold=True))
        right = st(time.strftime("%H:%M"), C.acc) + " "
    else:
        left = st(" n. ", C.black, C.badge, bold=True) + " " + st(APP_NAME, C.text, bold=True)
        for c in cr:
            left += st(f" {G['arrow']} ", C.faint) + st(c, C.acc)
        right = st(_hostname(), C.dim) + "  " + st(time.strftime("%H:%M"), C.acc) + " "
    gap = max(w - vlen(left) - vlen(right), 1)
    head = clip(left + " " * gap + right, w)
    lines = [head, rule(w)]
    # подсказки: все показываются целиком, при нехватке места переносятся на следующую строку; каждая — тап-зона
    rows_h = pack_hints(hints, w, comp)
    if status:
        kind, text = status
        col, icon = {"ok": (C.ok, G["ok"]), "err": (C.bad, G["bad"]), "warn": (C.warn, G["warn"])}.get(
            kind, (C.dim, G["info"]))
        stl = [" " + st(icon, col, bold=True) + " " + st(x, col) if i == 0 else "   " + st(x, col)
               for i, x in enumerate(wrap(text, max(w - 5, 10))[:3])]
    else:
        stl = [""]
    avail = max(h - 2 - len(stl) - max(len(rows_h), 1), 1)
    b = list(body)[:avail]
    b += [""] * (avail - len(b))
    lines.extend(b)
    lines.extend(stl)
    term.hit = []
    if not rows_h:
        lines.append("")
    for row in rows_h:
        parts, x = [], 0
        for k, lab in row:
            part = st(f" {k} ", C.black, C.dim) + ((" " + st(lab, C.dim)) if lab else "")
            parts.append(part)
            tok = _hint_token(k)
            if tok:
                term.hit.append((len(lines) + 1, x, x + vlen(part), tok))
            x += vlen(part) + 2
        lines.append("  ".join(parts))
    return lines


def _hint_token(k: str) -> str:
    return {"Enter": "enter", "Esc": "esc"}.get(k, k.lower() if len(k) == 1 else "")


def pack_hints(hints: Optional[Sequence[Tuple[str, str]]], w: int, comp: bool) -> List[List[Tuple[str, str]]]:
    hs = list(hints or [])
    if comp:
        hs = [hh for hh in hs if _hint_token(hh[0])]          # стрелки на телефоне не нужны: есть тапы
    rows: List[List[Tuple[str, str]]] = []
    cur: List[Tuple[str, str]] = []
    used = 0
    for k, lab in hs:
        ln = len(k) + 2 + (1 + vlen(lab) if lab else 0)
        if cur and used + 2 + ln > w:
            rows.append(cur)
            cur, used = [], 0
        used += (2 if cur else 0) + ln
        cur.append((k, lab))
    if cur:
        rows.append(cur)
    return rows[:6]


def footer_extra(term: Term, hints: Optional[Sequence[Tuple[str, str]]], status: Optional[Tuple[str, str]] = None) -> int:
    """Сколько лишних строк подвала (подсказки и статус сверх одной строки): экраны вычитают это из высоты списка."""
    w = term.size()[0]
    n = max(len(pack_hints(hints, w, is_compact(w))) - 1, 0)
    if status:
        n += max(min(len(wrap(status[1], max(w - 5, 10))), 3) - 1, 0)
    return n


def too_small(term: Term) -> bool:
    w, h = term.size()
    if is_compact(w):
        return w < 30 or h < 10
    return w < 60 or h < 16


def draw_too_small(term: Term) -> None:
    w, h = term.size()
    need = "30×10" if is_compact(w) else "60×16"
    msg = ["Окно слишком маленькое.", f"Нужно минимум {need}, сейчас {w}×{h}.", "Растяните окно или поверни телефон."]
    lines = [""] * max((h - 3) // 2, 0) + [pad(st(m, C.warn), w, "c") for m in msg]
    term.render(lines)


def center_block(block: Sequence[str], term: Term, top: bool = False) -> List[str]:
    w, h = term.size()
    avail = h - 4
    bw = max((vlen(x) for x in block), default=0)
    left = max((w - bw) // 2, 0)
    pre = [] if top else [""] * max((avail - len(block)) // 2, 0)
    return pre + [" " * left + ln for ln in block]


# ───────────────────────── диалоги ─────────────────────────

MenuItem = Tuple[str, str, str]  # (key/value, label, description)


def menu(term: Term, title: str, items: Sequence[MenuItem], subtitle: Sequence[str] = (),
         selected: int = 0, hints: Optional[Sequence[Tuple[str, str]]] = None, width: int = 70,
         status: Optional[Tuple[str, str]] = None, banner: Sequence[str] = (),
         disabled: Sequence[str] = (), keys: bool = True) -> Optional[str]:
    """Меню со стрелками, прокруткой и тапами. Возвращает значение пункта или None (Esc).

    Элемент: (value, label, description). Если value — один символ, он становится горячей клавишей.
    """
    idx = min(selected, len(items) - 1) if items else 0
    ws = 0
    row0, visible, rowmap = 0, 0, []
    while True:
        if too_small(term):
            draw_too_small(term)
            row0, visible, rowmap = -100, 0, []
        else:
            w, h = term.size()
            comp = is_compact(w)
            mx = w - (2 if comp else 4)
            # окно само растягивается под содержимое (до ширины терминала), а не переносит текст
            nat_l = max([vlen(i[1]) for i in items] or [0])
            nat_d = max([vlen(i[2]) for i in items if i[2]] or [0])
            nat_s = max([vlen(x) for x in subtitle] or [0])
            need = max(4 + 5 + nat_l + (3 + nat_d if nat_d else 0), nat_s + 4)
            bw = min(max(width, need), mx)
            show_desc = bw >= 64
            if show_desc and bw >= 4 + 5 + nat_l + 3 + min(nat_d, 1):
                lw = max(nat_l, 12) + 2
            else:
                lw = min(34, max((bw - 10) // 2, 12)) if show_desc else max(bw - 9, 8)
            dw = max(bw - 4 - (5 + lw) - 1, 0)
            hints_eff = hints or [("↑↓", "выбор"), ("Enter", "открыть"), ("Esc", "назад")]
            avail = h - 4 - footer_extra(term, hints_eff, status)
            sub = [seg for ln in subtitle for seg in (wrap(ln, bw - 4) if vlen(ln) > bw - 4 and "\x1b" not in ln else [ln])]
            sub_n = len(sub) + (1 if sub else 0)
            fixed = len(banner) + 1
            max_rows = max(avail - fixed - 2 - sub_n, 3)

            def item_lines(i: int) -> List[Tuple[str, str]]:
                """Строки пункта (подпись, пояснение): весь текст виден целиком, длинное переносится."""
                _v, lab, dsc = items[i]
                ll = wrap(lab, lw) or [""]
                dl = wrap(dsc, dw if show_desc else bw - 9) if dsc else []
                if show_desc:
                    n = max(len(ll), len(dl))
                    return [(ll[k] if k < len(ll) else "", dl[k] if k < len(dl) else "") for k in range(n)]
                return [(x, "") for x in ll] + [("", x) for x in dl]

            heights = [len(item_lines(i)) for i in range(len(items))]
            if idx < ws:
                ws = idx
            while ws < idx and sum(heights[ws:idx + 1]) > max_rows:
                ws += 1
            visible, used = 0, 0
            while ws + visible < len(items) and used + heights[ws + visible] <= max_rows:
                used += heights[ws + visible]
                visible += 1
            visible = max(visible, 1)
            rows: List[str] = []
            rowmap: List[int] = []
            for i in range(ws, ws + visible):
                val = items[i][0]
                dis = val in disabled
                key_s = f"{val}" if len(val) == 1 else " "
                for n, (lab_l, dsc_l) in enumerate(item_lines(i)):
                    k = key_s if n == 0 else " "
                    if i == idx:
                        ln = (st(f" {G['sel']} " if n == 0 else "   ", C.acc, C.selbg) + st(f"{k} ", C.acc, C.selbg, bold=True) +
                              st(pad(lab_l, lw if show_desc else bw - 9), C.white, C.selbg, bold=True) +
                              (st(pad(dsc_l, dw), C.text, C.selbg) if show_desc else ""))
                        if not show_desc and dsc_l:
                            ln = st("     ", C.acc, C.selbg) + st(pad(dsc_l, bw - 9), C.text, C.selbg)
                    else:
                        ln = ("   " + st(f"{k} ", C.acc2 if not dis else C.faint, bold=True) +
                              st(pad(lab_l, lw if show_desc else bw - 9), C.text if not dis else C.faint) +
                              (st(pad(dsc_l, dw), C.dim) if show_desc else ""))
                        if not show_desc and dsc_l:
                            ln = "     " + st(pad(dsc_l, bw - 9), C.dim)
                    rows.append(ln)
                    rowmap.append(i)
            inner = sub + ([""] if sub else []) + rows
            ttl = title if visible >= len(items) else f"{title} {idx + 1}/{len(items)}"
            blk = box(inner, bw, title=ttl)
            pre = 0 if banner else max((avail - len(blk)) // 2, 0)
            body = list(banner) + [""] + center_block(blk, term, top=bool(banner))
            row0 = 2 + fixed + pre + 1 + sub_n          # экранная строка (0-based) первого пункта
            term.render(frame(term, body, hints_eff, status))
        k = term.key(timeout=1.0)
        if k is None or k == "resize":
            continue
        if k.startswith("click:"):
            _c, _x, cy = k.split(":")
            r = int(cy) - 1 - row0
            if 0 <= r < len(rowmap):
                idx = rowmap[r]
                if items[idx][0] not in disabled:
                    return items[idx][0]
            continue
        if k == "up":
            idx = (idx - 1) % len(items)
        elif k == "down":
            idx = (idx + 1) % len(items)
        elif k == "home":
            idx = 0
        elif k == "end":
            idx = len(items) - 1
        elif k == "pgup":
            idx = max(idx - max(visible - 1, 1), 0)
        elif k == "pgdn":
            idx = min(idx + max(visible - 1, 1), len(items) - 1)
        elif k == "enter":
            if items and items[idx][0] not in disabled:
                return items[idx][0]
        elif k == "esc":
            return None
        elif keys and len(k) == 1:
            kk = hk(k)
            for i, (val, _l, _d) in enumerate(items):
                if len(val) == 1 and val.lower() == kk and val not in disabled:
                    return val


def message(term: Term, title: str, lines: Sequence[str], kind: str = "info", wait: bool = True) -> None:
    w, h = term.size()
    bw = min(max(60, max((vlen(x) for x in lines), default=0) + 6), w - 4)
    col = {"ok": C.ok, "err": C.bad, "warn": C.warn}.get(kind, C.acc)
    wrapped: List[str] = []
    for ln in lines:
        wrapped.extend(wrap(ln, bw - 4) if vlen(ln) > bw - 4 and "\x1b" not in ln else [ln])
    blk = box(wrapped, bw, title=title, color=col, title_color=col)
    while True:
        term.render(frame(term, center_block(blk, term), [("Enter", "ОК")]))
        k = term.key(timeout=1.0)
        if k in ("enter", "esc", "q") or hk(k) == "q" or (k and k.startswith("click:")):
            return


def confirm(term: Term, lines: Sequence[str], title: str = "Подтверждение", danger: bool = False,
            yes: str = "Да", no: str = "Нет", default_yes: bool = False) -> bool:
    w, h = term.size()
    bw = min(max(60, max((vlen(x) for x in lines), default=0) + 6), w - 4)
    col = C.bad if danger else C.acc
    wrapped: List[str] = []
    for ln in lines:
        wrapped.extend(wrap(ln, bw - 4) if vlen(ln) > bw - 4 and "\x1b" not in ln else [ln])
    sel_yes = default_yes
    while True:
        def btn(label: str, on: bool, c) -> str:
            return st(f"  {label}  ", C.black, c, bold=True) if on else st(f"  {label}  ", C.dim)
        row = pad(btn(yes, sel_yes, C.bad if danger else C.ok) + "   " + btn(no, not sel_yes, C.acc), bw - 4, "c")
        blk = box(wrapped + ["", row], bw, title=title, color=col, title_color=col)
        term.render(frame(term, center_block(blk, term),
                          [("←→", "выбор"), ("Enter", "подтвердить"), ("Y/N", "да/нет"), ("Esc", "отмена")]))
        k = term.key(timeout=1.0)
        if k in ("left", "right", "tab", "btab"):
            sel_yes = not sel_yes
        elif k == "enter":
            return sel_yes
        elif k == "esc":
            return False
        elif k in ("y", "Y", "д", "Д"):
            return True
        elif k in ("n", "N", "н", "Н"):
            return False


def prompt_text(term: Term, title: str, label: str, default: str = "", validator: Optional[Callable[[str], Optional[str]]] = None,
                hint: str = "", context: Sequence[str] = (), allow_empty: bool = False,
                step: str = "", secret: bool = False) -> Optional[str]:
    """Однострочный ввод. Esc → None. validator возвращает текст ошибки или None.
    secret=True — символы маскируются (токены, пароли)."""
    buf = list(default)
    pos = len(buf)
    err = ""
    fresh = bool(default)   # пока не трогали — первый символ заменяет значение по умолчанию
    while True:
        w, h = term.size()
        bw = min(max(72, vlen(label) + 8), w - (2 if is_compact(w) else 4))
        text = "".join(buf)
        inner = bw - 6
        view_start = max(0, pos - inner + 1)
        shown = [("•" if secret and UNICODE else "*" if secret else ch) for ch in buf[view_start:view_start + inner]]
        s = ""
        for i, ch in enumerate(shown):
            s += st(ch, C.black, C.acc) if (view_start + i) == pos else st(ch, C.acc if fresh else C.white, bold=True)
        if pos == len(buf):
            s += st(" ", C.black, C.acc)
        lines = list(context)
        if context:
            lines.append("")
        lines += [st(x, C.text, bold=True) for x in wrap(label, bw - 4)] + [""]
        lines.append(st(G["sel"], C.acc2) + " " + s)
        lines.append("")
        if err:
            lines += [st(x, C.bad) for x in wrap(f"{G['bad']} {err}", bw - 4)]
        elif hint:
            lines += [st(x, C.dim) for x in wrap(hint, bw - 4)]
        else:
            lines.append("")
        blk = box(lines, bw, title=(f"{title}  {step}" if step else title))
        term.render(frame(term, center_block(blk, term),
                          [("Enter", "далее"), ("Esc", "назад/отмена"), ("Ctrl+U", "очистить")]))
        k = term.key(timeout=1.0)
        if k is None or k == "resize":
            continue
        if k == "enter":
            val = "".join(buf).strip()
            if not val and not allow_empty:
                err = "Поле не может быть пустым."
                continue
            if validator:
                e = validator(val)
                if e:
                    err = e
                    continue
            return val
        if k == "esc":
            return None
        err = ""
        if fresh and len(k) == 1 and k.isprintable():
            buf, pos = [], 0
        fresh = False
        if k == "left":
            pos = max(pos - 1, 0)
        elif k == "right":
            pos = min(pos + 1, len(buf))
        elif k in ("home", "ctrl-a"):
            pos = 0
        elif k in ("end", "ctrl-e"):
            pos = len(buf)
        elif k == "backspace":
            if pos > 0:
                del buf[pos - 1]
                pos -= 1
        elif k == "delete":
            if pos < len(buf):
                del buf[pos]
        elif k == "ctrl-u":
            buf, pos = [], 0
        elif k == "ctrl-w":
            j = pos
            while j > 0 and buf[j - 1] == " ":
                j -= 1
            while j > 0 and buf[j - 1] != " ":
                j -= 1
            del buf[j:pos]
            pos = j
        elif len(k) == 1 and k.isprintable():
            buf.insert(pos, k)
            pos += 1


def pager(term: Term, title: str, lines: Sequence[str], extra: Optional[Dict[str, Tuple[str, Callable[[], Optional[Sequence[str]]]]]] = None,
          start_bottom: bool = False) -> None:
    """Просмотр текста с прокруткой. extra: клавиша → (подпись, функция, возвращающая новые строки или None).
    В компактном режиме строки переносятся, номера строк скрыты."""
    lines = list(lines)
    top = 0
    first = True
    while True:
        w, h = term.size()
        comp = is_compact(w)
        hints_p = [("↑↓", "прокрутка")] if comp else [("↑↓ PgUp PgDn", "прокрутка"), ("g/G", "начало/конец")]
        for k, (lab, _fn) in (extra or {}).items():
            hints_p.append((k, lab))
        hints_p.append(("Esc", "назад"))
        avail = max(h - 4 - footer_extra(term, hints_p), 1)
        if comp:
            view = [seg for ln in lines for seg in wrap_ansi(ln, max(w - 2, 10))]
        else:
            view = lines
        if first and start_bottom:
            top = max(len(view) - avail, 0)
        first = False
        top = max(0, min(top, max(len(view) - avail, 0)))
        body = []
        num_w = len(str(len(view)))
        for i in range(top, min(top + avail, len(view))):
            if comp:
                body.append(" " + view[i])
            else:
                body.append(st(str(i + 1).rjust(num_w), C.faint) + " " + st(G["v"], C.faint) + " " + view[i])
        pct = 100 if len(view) <= avail else int((top + avail) / len(view) * 100)
        hints = hints_p[:-1] + [("Esc", f"назад · {pct}%")]
        with term.section(title):
            term.render(frame(term, body, hints))
        k = term.key(timeout=1.0)
        if k is None or k == "resize":
            continue
        kk = hk(k)
        if k == "up":
            top -= 1
        elif k == "down":
            top += 1
        elif k == "pgup":
            top -= avail - 1
        elif k in ("pgdn", " "):
            top += avail - 1
        elif k == "home" or k == "g":
            top = 0
        elif k == "end" or k == "G":
            top = len(view)
        elif k == "esc" or kk == "q":
            return
        elif extra and kk in extra:
            res = extra[kk][1]()
            if res is not None:
                lines = list(res)
                top = 10 ** 9


def spinner(term: Term, text: str, fn: Callable[[], Any]) -> Any:
    """Показывает анимацию, пока fn выполняется в потоке. Возвращает результат или бросает исключение."""
    box_res: Dict[str, Any] = {}

    def worker() -> None:
        try:
            box_res["v"] = fn()
        except BaseException as exc:  # noqa: BLE001
            box_res["e"] = exc

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    i = 0
    frames = G["spin"]
    while t.is_alive():
        ch = frames[i % len(frames)]
        i += 1
        w, h = term.size()
        blk = box(["", pad(st(ch, C.acc, bold=True) + "  " + st(text, C.text), 54, "c"), ""], 60, title="Подождите")
        term.render(frame(term, center_block(blk, term), []))
        t.join(0.09)
    try:
        termios.tcflush(term.fd, termios.TCIFLUSH)
    except termios.error:
        pass
    if "e" in box_res:
        raise box_res["e"]
    return box_res.get("v")


# ───────────────────────── списки (ядро «IIS-интерфейса») ─────────────────────────

@dataclass
class Col:
    title: str
    get: Union[str, Callable[[Dict[str, Any]], str]]
    width: int = 0                     # 0 — гибкая
    align: str = "l"
    color: Optional[Callable[[Dict[str, Any]], Tuple[int, int, int]]] = None
    min: int = 6
    compact: bool = True               # показывать колонку на узком экране (если нет карточек)


@dataclass
class Act:
    key: str
    label: str
    fn: Callable[[Term, Optional[Dict[str, Any]]], Any]
    needs_row: bool = True
    hint: bool = True


def _cell(row: Dict[str, Any], col: Col) -> str:
    v = col.get(row) if callable(col.get) else row.get(col.get, "")
    return "" if v is None else str(v)


def list_view(term: Term, title: str, columns: Sequence[Col], load: Callable[[], List[Dict[str, Any]]],
              actions: Sequence[Act], detail: Optional[Callable[[Dict[str, Any]], List[str]]] = None,
              empty: str = "Здесь пока ничего нет.", refresh: float = 0, ident: str = "id",
              info: Optional[Callable[[], List[str]]] = None, on_enter: Optional[Callable[[Term, Dict[str, Any]], Any]] = None,
              sel_hint: str = "",
              card: Optional[Callable[[Dict[str, Any]], Tuple[str, str, Tuple[int, int, int]]]] = None) -> None:
    """Список с действиями. На узком экране вместо таблицы — карточки из двух строк (card),
    тап по строке выделяет, повторный тап открывает."""
    rows = _safe_load(load)
    sel, off, flt = 0, 0, ""
    status: Optional[Tuple[str, str]] = None
    last = time.time()
    act_map = {a.key.lower(): a for a in actions}
    hit_row0, hit_map = -100, []
    with term.section(title):
        while True:
            view = [r for r in rows if not flt or flt.lower() in " ".join(_cell(r, c) for c in columns).lower()]
            sel = max(0, min(sel, len(view) - 1)) if view else 0
            if too_small(term):
                draw_too_small(term)
                hit_row0, hit_map = -100, []
            else:
                w, h = term.size()
                comp = is_compact(w)
                use_card = bool(card) and comp
                hints = [("↑↓", "выбор")]
                if on_enter:
                    hints.append(("Enter", sel_hint or "открыть"))
                for a in actions:
                    if a.hint:
                        hints.append((a.key.upper(), a.label))
                if not comp:
                    hints.append(("/", "поиск"))
                hints.append(("Esc", "назад"))
                hb = h - 4 - footer_extra(term, hints, status)
                info_lines = info() if info else []
                if comp:
                    info_lines = [ln for ln in info_lines if ln.strip()][:1]
                dlines: List[str] = []
                if detail and view and hb >= 20 and not comp:
                    dlines = detail(view[sel])
                dh = min(len(dlines) + 2, max(hb // 2 - 1, 6)) if dlines else 0
                flt_n = 1 if flt else 0
                tbl_h = hb - len(info_lines) - dh - flt_n
                body: List[str] = list(info_lines)
                if flt:
                    body.append(" " + st("фильтр:", C.dim) + " " + st(flt, C.acc, bold=True) + st("  (Esc — сбросить)", C.faint))
                head_n = 0 if use_card else 2
                if not use_card:
                    cols = [c for c in columns if c.compact or not comp]
                    usable = w - 4
                    gaps = 2 * (len(cols) - 1)
                    fixed = sum(c.width for c in cols if c.width)
                    flex = [c for c in cols if not c.width]
                    avail_w = max(usable - gaps - fixed, 4 * max(len(flex), 1))
                    nat = {}
                    for c in flex:     # естественная ширина колонки = самая длинная ячейка (и заголовок)
                        nat[id(c)] = max([vlen(_cell(r, c)) for r in view[:400]] + [vlen(c.title), c.min])
                    share, left = {}, list(flex)
                    while left:        # «заливка водой»: узкие колонки целиком, остаток делят широкие
                        fair = max(avail_w - sum(share.values()), 0) // len(left)
                        small = [c for c in left if nat[id(c)] <= fair]
                        if not small:
                            for c in left:
                                share[id(c)] = max(fair, c.min, 4)
                            break
                        for c in small:
                            share[id(c)] = nat[id(c)]
                            left.remove(c)
                    widths = [c.width or share[id(c)] for c in cols]

                def row_lines(i: int) -> List[str]:
                    """Строки записи: текст переносится, ничего не обрезается."""
                    r = view[i]
                    is_sel = i == sel
                    out: List[str] = []
                    if use_card:
                        t1, t2, col = card(r)
                        l1s, l2s = wrap(t1, w - 6) or [""], wrap(t2, w - 6) if t2 else []
                        for n, t in enumerate(l1s):
                            mark = (st(G["sel"] + " ", C.acc, C.selbg) if n == 0 else st("  ", None, C.selbg)) if is_sel else "  "
                            out.append(mark + (st(pad(t, w - 4), col, C.selbg, bold=True) + st("  ", None, C.selbg) if is_sel else st(t, col, bold=True)))
                        for t in l2s:
                            out.append((st("  ", None, C.selbg) + st(pad(t, w - 4), C.text, C.selbg) + st("  ", None, C.selbg)) if is_sel
                                       else "  " + st(t, C.dim))
                        return out
                    wr = [wrap(_cell(r, c), widths[ci]) or [""] for ci, c in enumerate(cols)]
                    for n in range(max(len(x) for x in wr)):
                        cells = []
                        for ci, c in enumerate(cols):
                            txt = pad(wr[ci][n] if n < len(wr[ci]) else "", widths[ci], c.align)
                            fg = c.color(r) if c.color else C.text
                            cells.append(st(txt, fg, C.selbg, bold=True) if is_sel else st(txt, fg))
                        sep = st("  ", None, C.selbg) if is_sel else "  "
                        line = (st(G["sel"] + " " if n == 0 else "  ", C.acc, C.selbg) if is_sel else "  ") + sep.join(cells)
                        if is_sel and COLOR:
                            line += st(" " * max(w - 2 - vlen(line), 0), None, C.selbg)
                        elif is_sel and n == 0:
                            line = ">" + line[1:]
                        out.append(line)
                    return out

                if not use_card:
                    body.append("  " + "  ".join(st(pad(c.title.upper(), widths[i], c.align), C.dim, bold=True)
                                                  for i, c in enumerate(cols)))
                    body.append(" " + st(G["h"] * (w - 2), C.faint))
                if not view:
                    body.append("")
                    for ln in wrap(empty if not flt else "Ничего не найдено по фильтру.", w - 4):
                        body.append("  " + st(ln, C.dim))
                hit_row0 = 2 + len(body) if view else -100
                room = max(tbl_h - head_n, 1)
                heights = [len(row_lines(i)) for i in range(len(view))]
                if sel < off:
                    off = sel
                while off < sel and sum(heights[off:sel + 1]) > room:
                    off += 1
                off = max(0, min(off, max(len(view) - 1, 0)))
                hit_map = []
                used = 0
                for i in range(off, len(view)):
                    if used + heights[i] > room and used > 0:
                        break
                    ls = row_lines(i)
                    body.extend(ls)
                    hit_map.extend([i] * len(ls))
                    used += len(ls)
                while len(body) < len(info_lines) + flt_n + tbl_h:
                    body.append("")
                if dlines:
                    body.extend(box(dlines, w - 2, title="Подробности", height=dh))
                term.render(frame(term, body, hints, status))
            k = term.key(timeout=(refresh if refresh else 1.0))
            if k is None:
                if refresh and time.time() - last >= refresh:
                    rows = _refresh(rows, load, ident, view[sel] if view else None)
                    last = time.time()
                continue
            if k == "resize":
                continue
            status = None
            if k.startswith("click:"):
                _c, _x, cy = k.split(":")
                rel = int(cy) - 1 - hit_row0
                if view and 0 <= rel < len(hit_map):
                    i = hit_map[rel]
                    if i == sel and on_enter:
                        cur = view[sel]
                        status = _run_action(term, lambda: on_enter(term, cur))
                        if isinstance(status, tuple) and status[0] == "top":
                            sel, off, flt = 0, 0, ""
                            status = ("info", status[1]) if status[1] else None
                        rows = _refresh(rows, load, ident, cur)
                    else:
                        sel = i
                continue
            kk = hk(k)
            if k == "up":
                sel -= 1
                if sel < 0:
                    sel = max(len(view) - 1, 0)
            elif k == "down":
                sel += 1
                if sel >= len(view):
                    sel = 0
            elif k == "pgup":
                sel = max(sel - 10, 0)
            elif k == "pgdn":
                sel = min(sel + 10, max(len(view) - 1, 0))
            elif k == "home":
                sel = 0
            elif k == "end":
                sel = max(len(view) - 1, 0)
            elif k == "esc":
                if flt:
                    flt = ""
                else:
                    return
            elif kk == "q" and not flt:
                return
            elif k == "/":
                v = prompt_text(term, "Поиск", "Фильтр списка (пусто — сбросить)", flt, allow_empty=True)
                flt = v or ""
                sel = 0
            elif k == "enter" and on_enter and view:
                cur = view[sel]
                status = _run_action(term, lambda: on_enter(term, cur))
                if isinstance(status, tuple) and status[0] == "top":     # «наверх»: список сменился целиком (например, открыта другая папка)
                    sel, off, flt = 0, 0, ""
                    status = ("info", status[1]) if status[1] else None
                rows = _refresh(rows, load, ident, cur)
            elif kk in act_map or k in act_map:
                a = act_map.get(kk) or act_map.get(k)
                if a is None:
                    continue
                cur = view[sel] if view else None
                if a.needs_row and cur is None:
                    status = ("warn", "Сначала выберите элемент в списке.")
                    continue
                res = _run_action(term, lambda: a.fn(term, cur))
                if res == "quit":
                    return
                status = res
                if isinstance(status, tuple) and status[0] == "top":     # «наверх»: список сменился целиком (например, открыта другая папка)
                    sel, off, flt = 0, 0, ""
                    status = ("info", status[1]) if status[1] else None
                rows = _refresh(rows, load, ident, cur)
                last = time.time()


def _safe_load(load: Callable[[], List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    try:
        return load()
    except Exception as exc:  # noqa: BLE001
        return [{"id": "err", "name": f"Ошибка загрузки: {exc}"}]


def _refresh(rows, load, ident, cur):
    new = _safe_load(load)
    return new


def _run_action(term: Term, fn: Callable[[], Any]) -> Optional[Any]:
    try:
        res = fn()
    except KeyboardInterrupt:
        raise
    except (EOFError, NotInteractive):
        raise
    except Exception as exc:  # noqa: BLE001
        return ("err", f"Ошибка: {exc}")
    if res == "quit":
        return "quit"
    if isinstance(res, tuple) and len(res) == 2:
        return res
    if isinstance(res, str) and res:
        return ("ok", res)
    return None


# ───────────────────────── логотип ─────────────────────────

LOGO = [
    "█▄ █  ",
    "█ ▀█ ▄",
] if UNICODE else ["n. "]


def logo_lines(width: int) -> List[str]:
    """Баннер «n.» + имя приложения с градиентом."""
    name = APP_NAME[2:] if APP_NAME.startswith("n.") else APP_NAME
    name = name.strip()
    if not UNICODE:
        return [pad(st(APP_NAME, C.acc, bold=True), width, "c"), ""]
    big = ["█▀▀▄  ", "█  █  ", "▀  ▀ ▄"]
    sub_t = (APP_TAGLINE + (" · " if APP_TAGLINE and APP_VERSION else "") + (f"v{APP_VERSION}" if APP_VERSION else ""))
    right = ["", st(name, C.text, bold=True), st(sub_t, C.dim)]
    out = []
    for i, a in enumerate(big):
        s = "".join(st(ch, lerp(C.acc, C.blue, j / 5), bold=True) if ch != " " else " " for j, ch in enumerate(a))
        out.append(s + "  " + right[i])
    bw = max(vlen(x) for x in out)
    left = " " * max((width - bw) // 2, 0)
    return [left + x for x in out]
