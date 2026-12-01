"""Веб-часть n. mail: небольшой HTTP-сервер на стандартной библиотеке (за nginx на 127.0.0.1:8090).

Безопасность:
  • логин проверяется реальной попыткой входа в Dovecot; входить могут только allowed_users;
  • сессия — случайный токен в HttpOnly/SameSite=Strict cookie с подписью; пароль живёт только в памяти процесса;
  • защита от подбора: лимит неудачных входов по IP и по логину;
  • CSRF: все POST требуют заголовок X-NMail и совпадающий Origin;
  • HTML-письма: белый список тегов + iframe sandbox + CSP, внешние картинки по умолчанию заблокированы.
"""
from __future__ import annotations

import hashlib
import hmac
import imaplib
import json
import mimetypes
import os
import re
import secrets
import sys
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, urlparse

from . import PRODUCT, __version__, config, mailcore, sanitize
from .mailcore import Attachment, AuthError, Mail, MailError

WEBUI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "webui")
COOKIE = "nmail_sid"
MAX_SESSIONS = 500
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
}
APP_CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-src 'self'; "
           "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'")


# ───────────────────────── сессии и защита от подбора ─────────────────────────

class Session:
    __slots__ = ("user", "password", "expires", "csrf")

    def __init__(self, user: str, password: str, ttl: float) -> None:
        self.user, self.password = user, password
        self.expires = time.time() + ttl
        self.csrf = secrets.token_hex(8)


class Throttle:
    def __init__(self, max_fail: int = 5, window: float = 600, block: float = 900) -> None:
        self.max_fail, self.window, self.block = max_fail, window, block
        self.fails: Dict[str, List[float]] = {}
        self.blocked: Dict[str, float] = {}
        self.lock = threading.Lock()

    def left(self, key: str) -> int:
        with self.lock:
            t = self.blocked.get(key, 0)
            return int(t - time.time()) + 1 if t > time.time() else 0

    def fail(self, key: str) -> None:
        now = time.time()
        with self.lock:
            if len(self.fails) > 5000:          # не даём словарю расти бесконечно при переборе адресов
                self.fails = {k: v for k, v in self.fails.items() if v and now - v[-1] < self.window}
                self.blocked = {k: t for k, t in self.blocked.items() if t > now}
            lst = [t for t in self.fails.get(key, []) if now - t < self.window] + [now]
            self.fails[key] = lst
            if len(lst) >= self.max_fail:
                self.blocked[key] = now + self.block
                self.fails[key] = []

    def ok(self, key: str) -> None:
        with self.lock:
            self.fails.pop(key, None)


class App:
    def __init__(self, cfg: Dict[str, Any]) -> None:
        self.cfg = cfg
        self.secret = secrets.token_bytes(32)
        self.sessions: Dict[str, Session] = {}
        self.lock = threading.Lock()
        self.throttle = Throttle()
        self.ttl = max(int(cfg.get("session_hours", 12)), 1) * 3600

    def sign(self, token: str) -> str:
        return token + "." + hmac.new(self.secret, token.encode(), hashlib.sha256).hexdigest()[:32]

    def unsign(self, value: str) -> Optional[str]:
        token, _, sig = (value or "").partition(".")
        good = hmac.new(self.secret, token.encode(), hashlib.sha256).hexdigest()[:32]
        return token if token and hmac.compare_digest(sig, good) else None

    def create(self, user: str, password: str) -> str:
        token = secrets.token_urlsafe(32)
        with self.lock:
            now = time.time()
            for k in [k for k, s in self.sessions.items() if s.expires < now]:
                del self.sessions[k]
            while len(self.sessions) >= MAX_SESSIONS:       # самая старая по сроку — вон
                del self.sessions[min(self.sessions, key=lambda k: self.sessions[k].expires)]
            self.sessions[token] = Session(user, password, self.ttl)
        return self.sign(token)

    def get(self, cookie_value: str) -> Optional[Session]:
        token = self.unsign(cookie_value)
        if not token:
            return None
        with self.lock:
            s = self.sessions.get(token)
            if s is None:
                return None
            if s.expires < time.time():
                del self.sessions[token]
                return None
            s.expires = time.time() + self.ttl      # скользящее продление
            return s

    def drop(self, cookie_value: str) -> None:
        token = self.unsign(cookie_value)
        if token:
            with self.lock:
                self.sessions.pop(token, None)


# ───────────────────────── разбор multipart (формы отправки) ─────────────────────────

def parse_form(ctype: str, body: bytes) -> Tuple[Dict[str, str], List[Attachment]]:
    m = re.search(r'boundary=(?:"([^"]+)"|([^;\s]+))', ctype)
    if not m:
        raise MailError("Некорректная форма (нет boundary).")
    delim = ("--" + (m.group(1) or m.group(2))).encode()
    fields: Dict[str, str] = {}
    files: List[Attachment] = []
    for chunk in body.split(delim):
        if not chunk.startswith(b"\r\n"):
            continue
        chunk = chunk[2:]
        if chunk.endswith(b"\r\n"):
            chunk = chunk[:-2]
        head, sep, data = chunk.partition(b"\r\n\r\n")
        if not sep:
            continue
        h = head.decode("utf-8", "replace")
        nm = re.search(r'name="((?:[^"\\]|\\.)*)"', h)
        fn = re.search(r'filename="((?:[^"\\]|\\.)*)"', h)
        if not nm:
            continue
        if fn is not None:
            name = fn.group(1).replace("%22", '"').replace("\\\"", '"')
            name = os.path.basename(name.replace("\\", "/")).strip()
            if not name and not data:
                continue                                   # пустое поле выбора файла
            ct = re.search(r"content-type:\s*([^\r\n;]+)", h, re.I)
            files.append(Attachment(name or "файл", (ct.group(1).strip() if ct else "application/octet-stream"), data))
        else:
            fields[nm.group(1)] = data.decode("utf-8", "replace")
    return fields, files


def safe_filename_header(name: str) -> str:
    ascii_name = re.sub(r'[^A-Za-z0-9._ -]', "_", name) or "file"
    return f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(name, safe="")}'


# ───────────────────────── обработчик ─────────────────────────

class Handler(BaseHTTPRequestHandler):
    server_version = "n-mail"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 60            # медленные/зависшие клиенты не должны занимать поток бесконечно
    app: App  # задаётся в serve()

    # — служебное —
    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write(f"{self.client_ip()} {fmt % args}\n")

    def client_ip(self) -> str:
        peer = self.client_address[0]
        if peer in ("127.0.0.1", "::1"):
            return (self.headers.get("X-Real-IP") or peer).strip()[:64]
        return peer

    def _send(self, code: int, body: bytes, ctype: str, headers: Optional[Dict[str, str]] = None,
              csp: str = APP_CSP) -> None:
        self.drain()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        if csp:
            self.send_header("Content-Security-Policy", csp)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def drain(self) -> None:
        """Непрочитанное тело POST надо выбросить, иначе при keep-alive оно станет «началом следующего запроса»."""
        if self.command != "POST" or getattr(self, "_body_read", False):
            return
        self._body_read = True
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            n = -1
        if 0 < n <= (1 << 20):
            self.rfile.read(n)
        elif n != 0:
            self.close_connection = True

    def json(self, obj: Any, code: int = 200, headers: Optional[Dict[str, str]] = None) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", headers)

    def err(self, code: int, text: str, headers: Optional[Dict[str, str]] = None) -> None:
        self.json({"error": text}, code, headers)

    def cookie_header(self, value: str, max_age: int) -> Dict[str, str]:
        parts = [f"{COOKIE}={value}", "Path=/", "HttpOnly", "SameSite=Strict", f"Max-Age={max_age}"]
        if self.app.cfg.get("secure_cookie", True):
            parts.append("Secure")
        return {"Set-Cookie": "; ".join(parts)}

    def session(self) -> Optional[Session]:
        raw = self.headers.get("Cookie", "")
        try:
            c = SimpleCookie(raw)
        except Exception:  # noqa: BLE001
            return None
        m = c.get(COOKIE)
        return self.app.get(m.value) if m else None

    def csrf_ok(self) -> bool:
        if self.headers.get("X-NMail") != "1":
            return False
        origin = self.headers.get("Origin")
        if origin:
            host = self.headers.get("Host", "")
            if urlparse(origin).netloc != host:
                return False
        return True

    def read_body(self, limit: int) -> Optional[bytes]:
        self._body_read = True
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return None
        if n < 0 or n > limit:
            self._body_read = False        # не читали — _send() сам решит: вычитать или закрыть соединение
            return None
        return self.rfile.read(n) if n else b""

    # — маршрутизация —
    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_GET(self) -> None:  # noqa: N802
        self._body_read = False
        u = urlparse(self.path)
        if u.path in STATIC:
            return self.static(u.path)
        if u.path == "/healthz":
            return self._send(200, b"ok", "text/plain")
        if not u.path.startswith("/api/"):
            return self.err(404, "Не найдено.")
        sess = self.session()
        if u.path == "/api/me":
            if not sess:
                return self.err(401, "Нужно войти.")
            return self.json({"user": sess.user, "address": mailcore.from_address(self.app.cfg, sess.user),
                              "version": __version__, "page_size": int(self.app.cfg["page_size"]),
                              "max_mb": int(self.app.cfg["max_attachment_mb"])})
        if not sess:
            return self.err(401, "Нужно войти.")
        qs = {k: v[0] for k, v in parse_qs(u.query).items()}
        self.guard(lambda: self.api_get(u.path, qs, sess))

    def do_POST(self) -> None:  # noqa: N802
        self._body_read = False
        u = urlparse(self.path)
        if not u.path.startswith("/api/"):
            return self.err(404, "Не найдено.")
        if not self.csrf_ok():
            return self.err(403, "Запрос отклонён (CSRF).")
        if u.path == "/api/login":
            return self.login()
        if u.path == "/api/logout":
            try:
                m = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)
            except Exception:  # noqa: BLE001 — повреждённый заголовок Cookie
                m = None
            if m:
                self.app.drop(m.value)
            return self.json({"ok": True}, headers=self.cookie_header("", 0))
        sess = self.session()
        if not sess:
            return self.err(401, "Нужно войти.")
        self.guard(lambda: self.api_post(u.path, sess))

    def guard(self, fn) -> None:
        try:
            fn()
        except AuthError as exc:
            self.err(401, str(exc))
        except MailError as exc:
            self.err(400, str(exc))
        except (OSError, EOFError, imaplib.IMAP4.error) as exc:
            sys.stderr.write(f"mail backend error: {exc!r}\n")
            self.err(502, "Почтовый сервер недоступен. Повторите попытку позже.")
        except Exception as exc:  # noqa: BLE001
            sys.stderr.write(f"internal error: {exc!r}\n")
            self.err(500, "Внутренняя ошибка.")

    def static(self, path: str) -> None:
        name, ctype = STATIC[path]
        try:
            with open(os.path.join(WEBUI, name), "rb") as fh:
                body = fh.read()
        except OSError:
            return self.err(404, "Нет файла интерфейса.")
        self._send(200, body, ctype)

    # — вход —
    def login(self) -> None:
        raw = self.read_body(8192)
        try:
            d = json.loads(raw or b"{}")
            user, password = str(d.get("user", "")).strip(), str(d.get("password", ""))
        except (ValueError, AttributeError):
            return self.err(400, "Некорректный запрос.")
        cfg = self.app.cfg
        domain = "@" + cfg["domain"]
        if user.lower().endswith(domain.lower()):
            user = user[: -len(domain)]
        ip = self.client_ip()
        keys = (f"ip:{ip}", f"user:{user.lower()}")
        for k in keys:
            wait = self.app.throttle.left(k)
            if wait:
                return self.err(429, f"Слишком много попыток входа. Повторите через {wait // 60 + 1} мин.", {"Retry-After": str(wait)})
        if not user or not password or len(user) > 64 or len(password) > 512:
            return self.err(400, "Введите логин и пароль.")
        if not cfg["allowed_users"]:
            return self.err(503, "Вход не настроен: администратору нужно выполнить «sudo nmail setup» и перезапустить службу.")
        allowed = user in cfg["allowed_users"]
        try:
            if not allowed:
                raise AuthError("Неверный логин или пароль.")
            with Mail(cfg, user, password):
                pass
        except AuthError:
            for k in keys:
                self.app.throttle.fail(k)
            sys.stderr.write(f"login FAILED user={user!r} ip={ip}\n")
            return self.err(401, "Неверный логин или пароль.")
        except (MailError, OSError) as exc:
            sys.stderr.write(f"login backend error: {exc!r}\n")
            return self.err(502, "Почтовый сервер (IMAP) недоступен.")
        for k in keys:
            self.app.throttle.ok(k)
        sys.stderr.write(f"login ok user={user!r} ip={ip}\n")
        cookie = self.app.create(user, password)
        self.json({"ok": True, "user": user}, headers=self.cookie_header(cookie, self.app.ttl))

    # — API: чтение —
    def folder_name(self, m: Mail, role: str) -> str:
        f = m.folders().get(role)
        if f is None:
            raise MailError("Неизвестная папка.")
        return f.name

    @staticmethod
    def uid_of(qs: Dict[str, Any]) -> int:
        try:
            u = int(qs.get("uid", ""))
        except (TypeError, ValueError):
            raise MailError("Некорректный номер письма.") from None
        if u <= 0:
            raise MailError("Некорректный номер письма.")
        return u

    def api_get(self, path: str, qs: Dict[str, str], sess: Session) -> None:
        cfg = self.app.cfg
        with Mail(cfg, sess.user, sess.password) as m:
            if path == "/api/folders":
                return self.json({"folders": [{"role": f.role, "title": f.title, "unseen": f.unseen, "total": f.total}
                                              for f in m.folder_list()]})
            role = qs.get("folder", "inbox")
            name = self.folder_name(m, role)
            if path == "/api/messages":
                try:
                    offset = max(int(qs.get("offset", "0")), 0)
                except ValueError:
                    offset = 0
                limit = int(cfg["page_size"])
                if not m.folders()[role].exists:
                    return self.json({"messages": [], "total": 0, "offset": offset})
                msgs, total = m.list_messages(name, offset, limit)
                return self.json({"messages": msgs, "total": total, "offset": offset})
            uid = self.uid_of(qs)
            if path == "/api/message":
                p = m.get(name, uid, mark_seen=True)
                me = mailcore.from_address(cfg, sess.user)
                return self.json({
                    "folder": role, "uid": uid, "subject": p.subject, "from": p.from_, "from_name": mailcore.addr_label(p.from_),
                    "to": p.to, "cc": p.cc, "date": p.date, "ts": p.ts, "message_id": p.message_id,
                    "text": p.text, "has_html": bool(p.html),
                    "attachments": [{"i": i, "name": a.name, "type": a.ctype, "size": len(a.data)} for i, a in enumerate(p.atts)],
                    "reply": mailcore.reply_draft(p, me), "reply_all": mailcore.reply_draft(p, me, all_=True),
                })
            if path == "/api/html":
                p = m.get(name, uid, mark_seen=False)
                if not p.html:
                    raise MailError("В письме нет HTML-версии.")
                doc = sanitize.render(p.html, p.cids)
                img = "img-src data: https: http:" if qs.get("img") == "1" else "img-src data:"
                csp = f"default-src 'none'; {img}; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; " \
                      "frame-ancestors 'self'; sandbox allow-popups allow-popups-to-escape-sandbox"
                return self._send(200, doc.encode("utf-8"), "text/html; charset=utf-8", csp=csp)
            if path == "/api/att":
                p = m.get(name, uid, mark_seen=False)
                try:
                    idx = int(qs.get("i", "-1"))
                    if idx < 0:
                        raise IndexError
                    a = p.atts[idx]
                except (ValueError, IndexError):
                    raise MailError("Вложение не найдено.") from None
                ctype = "application/octet-stream"   # всегда скачивание, никогда не «открыть в браузере»
                return self._send(200, a.data, ctype, {"Content-Disposition": safe_filename_header(a.name)}, csp="sandbox")
        self.err(404, "Не найдено.")

    # — API: действия —
    def api_post(self, path: str, sess: Session) -> None:
        cfg = self.app.cfg
        if path == "/api/send":
            limit = (int(cfg["max_attachment_mb"]) * 4 // 3 + 2) * 1024 * 1024
            ctype = self.headers.get("Content-Type", "")
            body = self.read_body(limit)
            if body is None:
                return self.err(413, f"Слишком большое письмо (лимит вложений {cfg['max_attachment_mb']} МБ).")
            if not ctype.lower().startswith("multipart/form-data"):
                return self.err(400, "Некорректная форма.")
            fields, files = parse_form(ctype, body)
            msg, rcpts = mailcore.build_message(
                cfg, sess.user, fields.get("to", ""), fields.get("subject", ""), fields.get("body", ""),
                cc=fields.get("cc", ""), attachments=files, in_reply_to=fields.get("in_reply_to", ""),
                references=fields.get("references", ""))
            warnings = mailcore.send(cfg, sess.user, sess.password, msg, rcpts)
            sys.stderr.write(f"sent user={sess.user!r} rcpts={len(rcpts)} att={len(files)}\n")
            return self.json({"ok": True, "warnings": warnings})
        raw = self.read_body(65536)
        try:
            d = json.loads(raw or b"{}")
            if not isinstance(d, dict):
                raise ValueError
        except ValueError:
            return self.err(400, "Некорректный запрос.")
        with Mail(cfg, sess.user, sess.password) as m:
            name = self.folder_name(m, str(d.get("folder", "inbox")))
            uid = self.uid_of(d)
            if path == "/api/delete":
                return self.json({"ok": True, "result": m.delete(name, uid)})
            if path == "/api/flag":
                m.set_seen(name, uid, bool(d.get("seen")))
                return self.json({"ok": True})
            if path == "/api/move":
                m.move(name, uid, self.folder_name(m, str(d.get("to", ""))))
                return self.json({"ok": True})
        self.err(404, "Не найдено.")


# ───────────────────────── запуск ─────────────────────────

class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 32


def make_server(cfg: Dict[str, Any], host: Optional[str] = None, port: Optional[int] = None) -> Server:
    app = App(cfg)
    handler = type("BoundHandler", (Handler,), {"app": app})
    return Server((host or cfg["listen_host"], cfg["listen_port"] if port is None else port), handler)


def serve(cfg: Dict[str, Any]) -> int:
    for e in cfg.get("_errors", []):
        sys.stderr.write(f"config: {e}\n")
    if not cfg.get("allowed_users") or not config.is_configured(cfg):
        sys.stderr.write("config: почта не настроена (домен example.com или пустой список allowed_users). "
                         "Выполните «sudo nmail setup» и перезапустите службу.\n")
    srv = make_server(cfg)
    h, p = srv.server_address[:2]
    sys.stderr.write(f"{PRODUCT} {__version__}: веб на http://{h}:{p} (IMAP {cfg['imap_host']}:{cfg['imap_port']}, "
                     f"SMTP {cfg['smtp_host']}:{cfg['smtp_port']})\n")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0
