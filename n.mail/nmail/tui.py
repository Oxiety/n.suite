"""Терминальный клиент nmail: двухпанельный интерфейс в стиле n. VPS STK 2."""
from __future__ import annotations

import imaplib
import os
import re
import ssl
import subprocess
import tempfile
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import config as cfgmod
from . import mailcore
from nui import term as ui
from .mailcore import Attachment, AuthError, Mail, MailError, Parsed
from nui.term import C, G, Term, box, clip, confirm, frame, hjoin, hk, kv, menu, message, pad, prompt_text, rule, spinner, st, vlen, wrap

_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f‪-‮⁦-⁩]")


def clean(s: Any) -> str:
    """Письмо — недоверенный текст: вырезаем управляющие символы (иначе можно «нарисовать» что угодно в терминале)."""
    return _CTRL.sub("", str(s or "").replace("\t", "    "))


# ───────────────────────── соединение с авто-переподключением ─────────────────────────

class Client:
    def __init__(self, cfg: Dict[str, Any], user: str, password: str) -> None:
        self.cfg, self.user, self.password = cfg, user, password
        self.m: Optional[Mail] = None

    def connect(self) -> None:
        self.close()
        self.m = Mail(self.cfg, self.user, self.password).open()

    def close(self) -> None:
        if self.m:
            self.m.close()
        self.m = None

    def run(self, fn: Callable[[Mail], Any]) -> Any:
        for attempt in (0, 1):
            if self.m is None:
                self.connect()
            try:
                return fn(self.m)  # type: ignore[arg-type]
            except (imaplib.IMAP4.abort, ConnectionError, ssl.SSLError, TimeoutError, BrokenPipeError, EOFError):
                self.close()
                if attempt:
                    raise MailError("Связь с почтовым сервером потеряна.")
            except imaplib.IMAP4.error as exc:
                raise MailError(f"IMAP: {exc}") from exc
        return None


# ───────────────────────── вспомогательное ─────────────────────────

def fmt_ts(ts: int) -> str:
    if not ts:
        return ""
    t, n = time.localtime(ts), time.localtime()
    if t[:3] == n[:3]:
        return time.strftime("%H:%M", t)
    if t[0] == n[0]:
        return time.strftime("%d.%m", t)
    return time.strftime("%d.%m.%y", t)


def fmt_full(ts: int, raw: str) -> str:
    return time.strftime("%d.%m.%Y %H:%M", time.localtime(ts)) if ts else clean(raw)


def pick_editor() -> List[str]:
    import shlex
    import shutil
    for var in ("VISUAL", "EDITOR"):
        v = os.environ.get(var)
        if v:
            parts = shlex.split(v)
            if parts and shutil.which(parts[0]):
                return parts
    for cand in ("nano", "vim", "vi"):
        if shutil.which(cand):
            return [cand]
    return ["vi"]


def body_lines(text: str, width: int) -> List[str]:
    out: List[str] = []
    for ln in clean(text).replace("\r", "").split("\n"):
        quoted = ln.lstrip().startswith(">")
        for piece in wrap(ln, max(width, 10)) if ln else [""]:
            out.append(st(piece, C.dim) if quoted else piece)
    while out and not out[-1].strip():
        out.pop()
    return out


def kv_wrapped(key: str, value: str, width: int, color: Any = None, kw: int = 9) -> List[str]:
    """Строка «ключ  значение» с переносом длинного значения (ничего не обрезается; на узком экране ключ идёт отдельной строкой)."""
    vw = width - kw
    if vw < 16:                              # телефон: ключ сверху, значение ниже на всю ширину
        out = [st(key, C.dim)]
        out += [st(x, color) if color else x for x in wrap(value, max(width - 2, 8))]
        return out
    parts = wrap(value, vw) or [""]
    return [kv(key if i == 0 else "", st(x, color) if color else x, kw) for i, x in enumerate(parts)]


def header_lines(p: Parsed, width: int) -> List[str]:
    lines = kv_wrapped("От", clean(p.from_), width, C.acc) + kv_wrapped("Кому", clean(p.to) or "—", width)
    if p.cc:
        lines += kv_wrapped("Копия", clean(p.cc), width)
    lines += kv_wrapped("Дата", fmt_full(p.ts, p.date), width)
    if p.atts:
        lines += kv_wrapped("Вложения", ", ".join(f"{clean(a.name)} ({_size(len(a.data))})" for a in p.atts), width, C.warn)
    return lines


def _size(n: int) -> str:
    return f"{n} Б" if n < 1024 else f"{n / 1024:.0f} КБ" if n < 1048576 else f"{n / 1048576:.1f} МБ"


# ───────────────────────── вход ─────────────────────────

def login(term: Term, cfg: Dict[str, Any]) -> Optional[Client]:
    user = cfg.get("user") or (cfg["allowed_users"][0] if cfg.get("allowed_users") else os.environ.get("USER", ""))
    password = cfgmod.resolve_password(cfg)
    for attempt in range(4):
        if not password:
            u = prompt_text(term, "Вход", f"Логин на {cfg['domain']}", user, hint="Логин почтового ящика на сервере (тот же, что для IMAP/SMTP).")
            if u is None:
                return None
            user = u
            p = prompt_text(term, "Вход", f"Пароль для {user}", "", secret=True, hint="Пароль нигде не сохраняется.")
            if p is None:
                return None
            password = p
        cl = Client(cfg, user, password)
        try:
            spinner(term, "Подключаюсь к почтовому серверу…", cl.connect)
            return cl
        except AuthError:
            message(term, "Не вошли", ["Неверный логин или пароль."], "err")
            password = ""
        except MailError as exc:
            message(term, "Нет связи", [str(exc)], "err")
            return None
    return None


# ───────────────────────── написать / ответить ─────────────────────────

def compose(term: Term, cl: Client, draft: Optional[Dict[str, str]] = None) -> Optional[str]:
    """Возвращает текст для статусной строки (или None, если отменили)."""
    d = draft or {}
    cfg = cl.cfg
    with term.section("Новое письмо" if not d.get("in_reply_to") else "Ответ"):
        def v_to(s: str) -> Optional[str]:
            try:
                mailcore.parse_recipients(s)
            except MailError as exc:
                return str(exc)
            return None
        to = prompt_text(term, "Новое письмо", "Кому (несколько — через запятую)", d.get("to", ""), validator=v_to, step="1/4")
        if to is None:
            return None
        cc = d.get("cc", "")
        if cc:
            c2 = prompt_text(term, "Новое письмо", "Копия", cc, validator=v_to, allow_empty=True, step="1/4")
            if c2 is None:
                return None
            cc = c2
        subj = prompt_text(term, "Новое письмо", "Тема", d.get("subject", ""), allow_empty=True, step="2/4")
        if subj is None:
            return None
        # текст — во внешнем редакторе (как и конфиги в STK)
        fd, path = tempfile.mkstemp(prefix="nmail-", suffix=".txt")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(d.get("body", ""))
            os.chmod(path, 0o600)
            with term.suspended(wait=False):
                subprocess.call(pick_editor() + [path])
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                body = fh.read().rstrip() + "\n"
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
        if not body.strip():
            if not confirm(term, ["Текст письма пустой. Отправить всё равно?"], "Пустое письмо"):
                return None

        def v_files(s: str) -> Optional[str]:
            for part in [x.strip() for x in s.split(",") if x.strip()]:
                p = os.path.expanduser(part)
                if not os.path.isfile(p):
                    return f"Нет такого файла: {part}"
                if not os.access(p, os.R_OK):
                    return f"Нет доступа к файлу: {part}"
            return None
        fl = prompt_text(term, "Новое письмо", "Вложения: пути к файлам через запятую (Enter: без вложений)", "", validator=v_files,
                         allow_empty=True, step="3/4")
        if fl is None:
            return None
        atts: List[Attachment] = []
        import mimetypes
        for part in [x.strip() for x in fl.split(",") if x.strip()]:
            p = os.path.expanduser(part)
            with open(p, "rb") as fh:
                atts.append(Attachment(os.path.basename(p), mimetypes.guess_type(p)[0] or "application/octet-stream", fh.read()))
        try:
            msg, rcpts = mailcore.build_message(cfg, cl.user, to, subj, body, cc=cc, attachments=atts,
                                                in_reply_to=d.get("in_reply_to", ""), references=d.get("references", ""))
        except MailError as exc:
            message(term, "Не получилось", [str(exc)], "err")
            return None
        info = [kv("От", mailcore.from_address(cfg, cl.user), 8), kv("Кому", to, 8)]
        if cc:
            info.append(kv("Копия", cc, 8))
        info += [kv("Тема", subj or st("(без темы)", C.faint), 8), kv("Вложения", f"{len(atts)}" if atts else "нет", 8)]
        if not confirm(term, info, "Отправить письмо?", yes="Отправить", no="Отмена", default_yes=True):
            return None
        try:
            warns = spinner(term, "Отправляю…", lambda: mailcore.send(cfg, cl.user, cl.password, msg, rcpts))
        except MailError as exc:
            message(term, "Письмо не отправлено", [str(exc)], "err")
            return None
        if warns:
            message(term, "Отправлено, но…", warns, "warn")
        return "Письмо отправлено."


# ───────────────────────── главный экран ─────────────────────────

class View:
    def __init__(self) -> None:
        self.role = "inbox"
        self.rows: List[Dict[str, Any]] = []
        self.total = 0
        self.sel = 0
        self.off = 0
        self.scroll = 0
        self.bodies: Dict[Tuple[str, int], Any] = {}
        self.counts: Dict[str, int] = {}
        self.last = time.time()
        self.err = ""

    def cur(self) -> Optional[Dict[str, Any]]:
        return self.rows[self.sel] if 0 <= self.sel < len(self.rows) else None


def _fname(cl: Client, v: View) -> str:
    return cl.run(lambda m: m.folders()[v.role].name)


def reload(term: Term, cl: Client, v: View, keep_uid: Optional[int] = None) -> None:
    limit = max(int(cl.cfg.get("page_size", 50)) * 2, 100)

    def work() -> Tuple[List[Dict[str, Any]], int, Dict[str, int]]:
        def f(m: Mail):
            fl = m.folder_list()
            counts = {x.role: x.unseen for x in fl}
            info = m.folders()[v.role]
            if not info.exists:
                return [], 0, counts
            rows, total = m.list_messages(info.name, 0, limit, previews=False)
            return rows, total, counts
        return cl.run(f)
    v.rows, v.total, v.counts = spinner(term, "Обновляю список…", work)
    v.bodies.clear()
    v.err = ""
    v.last = time.time()
    v.scroll = 0
    if keep_uid is not None:
        for i, r in enumerate(v.rows):
            if r["uid"] == keep_uid:
                v.sel = i
                break
    v.sel = max(0, min(v.sel, len(v.rows) - 1))


def ensure_body(cl: Client, v: View) -> Optional[Parsed]:
    r = v.cur()
    if not r:
        return None
    key = (v.role, r["uid"])
    if key not in v.bodies:
        try:
            p = cl.run(lambda m: m.get(m.folders()[v.role].name, r["uid"], mark_seen=True))
            v.bodies[key] = p
            if not r["seen"]:
                r["seen"] = True
                if v.counts.get(v.role):
                    v.counts[v.role] -= 1
        except MailError as exc:
            v.bodies[key] = str(exc)
    b = v.bodies[key]
    return b if isinstance(b, Parsed) else None


def draw(term: Term, cl: Client, v: View, status: Optional[Tuple[str, str]]) -> None:
    if ui.too_small(term):
        ui.draw_too_small(term)
        return
    w, h = term.size()
    avail = h - 4
    # вкладки папок
    tabs = ""
    for i, (role, _d, title, _f, _a) in enumerate(mailcore.ROLES, 1):
        n = v.counts.get(role, 0)
        lab = f"{i} {title}" + (f" {n}" if n and role != "trash" else "")
        tabs += (st(f" {lab} ", C.black, C.acc, bold=True) if role == v.role else
                 st(f" {i} ", C.acc2, bold=True) + st(title, C.text) + (st(f" {n}", C.warn, bold=True) if n and role != "trash" else "") + " ") + " "
    area = avail - 1
    side = w >= 130
    if side:
        lw = max(56, w * 45 // 100)
        pw, lh, ph = w - lw - 1, area, area
    else:
        lw = pw = w
        lh = max(7, area * 2 // 5)
        ph = area - lh
    # список
    rows_vis = max(lh - 2, 1)
    if v.sel < v.off:
        v.off = v.sel
    if v.sel >= v.off + rows_vis:
        v.off = v.sel - rows_vis + 1
    inner = lw - 4
    sent = v.role == "sent"
    whow = max(14, min(24, inner // 4))
    out = []
    for i in range(v.off, min(v.off + rows_vis, len(v.rows))):
        r = v.rows[i]
        on = i == v.sel
        bg = C.selbg if on else None
        unread = not r["seen"] and not sent
        who = clean((("→ " + (r["to_name"] or r["to"])) if sent else (r["from_name"] or r["from"])))
        subj = clean(r["subject"]) or "(без темы)"
        line = (st(G["dot"] + " " if unread else "  ", C.acc, bg, bold=True) +
                st(pad(fmt_ts(r["ts"]), 6), C.dim, bg) + st(" ", None, bg) +
                st(pad(who, whow), C.white if unread else C.text, bg, bold=unread) + st(" ", None, bg) +
                st(pad(subj, max(inner - whow - 11, 4)), C.white if unread else C.dim, bg, bold=unread))
        out.append(pad(line, inner) if not ui.COLOR else line + st(" " * max(inner - vlen(line), 0), None, bg))
    if not v.rows:
        out = [st("Здесь пусто.", C.dim)]
    ttl = f"{mailcore.ROLE_TITLE[v.role]} · {v.total}" if v.total else mailcore.ROLE_TITLE[v.role]
    lbox = box(out, lw, title=ttl, height=lh)
    # предпросмотр
    p = ensure_body(cl, v)
    r = v.cur()
    pl: List[str] = []
    ptitle = "Письмо"
    if r is None:
        pl = [st("Выберите письмо в списке.", C.dim)]
    elif p is None:
        err = v.bodies.get((v.role, r["uid"]))
        pl = [st(str(err or "Не удалось прочитать письмо."), C.bad)]
    else:
        iw = pw - 4
        subj = clean(p.subject) or "(без темы)"
        ptitle = clip(subj, pw - 6)
        pl = header_lines(p, iw)
        if vlen(subj) > pw - 6:             # тема не поместилась в заголовок рамки: показываем целиком в тексте
            pl = kv_wrapped("Тема", subj, iw) + pl
        pl = pl + [st(G["h"] * iw, C.faint)] + body_lines(p.text or "(пустое письмо)", iw)
    pv = max(ph - 2, 1)
    v.scroll = max(0, min(v.scroll, max(len(pl) - pv, 0)))
    pbox = box(pl[v.scroll: v.scroll + pv], pw, title=ptitle, height=ph)
    body = [" " + tabs] + (hjoin(lbox, pbox, lw) if side else lbox + pbox)
    hints = [("↑↓", "письма"), ("Enter", "открыть"), ("N", "написать"), ("R", "ответить"), ("D", "удалить"),
             ("U", "обновить"), ("Tab", "папка"), ("PgUp/Dn", "текст"), ("Q", "выход")]
    term.render(frame(term, body, hints, status, crumbs=[mailcore.ROLE_TITLE[v.role], cl.user + "@" + cl.cfg["domain"]]))


def save_attachments(term: Term, cl: Client, p: Parsed) -> Optional[str]:
    if not p.atts:
        return "В этом письме нет вложений."
    chosen = p.atts
    if len(p.atts) > 1:
        items = [("0", "Все вложения", f"{len(p.atts)} шт.")] + [
            (str(i), clean(a.name), _size(len(a.data))) for i, a in enumerate(p.atts, 1)]
        pick = menu(term, "Сохранить вложения", items, keys=False, width=70)
        if pick is None:
            return None
        chosen = p.atts if pick == "0" else [p.atts[int(pick) - 1]]
    default = cl.cfg.get("download_dir") or os.path.join(os.path.expanduser("~"), "Downloads")
    if not os.path.isdir(os.path.expanduser(default)):
        default = os.getcwd()
    dest = prompt_text(term, "Сохранить в папку", "Каталог", default)
    if dest is None:
        return None
    dest = os.path.expanduser(dest)
    try:
        os.makedirs(dest, exist_ok=True)
        saved = []
        for a in chosen:
            base = re.sub(r"[\x00-\x1f/\\]", "_", clean(a.name)).strip(". ") or "attachment"
            target, n = os.path.join(dest, base), 1
            stem, ext = os.path.splitext(base)
            while os.path.exists(target):          # ничего не перезаписываем
                target, n = os.path.join(dest, f"{stem} ({n}){ext}"), n + 1
            with open(target, "wb") as fh:
                fh.write(a.data)
            saved.append(target)
    except OSError as exc:
        message(term, "Не сохранилось", [str(exc)], "err")
        return None
    return f"Сохранено: {', '.join(os.path.basename(s) for s in saved)} → {dest}"


def open_full(term: Term, cl: Client, v: View, p: Parsed) -> Optional[str]:
    w, _h = term.size()
    iw = max(w - 8, 20)
    subj = clean(p.subject) or "(без темы)"
    lines = (kv_wrapped("Тема", subj, iw) if vlen(subj) > max(w - 24, 12) else []) + header_lines(p, iw) \
        + [st(G["h"] * iw, C.faint)] + body_lines(p.text or "(пустое письмо)", iw)
    result: List[Optional[str]] = [None]

    def do_reply() -> Optional[List[str]]:
        result[0] = compose(term, cl, mailcore.reply_draft(p, mailcore.from_address(cl.cfg, cl.user)))
        return None

    def do_save() -> Optional[List[str]]:
        result[0] = save_attachments(term, cl, p)
        return None
    ui.pager(term, clip(clean(p.subject) or "Письмо", max(w - 24, 12)), lines, extra={"r": ("ответить", do_reply), "a": ("вложения", do_save)})
    return result[0]


def run(term: Term, cfg: Dict[str, Any]) -> int:
    cl = login(term, cfg)
    if cl is None:
        return 1
    v = View()
    status: Optional[Tuple[str, str]] = None
    try:
        try:
            reload(term, cl, v)
        except MailError as exc:
            message(term, "Ошибка", [str(exc)], "err")
            return 1
        while True:
            draw(term, cl, v, status)
            status = None
            k = term.key(timeout=1.0)
            if k is None:
                if time.time() - v.last > 120:           # мягкое автообновление
                    try:
                        reload(term, cl, v, keep_uid=(v.cur() or {}).get("uid"))
                    except MailError as exc:
                        v.last = time.time()
                        status = ("warn", str(exc))
                continue
            if k == "resize":
                continue
            kk = hk(k)
            r = v.cur()
            try:
                if k == "up" or kk == "k" and len(k) == 1 and k.islower():
                    v.sel, v.scroll = max(v.sel - 1, 0), 0
                elif k == "down" or kk == "j" and len(k) == 1 and k.islower():
                    v.sel, v.scroll = min(v.sel + 1, max(len(v.rows) - 1, 0)), 0
                elif k == "home":
                    v.sel, v.scroll = 0, 0
                elif k == "end":
                    v.sel, v.scroll = max(len(v.rows) - 1, 0), 0
                elif k == "pgdn" or k == " ":
                    v.scroll += max(term.size()[1] // 3, 3)
                elif k == "pgup" or kk == "b":
                    v.scroll = max(v.scroll - max(term.size()[1] // 3, 3), 0)
                elif k in ("tab", "btab", "1", "2", "3", "4"):
                    roles = [x[0] for x in mailcore.ROLES]
                    if k.isdigit():
                        v.role = roles[int(k) - 1]
                    else:
                        v.role = roles[(roles.index(v.role) + (1 if k == "tab" else -1)) % len(roles)]
                    v.sel = v.off = 0
                    reload(term, cl, v)
                elif kk == "q" or k == "esc":
                    return 0
                elif kk == "u":
                    reload(term, cl, v, keep_uid=r["uid"] if r else None)
                    status = ("ok", "Список обновлён.")
                elif kk == "n":
                    s = compose(term, cl)
                    if s:
                        status = ("ok", s)
                        if v.role == "sent":
                            reload(term, cl, v)
                elif kk == "r" and r:
                    p = ensure_body(cl, v)
                    if p is None:
                        status = ("warn", "Письмо не прочитано — отвечать не на что.")
                        continue
                    s = compose(term, cl, mailcore.reply_draft(p, mailcore.from_address(cl.cfg, cl.user), all_=k.isupper()))
                    if s:
                        status = ("ok", s)
                elif k == "enter" and r:
                    p = ensure_body(cl, v)
                    if p is not None:
                        s = open_full(term, cl, v, p)
                        if s:
                            status = ("ok", s)
                elif kk == "a" and r:
                    p = ensure_body(cl, v)
                    if p is not None:
                        status = ("ok", s) if (s := save_attachments(term, cl, p)) else None
                elif kk == "d" and r:
                    perm = v.role == "trash"
                    if perm and not confirm(term, ["Удалить письмо из корзины навсегда?"], "Удаление", danger=True):
                        continue
                    res = spinner(term, "Удаляю…", lambda: cl.run(lambda m: m.delete(m.folders()[v.role].name, r["uid"])))
                    reload(term, cl, v)
                    status = ("ok", "Удалено навсегда." if res == "purged" else "Перемещено в корзину.")
                elif kk == "m" and r:
                    new = not r["seen"]
                    cl.run(lambda m: m.set_seen(m.folders()[v.role].name, r["uid"], new))
                    r["seen"] = new
                    v.counts[v.role] = max(v.counts.get(v.role, 0) + (-1 if new else 1), 0)
                    status = ("ok", "Отмечено прочитанным." if new else "Отмечено непрочитанным.")
                elif kk == "s" and r and v.role != "sent":
                    dest = "inbox" if v.role == "junk" else "junk"
                    spinner(term, "Перемещаю…", lambda: cl.run(lambda m: m.move(
                        m.folders()[v.role].name, r["uid"], m.folders()[dest].name)))
                    reload(term, cl, v)
                    status = ("ok", "Возвращено во входящие." if dest == "inbox" else "Отправлено в спам.")
            except MailError as exc:
                status = ("err", str(exc))
    except (KeyboardInterrupt, EOFError):
        return 0
    finally:
        cl.close()
