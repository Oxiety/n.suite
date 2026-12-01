"""Почтовое ядро n. mail: IMAP (Dovecot), SMTP (Postfix submission), разбор писем.

Только стандартная библиотека. Этим модулем пользуются и терминальный клиент, и веб-часть.
"""
from __future__ import annotations

import email
import email.policy
import email.utils
import html as htmllib
import imaplib
import mimetypes
import re
import smtplib
import socket
import ssl
import time
from dataclasses import dataclass, field
from email.message import EmailMessage
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Sequence, Tuple


class MailError(Exception):
    """Ошибка с человекочитаемым текстом (его можно показывать пользователю)."""


class AuthError(MailError):
    pass


def net_reason(exc: BaseException) -> str:
    """Короткое понятное описание сетевой ошибки (вместо английского текста системы)."""
    if isinstance(exc, ConnectionRefusedError):
        return "соединение отклонено: служба не запущена или не установлена"
    if isinstance(exc, socket.gaierror):
        return "имя сервера не найдено (проверьте адрес в конфигурации)"
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "истекло время ожидания ответа"
    if isinstance(exc, ssl.SSLCertVerificationError):
        return "сертификат сервера не прошёл проверку (при необходимости установите imap_verify/smtp_verify в false)"
    if isinstance(exc, ssl.SSLError):
        return "ошибка TLS-соединения (проверьте порт и параметры imap_ssl/smtp_starttls)"
    if isinstance(exc, (ConnectionResetError, BrokenPipeError, EOFError)):
        return "соединение разорвано сервером"
    return str(exc) or exc.__class__.__name__


# ───────────────────────── папки ─────────────────────────

# роль → (имя по умолчанию, заголовок, special-use флаг, подходящие названия)
ROLES: List[Tuple[str, str, str, str, Tuple[str, ...]]] = [
    ("inbox", "INBOX", "Входящие", "", ("inbox",)),
    ("sent", "Sent", "Отправленные", "\\sent", ("sent", "sent items", "sent messages", "отправленные")),
    ("junk", "Junk", "Спам", "\\junk", ("junk", "spam", "junk e-mail", "junk email", "спам")),
    ("trash", "Trash", "Корзина", "\\trash", ("trash", "deleted items", "deleted messages", "bin", "корзина")),
]
ROLE_TITLE = {r[0]: r[2] for r in ROLES}


@dataclass
class Folder:
    role: str
    name: str            # реальное имя на сервере
    title: str
    exists: bool = True
    unseen: int = 0
    total: int = 0


def q(name: str) -> str:
    """Имя ящика для IMAP-команды (в кавычках, с экранированием)."""
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


_LIST_RE = re.compile(r'^\((?P<flags>[^)]*)\)\s+(?:"(?:[^"\\]|\\.)*"|NIL)\s+(?P<name>.+)$')


def _unq(s: str) -> str:
    s = s.strip()
    if s.startswith('"') and s.endswith('"') and len(s) >= 2:
        return re.sub(r"\\(.)", r"\1", s[1:-1])
    return s


# ───────────────────────── разбор ответов FETCH ─────────────────────────

_START_RE = re.compile(r"^\d+ \(")
_LIT_TAIL_RE = re.compile(r"BODY\[(?P<sec>[^\]]*)\](?:<\d+>)? \{\d+\}$", re.I)


def parse_fetch(data: Sequence[Any]) -> List[Dict[str, Any]]:
    """Ответ imaplib на UID FETCH → список {uid, flags, size, parts{раздел: bytes}}."""
    msgs: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    for item in data:
        if isinstance(item, tuple):
            desc = item[0].decode("latin-1")
            lit = item[1]
            if _START_RE.match(desc) or cur is None:
                cur = {"meta": "", "parts": {}}
                msgs.append(cur)
            m = _LIT_TAIL_RE.search(desc)
            if m:
                cur["parts"][m.group("sec").upper()] = lit
                desc = desc[: m.start()]
            cur["meta"] += desc + " "
        elif isinstance(item, (bytes, bytearray)):
            s = bytes(item).decode("latin-1")
            if _START_RE.match(s):
                cur = {"meta": "", "parts": {}}
                msgs.append(cur)
            if cur is not None:
                cur["meta"] += s + " "
    out: List[Dict[str, Any]] = []
    for m in msgs:
        meta = m["meta"]
        mu = re.search(r"UID (\d+)", meta)
        if not mu:
            continue
        mf = re.search(r"FLAGS \(([^)]*)\)", meta)
        ms = re.search(r"RFC822\.SIZE (\d+)", meta)
        out.append({
            "uid": int(mu.group(1)),
            "flags": [f for f in (mf.group(1).split() if mf else [])],
            "size": int(ms.group(1)) if ms else 0,
            "parts": m["parts"],
        })
    return out


# ───────────────────────── разбор писем ─────────────────────────

POLICY = email.policy.default


def _hdr(msg: Any, name: str) -> str:
    try:
        v = msg.get(name)
        return "" if v is None else " ".join(str(v).split())
    except Exception:  # noqa: BLE001 — кривые заголовки не должны ронять список
        try:
            return " ".join(str(msg.get(name, "")).split())
        except Exception:  # noqa: BLE001
            return ""


def split_addr(value: str) -> Tuple[str, str]:
    name, addr = email.utils.parseaddr(value or "")
    return name.strip(), addr.strip()


def addr_label(value: str) -> str:
    """«Имя <адрес>» → «Имя»; если имени нет — адрес."""
    name, addr = split_addr(value)
    return name or addr or value or ""


def date_ts(value: str) -> int:
    try:
        return int(email.utils.parsedate_to_datetime(value).timestamp())
    except Exception:  # noqa: BLE001
        return 0


class _Text(HTMLParser):
    BLOCK = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "table", "hr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: List[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head", "title"):
            self.skip += 1
        elif tag in self.BLOCK:
            self.out.append("\n")
        elif tag == "td" or tag == "th":
            self.out.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head", "title"):
            self.skip = max(self.skip - 1, 0)
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_to_text(src: str) -> str:
    p = _Text()
    try:
        p.feed(src)
        p.close()
    except Exception:  # noqa: BLE001
        return re.sub(r"<[^>]+>", " ", src)
    text = "".join(p.out).replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _text_of(part: Any) -> str:
    try:
        return part.get_content()
    except Exception:  # noqa: BLE001 — неизвестная кодировка, битый base64
        raw = part.get_payload(decode=True) or b""
        cs = part.get_content_charset() or "utf-8"
        try:
            return raw.decode(cs, "replace")
        except LookupError:
            return raw.decode("utf-8", "replace")


@dataclass
class Attachment:
    name: str
    ctype: str
    data: bytes


@dataclass
class Parsed:
    subject: str = ""
    from_: str = ""
    to: str = ""
    cc: str = ""
    reply_to: str = ""
    date: str = ""
    ts: int = 0
    message_id: str = ""
    in_reply_to: str = ""
    references: str = ""
    text: str = ""
    html: str = ""
    cids: Dict[str, Tuple[str, bytes]] = field(default_factory=dict)
    atts: List[Attachment] = field(default_factory=list)


def parse_message(raw: bytes) -> Parsed:
    msg = email.message_from_bytes(raw, policy=POLICY)
    p = Parsed(
        subject=_hdr(msg, "Subject"), from_=_hdr(msg, "From"), to=_hdr(msg, "To"), cc=_hdr(msg, "Cc"),
        reply_to=_hdr(msg, "Reply-To"), date=_hdr(msg, "Date"), message_id=_hdr(msg, "Message-ID"),
        in_reply_to=_hdr(msg, "In-Reply-To"), references=_hdr(msg, "References"),
    )
    p.ts = date_ts(p.date)
    plain = html = None
    try:
        plain = msg.get_body(("plain",))
        html = msg.get_body(("html",))
    except Exception:  # noqa: BLE001
        pass
    if plain is not None:
        p.text = _text_of(plain)
    if html is not None:
        p.html = _text_of(html)
    if not p.text and p.html:
        p.text = html_to_text(p.html)
    for part in msg.walk():
        if part.is_multipart() or part is plain or part is html:
            continue
        ctype = part.get_content_type()
        cid = (part.get("Content-ID") or "").strip().strip("<>")
        data = part.get_payload(decode=True) or b""
        if cid and ctype.startswith("image/"):
            p.cids[cid] = (ctype, data)
        fname = None
        try:
            fname = part.get_filename()
        except Exception:  # noqa: BLE001
            pass
        disp = part.get_content_disposition()
        if ctype == "message/rfc822":
            inner = part.get_payload()
            if isinstance(inner, list) and inner:
                data = inner[0].as_bytes()
        if disp == "attachment" or fname or (ctype not in ("text/plain", "text/html") and not cid):
            if not fname:
                ext = mimetypes.guess_extension(ctype) or ".bin"
                fname = f"вложение-{len(p.atts) + 1}{ext}"
            p.atts.append(Attachment(fname, ctype, data))
    return p


def make_preview(hdr: bytes, text: bytes, n: int = 140) -> str:
    """Короткий превью по первым байтам тела (best effort, ошибки глотаем)."""
    try:
        raw = hdr.rstrip(b"\r\n") + b"\r\n\r\n" + text
        msg = email.message_from_bytes(raw, policy=POLICY)
        part = None
        if msg.is_multipart():
            subs = [x for x in msg.walk() if not x.is_multipart()]
            part = next((x for x in subs if x.get_content_type() == "text/plain"), None) or \
                next((x for x in subs if x.get_content_type() == "text/html"), None)
        elif msg.get_content_maintype() == "text":
            part = msg
        if part is None:
            return ""
        body = part.get_payload(decode=True) or b""
        cs = part.get_content_charset() or "utf-8"
        try:
            s = body.decode(cs, "replace")
        except LookupError:
            s = body.decode("utf-8", "replace")
        if part.get_content_type() == "text/html":
            s = html_to_text(s)
        s = " ".join(s.split())
        return s[:n]
    except Exception:  # noqa: BLE001
        return ""


# ───────────────────────── IMAP ─────────────────────────

LIST_FIELDS = "FROM TO CC SUBJECT DATE MESSAGE-ID CONTENT-TYPE CONTENT-TRANSFER-ENCODING"


def _ctx(verify: bool) -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    if not verify:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


class Mail:
    """Одно IMAP-соединение. Использование: with Mail(cfg, user, password) as m: ..."""

    def __init__(self, cfg: Dict[str, Any], user: str, password: str) -> None:
        self.cfg, self.user, self.password = cfg, user, password
        self.M: Optional[imaplib.IMAP4] = None
        self._folders: Optional[Dict[str, Folder]] = None
        self._sel: Tuple[str, bool] = ("", True)

    # — соединение —
    def open(self) -> "Mail":
        c = self.cfg
        try:
            if c["imap_ssl"]:
                self.M = imaplib.IMAP4_SSL(c["imap_host"], c["imap_port"], ssl_context=_ctx(c["imap_verify"]), timeout=25)
            else:
                self.M = imaplib.IMAP4(c["imap_host"], c["imap_port"], timeout=25)
        except (OSError, imaplib.IMAP4.error, EOFError) as exc:
            hint = " Проверьте, что Dovecot установлен и запущен: systemctl status dovecot." if isinstance(exc, ConnectionRefusedError) else ""
            raise MailError(f"Не удалось подключиться к IMAP ({c['imap_host']}:{c['imap_port']}): {net_reason(exc)}.{hint}") from exc
        try:
            if self.password.isascii():
                self.M.login(self.user, self.password)
            else:
                self.M.authenticate("PLAIN", lambda _x: f"\0{self.user}\0{self.password}".encode("utf-8"))
        except imaplib.IMAP4.error as exc:
            self.close()
            if re.search(r"UNAVAILABLE|TEMP|too many|rate.?limit|try again", str(exc), re.I):
                raise MailError("Почтовый сервер временно отклонил вход (перегрузка или лимит соединений). Повторите попытку позже.") from exc
            raise AuthError("Неверный логин или пароль.") from exc
        except (OSError, EOFError) as exc:
            self.close()
            raise MailError(f"IMAP: {net_reason(exc)}") from exc
        return self

    def close(self) -> None:
        M, self.M = self.M, None
        if M is None:
            return
        try:
            M.logout()
        except Exception:  # noqa: BLE001
            try:
                M.shutdown()
            except Exception:  # noqa: BLE001
                pass

    def __enter__(self) -> "Mail":
        return self.open()

    def __exit__(self, *exc: Any) -> None:
        self.close()

    @property
    def imap(self) -> imaplib.IMAP4:
        if self.M is None:
            raise MailError("Нет соединения с почтовым сервером.")
        return self.M

    def _ok(self, res: Tuple[str, Any], what: str) -> Any:
        typ, data = res
        if typ != "OK":
            raise MailError(f"IMAP: {what} — {b' '.join(x for x in data if isinstance(x, bytes)).decode('utf-8', 'replace') or typ}")
        return data

    # — папки —
    def folders(self) -> Dict[str, Folder]:
        """Четыре «роли»: inbox/sent/junk/trash → реальные имена (по special-use флагам или по названию)."""
        if self._folders is not None:
            return self._folders
        data = self._ok(self.imap.list(), "LIST")
        found: Dict[str, str] = {}
        by_name: Dict[str, str] = {}
        for raw in data:
            if not isinstance(raw, (bytes, bytearray)):
                continue
            m = _LIST_RE.match(bytes(raw).decode("utf-8", "replace"))
            if not m:
                continue
            flags = m.group("flags").lower().split()
            if "\\noselect" in flags:
                continue
            name = _unq(m.group("name"))
            by_name[name.lower()] = name
            for role, _d, _t, flag, _alts in ROLES:
                if flag and flag in flags and role not in found:
                    found[role] = name
        res: Dict[str, Folder] = {}
        for role, default, title, _flag, alts in ROLES:
            name = found.get(role)
            if not name:
                name = next((by_name[a] for a in alts if a in by_name), None)
            res[role] = Folder(role, name or default, title, exists=name is not None or role == "inbox")
        self._folders = res
        return res

    def role_of(self, name: str) -> str:
        for f in self.folders().values():
            if f.name == name:
                return f.role
        return ""

    def ensure(self, name: str) -> None:
        for f in self.folders().values():
            if f.name == name and f.exists:
                return
        typ, _ = self.imap.create(q(name))
        if typ == "OK":
            try:
                self.imap.subscribe(q(name))
            except Exception:  # noqa: BLE001
                pass
        for f in self.folders().values():
            if f.name == name:
                f.exists = True

    def status(self, name: str) -> Tuple[int, int]:
        """(всего, непрочитанных)."""
        try:
            typ, data = self.imap.status(q(name), "(MESSAGES UNSEEN)")
        except imaplib.IMAP4.error:
            return 0, 0
        if typ != "OK" or not data or not data[0]:
            return 0, 0
        s = data[0].decode("utf-8", "replace") if isinstance(data[0], bytes) else str(data[0])
        mm = re.search(r"MESSAGES (\d+)", s)
        mu = re.search(r"UNSEEN (\d+)", s)
        return (int(mm.group(1)) if mm else 0, int(mu.group(1)) if mu else 0)

    def folder_list(self) -> List[Folder]:
        out = []
        for f in self.folders().values():
            if f.exists:
                f.total, f.unseen = self.status(f.name)
            out.append(f)
        return out

    def select(self, name: str, readonly: bool = True) -> int:
        typ, data = self.imap.select(q(name), readonly=readonly)
        if typ != "OK":
            raise MailError(f"Папка «{name}» недоступна.")
        self._sel = (name, readonly)
        try:
            return int(data[0])
        except (TypeError, ValueError):
            return 0

    # — список писем —
    def list_messages(self, folder: str, offset: int = 0, limit: int = 50, previews: bool = True) -> Tuple[List[Dict[str, Any]], int]:
        """Новые сверху. Возвращает (письма, всего в папке)."""
        self.select(folder, readonly=True)
        typ, data = self.imap.uid("SEARCH", None, "ALL")
        if typ != "OK":
            raise MailError("IMAP: не удалось получить список писем.")
        uids = [int(x) for x in (data[0] or b"").split()]
        uids.sort(reverse=True)
        total = len(uids)
        page = uids[offset: offset + limit]
        if not page:
            return [], total
        items = f"(UID FLAGS RFC822.SIZE BODY.PEEK[HEADER.FIELDS ({LIST_FIELDS})]"
        if previews:
            items += " BODY.PEEK[TEXT]<0.2500>"
        items += ")"
        typ, data = self.imap.uid("FETCH", ",".join(str(u) for u in page), items)
        if typ != "OK":
            raise MailError("IMAP: не удалось прочитать заголовки.")
        by_uid = {m["uid"]: m for m in parse_fetch(data)}
        out = []
        for u in page:
            m = by_uid.get(u)
            if not m:
                continue
            hdr = next((v for k, v in m["parts"].items() if k.startswith("HEADER")), b"")
            body = m["parts"].get("TEXT", b"")
            h = email.message_from_bytes(hdr, policy=POLICY)
            frm, to = _hdr(h, "From"), _hdr(h, "To")
            out.append({
                "uid": u,
                "from": frm, "from_name": addr_label(frm), "to": to, "to_name": addr_label(to.split(",")[0]) if to else "",
                "subject": _hdr(h, "Subject"),
                "ts": date_ts(_hdr(h, "Date")),
                "seen": "\\Seen" in m["flags"],
                "flagged": "\\Flagged" in m["flags"],
                "size": m["size"],
                "attach": "multipart/mixed" in _hdr(h, "Content-Type").lower(),
                "preview": make_preview(hdr, body) if previews and body else "",
            })
        return out, total

    # — одно письмо —
    def fetch_raw(self, folder: str, uid: int, mark_seen: bool = True) -> bytes:
        self.select(folder, readonly=not mark_seen)
        data = self._ok(self.imap.uid("FETCH", str(uid), "(FLAGS BODY.PEEK[])"), "FETCH")
        for m in parse_fetch(data):
            if m["uid"] == uid and "" in m["parts"]:
                if mark_seen and "\\Seen" not in m["flags"]:
                    self.imap.uid("STORE", str(uid), "+FLAGS", "(\\Seen)")
                return m["parts"][""]
        raise MailError("Письмо не найдено (возможно, уже удалено).")

    def get(self, folder: str, uid: int, mark_seen: bool = True) -> Parsed:
        return parse_message(self.fetch_raw(folder, uid, mark_seen))

    def set_seen(self, folder: str, uid: int, seen: bool) -> None:
        self.select(folder, readonly=False)
        self._ok(self.imap.uid("STORE", str(uid), "+FLAGS" if seen else "-FLAGS", "(\\Seen)"), "STORE")

    def _expunge(self, uid: int) -> None:
        caps = [c.upper() for c in self.imap.capabilities]
        if "UIDPLUS" in caps:
            self.imap.uid("EXPUNGE", str(uid))
        else:
            self.imap.expunge()

    def move(self, folder: str, uid: int, dest: str) -> None:
        if folder == dest:
            return
        self.ensure(dest)
        self.select(folder, readonly=False)
        self._ok(self.imap.uid("COPY", str(uid), q(dest)), "COPY")
        self._ok(self.imap.uid("STORE", str(uid), "+FLAGS", "(\\Deleted)"), "STORE")
        self._expunge(uid)

    def delete(self, folder: str, uid: int) -> str:
        """В корзину; из самой корзины — насовсем. Возвращает 'trash' или 'purged'."""
        trash = self.folders()["trash"].name
        if folder == trash:
            self.select(folder, readonly=False)
            self._ok(self.imap.uid("STORE", str(uid), "+FLAGS", "(\\Deleted)"), "STORE")
            self._expunge(uid)
            return "purged"
        self.move(folder, uid, trash)
        return "trash"

    def append(self, folder: str, raw: bytes, seen: bool = True) -> None:
        self.ensure(folder)
        flags = "(\\Seen)" if seen else None
        self._ok(self.imap.append(q(folder), flags, imaplib.Time2Internaldate(time.time()), raw), "APPEND")


# ───────────────────────── отправка ─────────────────────────

MAX_RECIPIENTS = 100
_BAD_ADDR = re.compile(r"[\x00-\x20\x7f<>\"\\(),:;\[\]]")


def parse_recipients(value: str) -> List[str]:
    """Строка «a@b, Имя <c@d>» → список чистых ASCII-адресов (smtputf8 на сервере выключен)."""
    out: List[str] = []
    value = re.sub(r"\s*[;,]\s*(?:[;,]\s*)*", ", ", value).strip(", \t")
    for _name, addr in email.utils.getaddresses([value]):
        addr = addr.strip()
        if not addr:
            raise MailError("Некорректный адрес в списке получателей.")   # getaddresses молча превращает мусор в пустышку
        if _BAD_ADDR.search(addr):
            raise MailError(f"Некорректный адрес: «{addr.strip()[:80]!s}».")
        if "@" not in addr or addr.count("@") != 1:
            raise MailError(f"Некорректный адрес: «{addr}».")
        local, domain = addr.split("@")
        if not local or not domain:
            raise MailError(f"Некорректный адрес: «{addr}».")
        if not local.isascii():
            raise MailError(f"Адрес «{addr}»: имя до @ должно быть латиницей (сервер не принимает UTF-8 в адресах).")
        try:
            domain = domain.encode("idna").decode("ascii")
        except UnicodeError:
            raise MailError(f"Некорректный домен в адресе «{addr}».") from None
        out.append(f"{local}@{domain}")
        if len(out) > MAX_RECIPIENTS:
            raise MailError(f"Слишком много получателей (не более {MAX_RECIPIENTS}).")
    return out


def from_address(cfg: Dict[str, Any], user: str) -> str:
    return f"{user}@{cfg['domain']}"


def build_message(cfg: Dict[str, Any], user: str, to: str, subject: str, body: str,
                  cc: str = "", attachments: Sequence[Attachment] = (), in_reply_to: str = "",
                  references: str = "") -> Tuple[EmailMessage, List[str]]:
    rcpt = parse_recipients(to)
    ccl = parse_recipients(cc) if cc else []
    if not rcpt and not ccl:
        raise MailError("Укажите, кому отправить письмо.")
    try:
        return _build(cfg, user, rcpt, ccl, subject, body, attachments, in_reply_to, references)
    except ValueError as exc:                      # недопустимые символы в заголовках/именах файлов
        raise MailError(f"Письмо не может быть собрано: {exc}") from exc


def _safe_name(name: str) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", "_", name or "").strip() or "файл"


def _build(cfg: Dict[str, Any], user: str, rcpt: List[str], ccl: List[str], subject: str, body: str,
           attachments: Sequence[Attachment], in_reply_to: str, references: str) -> Tuple[EmailMessage, List[str]]:
    # cte_type='7bit': на проводе только ASCII (совместимость с Postfix при smtputf8_enable = no)
    msg = EmailMessage(policy=email.policy.SMTP.clone(cte_type="7bit"))
    frm = from_address(cfg, user)
    msg["From"] = email.utils.formataddr((cfg.get("from_name", ""), frm)) if cfg.get("from_name") else frm
    if rcpt:
        msg["To"] = ", ".join(rcpt)
    if ccl:
        msg["Cc"] = ", ".join(ccl)
    msg["Subject"] = subject.replace("\r", " ").replace("\n", " ")
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg["Message-ID"] = email.utils.make_msgid(domain=cfg["domain"])
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to.replace("\r", "").replace("\n", " ")
        if references:
            msg["References"] = " ".join(references.replace("\r", "").replace("\n", " ").split())
    msg["X-Mailer"] = "n. mail"
    msg.set_content(body.replace("\r\n", "\n"))
    limit = int(cfg.get("max_attachment_mb", 20)) * 1024 * 1024
    total = 0
    for a in attachments:
        total += len(a.data)
        if total > limit:
            raise MailError(f"Вложения больше {cfg.get('max_attachment_mb', 20)} МБ.")
        mt, _, st = (a.ctype or "application/octet-stream").partition("/")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]*", mt) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]*", st):
            mt, st = "application", "octet-stream"
        msg.add_attachment(a.data, maintype=mt, subtype=st, filename=_safe_name(a.name))
    return msg, rcpt + ccl


def send(cfg: Dict[str, Any], user: str, password: str, msg: EmailMessage, rcpts: Sequence[str],
         save_copy: bool = True) -> List[str]:
    """Отправка через submission 127.0.0.1:587. Возвращает список предупреждений (например, не сохранилась копия)."""
    warnings: List[str] = []
    try:
        s = smtplib.SMTP(cfg["smtp_host"], cfg["smtp_port"], timeout=40)
    except (OSError, smtplib.SMTPException) as exc:
        hint = " Проверьте, что Postfix установлен и запущен: systemctl status postfix." if isinstance(exc, ConnectionRefusedError) else ""
        raise MailError(f"Не удалось подключиться к SMTP ({cfg['smtp_host']}:{cfg['smtp_port']}): {net_reason(exc)}.{hint}") from exc
    try:
        s.ehlo()
        if cfg["smtp_starttls"]:
            try:
                s.starttls(context=_ctx(cfg["smtp_verify"]))
            except smtplib.SMTPNotSupportedError:
                raise MailError("SMTP-сервер не поддерживает STARTTLS. Проверьте порт (587) и параметр smtp_starttls.") from None
            s.ehlo()
        try:
            s.login(user, password)
        except smtplib.SMTPAuthenticationError as exc:
            raise AuthError("SMTP отклонил логин или пароль.") from exc
        except smtplib.SMTPNotSupportedError:
            raise MailError("SMTP-сервер не предлагает авторизацию. Проверьте, что включён submission (порт 587, SASL) в Postfix.") from None
        except UnicodeEncodeError:
            raise MailError("SMTP-вход не поддерживает пароли с не-латинскими символами.") from None
        try:
            s.send_message(msg, from_addr=from_address(cfg, user), to_addrs=list(rcpts))
        except smtplib.SMTPRecipientsRefused as exc:
            bad = ", ".join(exc.recipients)
            raise MailError(f"Сервер отклонил получателей: {bad}") from exc
        except smtplib.SMTPSenderRefused as exc:
            raise MailError(f"Сервер отклонил адрес отправителя ({exc.sender}). Проверьте параметр domain в конфигурации.") from exc
        except smtplib.SMTPResponseException as exc:
            err = exc.smtp_error.decode("utf-8", "replace") if isinstance(exc.smtp_error, bytes) else str(exc.smtp_error)
            raise MailError(f"Сервер ответил {exc.smtp_code}: {err}") from exc
    except MailError:
        raise
    except smtplib.SMTPServerDisconnected as exc:
        raise MailError("SMTP-сервер закрыл соединение.") from exc
    except smtplib.SMTPException as exc:
        raise MailError(f"SMTP: {exc}") from exc
    except (OSError, EOFError) as exc:
        raise MailError(f"SMTP: {net_reason(exc)}") from exc
    finally:
        try:
            s.quit()
        except Exception:  # noqa: BLE001
            pass
    if save_copy:
        try:
            with Mail(cfg, user, password) as m:
                # Bcc в копию не попадает (его и в заголовках нет) — это ровно то, что ушло по сети
                m.append(m.folders()["sent"].name, msg.as_bytes(), seen=True)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"Письмо отправлено, но копия в «Отправленные» не сохранилась: {exc}")
    return warnings


# ───────────────────────── ответ ─────────────────────────

def reply_draft(p: Parsed, my_addr: str, all_: bool = False) -> Dict[str, str]:
    """Заготовка ответа: кому, тема, цитата, In-Reply-To/References."""
    target = p.reply_to or p.from_
    to = target
    cc = ""
    if all_:
        mine = my_addr.lower()
        others = [a for _n, a in email.utils.getaddresses([p.to, p.cc]) if a and a.lower() != mine and a.lower() != split_addr(target)[1].lower()]
        cc = ", ".join(others)
    subj = p.subject or ""
    if not re.match(r"^\s*(re|ответ|fw|fwd)\s*:", subj, re.I):
        subj = "Re: " + subj
    who = addr_label(p.from_) or p.from_
    when = time.strftime("%d.%m.%Y %H:%M", time.localtime(p.ts)) if p.ts else ""
    head = f"{when}, {who} писал(а):" if when else f"{who} писал(а):"
    quoted = "\n".join(("> " + ln) if ln else ">" for ln in (p.text or "").strip().splitlines())
    refs = " ".join(x for x in (p.references, p.message_id) if x).strip()
    return {"to": to, "cc": cc, "subject": subj, "body": f"\n\n{head}\n{quoted}\n",
            "in_reply_to": p.message_id, "references": refs}
