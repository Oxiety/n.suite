"""HTTP-сервер панели (только стандартная библиотека): вход, сессии, защита, маршрутизация API и статика."""
from __future__ import annotations

import json
import mimetypes
import os
import re
import ssl
import sys
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional

from . import __version__, accounts, auth, care, config, cron, files, logs, net, panelapi, shell, services, software, sysinfo
from .util import ApiError

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
MODULES = {"sys": sysinfo, "files": files, "shell": shell, "services": services, "logs": logs, "users": accounts, "net": net,
           "cron": cron, "soft": software, "panel": panelapi, "care": care}
CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; worker-src blob:; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'")
MAX_JSON = 8 * 1024 * 1024
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1"}


class Ctx:
    def __init__(self, user: str, ip: str):
        self.user, self.ip = user, ip

    def audit(self, action: str, detail: str = "") -> None:
        auth.audit(self.user, self.ip, action, detail)


class Handler(BaseHTTPRequestHandler):
    server_version = "n.panel"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 120

    def setup(self) -> None:
        ctx = getattr(self.server, "tls_ctx", None)
        if ctx is not None:                      # рукопожатие TLS в потоке соединения, а не в главном цикле
            self.request.settimeout(20)
            self.request = ctx.wrap_socket(self.request, server_side=True)
        super().setup()

    # ── служебное ────────────────────────────────────────────────────────────
    def log_message(self, fmt: str, *args: Any) -> None:       # только ошибки и без параметров запроса
        pass

    def client_ip(self) -> str:
        peer = self.client_address[0]
        if peer in ("127.0.0.1", "::1"):
            xf = self.headers.get("X-Forwarded-For") or self.headers.get("X-Real-IP") or ""
            if xf:
                return xf.split(",")[0].strip()[:64]
        return peer

    def is_https(self) -> bool:
        return bool(getattr(self.server, "tls_ctx", None)) or self.headers.get("X-Forwarded-Proto", "").lower() == "https"

    def send_common(self) -> None:
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Cache-Control", "no-store")
        if self.is_https():
            self.send_header("Strict-Transport-Security", "max-age=31536000")

    def json(self, obj: Any, status: int = 200, cookies: Optional[list] = None) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        for c in cookies or []:
            self.send_header("Set-Cookie", c)
        self.send_common()
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def err(self, message: str, status: int = 400, pkg: str = "") -> None:
        self.json({"error": message, "pkg": pkg} if pkg else {"error": message}, status)

    def host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").lower()
        name = host.rsplit(":", 1)[0] if not host.startswith("[") else host.split("]")[0] + "]"
        allowed = set(LOCAL_HOSTS) | {h.lower() for h in config.load().get("allowed_hosts", [])}
        if name in allowed or host in allowed:
            return True
        # доступ по IP-адресу сервера через туннель или прокси: разрешаем, если это числовой адрес
        return bool(re.match(r"^\d{1,3}(\.\d{1,3}){3}$", name))

    def sid(self) -> str:
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "npanel_sid":
                return v
        return ""

    def cookie(self, value: str, max_age: int) -> str:
        c = f"npanel_sid={value}; Path=/; HttpOnly; SameSite=Strict; Max-Age={max_age}"
        return c + ("; Secure" if self.is_https() else "")

    def body_json(self) -> Dict[str, Any]:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_JSON:
            raise ApiError("Слишком большой запрос.", 413)
        raw = self.rfile.read(n) if n else b""
        self._unread = 0
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError:
            raise ApiError("Некорректный JSON.")
        if not isinstance(data, dict):
            raise ApiError("Ожидался объект JSON.")
        return data

    # ── маршрутизация ────────────────────────────────────────────────────────
    def do_HEAD(self) -> None:
        self.route("GET")

    def do_GET(self) -> None:
        self.route("GET")

    def do_POST(self) -> None:
        self.route("POST")

    def route(self, method: str) -> None:
        """Обёртка: тело запроса всегда дочитывается, иначе остаток («{}») попадёт в следующий запрос
        на том же соединении и сервер ответит 501 «Unsupported method '{}GET'»."""
        try:
            self._unread = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._unread = 0
            self.close_connection = True
        try:
            self._route(method)
        finally:
            n = getattr(self, "_unread", 0)
            if n > 0:
                if n > 1048576:
                    self.close_connection = True
                else:
                    try:
                        self.rfile.read(n)
                    except OSError:
                        self.close_connection = True

    def _route(self, method: str) -> None:
        try:
            if not self.host_ok():
                return self.err("Недопустимое имя сервера в запросе (Host). Добавьте его в «Настройки панели».", 421)
            url = urllib.parse.urlsplit(self.path)
            path = url.path
            if path.startswith("/api/"):
                return self.api(method, path[5:], urllib.parse.parse_qs(url.query, keep_blank_values=True))
            if method != "GET":
                return self.err("Метод не поддерживается.", 405)
            return self.static(path)
        except ApiError as exc:
            self.err(exc.message, exc.status, getattr(exc, "pkg", ""))
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:  # noqa: BLE001
            sys.stderr.write(f"n.panel: ошибка в {self.path.split('?')[0]}: {exc!r}\n")
            try:
                self.err("Внутренняя ошибка панели. Подробности в журнале службы n-panel.", 500)
            except OSError:
                pass

    def static(self, path: str) -> None:
        if path in ("", "/"):
            path = "/index.html"
        rel = os.path.normpath(path.lstrip("/"))
        full = os.path.join(WEB, rel)
        if rel.startswith("..") or not os.path.isfile(full):
            return self.err("Не найдено.", 404)
        with open(full, "rb") as f:
            data = f.read()
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml"):
            ctype += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_common()
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def origin_ok(self) -> bool:
        org = self.headers.get("Origin")
        if not org:
            return True
        host = self.headers.get("Host", "")
        return urllib.parse.urlsplit(org).netloc == host

    def api(self, method: str, name: str, q: Dict[str, list]) -> None:
        ip = self.client_ip()
        if name == "session":
            # open=1 — страница только что открыта человеком (это действие); без него — фоновый опрос
            s = auth.session(self.sid(), activity=(q.get("open") or [""])[0] == "1")
            cfg = config.load()
            info = {"auth": bool(s), "version": __version__, "theme": cfg.get("theme", "nui"), "setup": not auth.list_users(),
                    "methods": {"key": auth.has_keys(), "password": bool(cfg.get("allow_password", True))}}
            if s:
                import platform
                info.update({"user": s["user"], "csrf": s["csrf"], "hostname": platform.node(), "idle": auth.limits()[0]})
            return self.json(info)
        if name == "challenge":
            wait = auth.throttled(ip)
            if wait:
                return self.err(f"Слишком много неудачных попыток. Подождите {wait} с.", 429)
            try:
                return self.json({"nonce": auth.challenge(ip), "ttl": auth.NONCE_TTL})
            except ValueError:
                return self.err("Слишком много запросов. Повторите через минуту.", 429)
        if name == "keylogin" and method == "POST":
            if not self.origin_ok():
                return self.err("Запрос с чужого адреса отклонён.", 403)
            wait = auth.throttled(ip)
            if wait:
                return self.err(f"Слишком много неудачных попыток. Подождите {wait} с.", 429)
            d = self.body_json()
            user = str(d.get("user", ""))
            s = auth.key_login(user, str(d.get("nonce", "")), str(d.get("sig", "")), ip)
            if not s:
                auth.audit(user[:40], ip, "login-failed", "ключ")
                time.sleep(0.6)
                return self.err("Ключ не подошёл: неверное имя, чужой ключ или истекло время. Попробуйте ещё раз.", 401)
            auth.audit(s["user"], ip, "login", "ключ")
            return self.json({"ok": True, "user": s["user"], "csrf": s["csrf"]}, cookies=[self.cookie(s["id"], int(s["ttl"]))])
        if name == "login" and method == "POST":
            if not self.origin_ok():
                return self.err("Запрос с чужого адреса отклонён.", 403)
            if not config.load().get("allow_password", True):
                return self.err("Вход по паролю отключён. Используйте ключ SSH.", 403)
            wait = auth.throttled(ip)
            if wait:
                return self.err(f"Слишком много неудачных попыток. Подождите {wait} с.", 429)
            d = self.body_json()
            s = auth.login(str(d.get("user", "")), str(d.get("password", "")), ip)
            if not s:
                auth.audit(str(d.get("user", ""))[:40], ip, "login-failed")
                time.sleep(0.6)
                return self.err("Неверное имя или пароль.", 401)
            auth.audit(s["user"], ip, "login")
            return self.json({"ok": True, "user": s["user"], "csrf": s["csrf"]}, cookies=[self.cookie(s["id"], int(s["ttl"]))])
        # «пульс» страницы и сигнал о действиях пользователя; пульс при закрытии вкладки приходит через sendBeacon
        if name == "beat":
            s = auth.session(self.sid())
            return self.json({"ok": True}) if s else self.err("Требуется вход.", 401)
        if name == "touch" and method == "POST":
            s = auth.session(self.sid(), activity=True)
            return self.json({"ok": True}) if s else self.err("Требуется вход.", 401)
        s = auth.session(self.sid(), activity=(method == "POST"))
        if not s:
            return self.err("Требуется вход.", 401)
        ctx = Ctx(s["user"], ip)
        if name == "logout" and method == "POST":
            if self.headers.get("X-CSRF-Token") != s["csrf"]:
                return self.err("Недействительный токен.", 403)
            auth.drop_session(s["id"])
            auth.audit(s["user"], ip, "logout")
            return self.json({"ok": True}, cookies=[self.cookie("", 0)])
        mod, _, fn = name.partition("/")
        if mod not in MODULES:
            return self.err("Неизвестный раздел API.", 404)
        if method == "POST":
            if self.headers.get("X-CSRF-Token") != s["csrf"] or not self.origin_ok():
                return self.err("Недействительный токен запроса. Обновите страницу.", 403)
        # скачивание и загрузка файлов идут потоком
        if mod == "files" and fn == "download" and method == "GET":
            return self.download(q)
        if mod == "files" and fn == "upload" and method == "POST":
            return self.upload(q, ctx)
        table = MODULES[mod].GET if method == "GET" else MODULES[mod].POST
        handler = table.get(fn)
        if not handler:
            return self.err("Неизвестная операция.", 404)
        flat = {k: v[0] if len(v) == 1 else v for k, v in q.items()}
        if method == "GET":
            return self.json(handler(flat))
        return self.json(handler(self.body_json(), ctx))

    def download(self, q: dict) -> None:
        path = files.norm((q.get("path") or [""])[0])
        if not os.path.isfile(path):
            raise ApiError("Файл не найден.", 404)
        try:
            f = open(path, "rb")
        except PermissionError:
            raise ApiError("Нет доступа.", 403)
        with f:
            size = os.fstat(f.fileno()).st_size
            name = os.path.basename(path)
            inline = (q.get("inline") or [""])[0] == "1"
            ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
            if inline and not ctype.startswith(("image/", "text/plain", "application/pdf")) or ctype == "image/svg+xml":
                inline = False
                ctype = "application/octet-stream" if ctype == "image/svg+xml" else ctype
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition", ("inline" if inline else "attachment") + "; filename*=UTF-8''" + urllib.parse.quote(name))
            self.send_common()
            self.end_headers()
            if self.command != "HEAD":
                while True:
                    chunk = f.read(262144)
                    if not chunk:
                        break
                    self.wfile.write(chunk)

    def upload(self, q: dict, ctx: Ctx) -> None:
        folder = files.norm((q.get("path") or ["/"])[0])
        name = files._check_name((q.get("name") or [""])[0])
        if not os.path.isdir(folder):
            raise ApiError("Папка назначения не найдена.", 404)
        n = int(self.headers.get("Content-Length") or 0)
        limit = int(config.load().get("max_upload_mb", 512)) * 1048576
        if n > limit:
            raise ApiError(f"Файл больше лимита {limit // 1048576} МБ (меняется в настройках панели).", 413)
        dst = os.path.join(folder, name)
        if os.path.exists(dst) and (q.get("overwrite") or [""])[0] != "1":
            raise ApiError("Файл с таким именем уже есть.", 409)
        tmp = os.path.join(folder, f".{name}.npanel-upload")
        got = 0
        self.close_connection = True      # после загрузки файла соединение не переиспользуем
        try:
            with open(tmp, "wb") as f:
                while got < n:
                    chunk = self.rfile.read(min(262144, n - got))
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
            if got != n:
                raise ApiError("Загрузка прервана.")
            os.replace(tmp, dst)
        except PermissionError:
            raise ApiError("Нет прав на запись в эту папку.", 403)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        ctx.audit("upload", f"{dst} ({got} Б)")
        self.json({"ok": True, "path": dst, "size": got})


class PanelServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64
    tls_ctx = None

    def handle_error(self, request, client_address) -> None:   # обрывы и неудачные рукопожатия — не повод шуметь в журнале
        exc = sys.exc_info()[1]
        if isinstance(exc, (ssl.SSLError, ConnectionError, TimeoutError, OSError)):
            return
        super().handle_error(request, client_address)


def tls_paths() -> tuple:
    d = os.path.join(config.etc_dir(), "tls")
    return os.path.join(d, "cert.pem"), os.path.join(d, "key.pem")


def make_server(host: str, port: int, tls: bool = False) -> PanelServer:
    srv = PanelServer((host, port), Handler)
    if tls:
        cert, key = tls_paths()
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(cert, key)
        srv.tls_ctx = ctx
    return srv


def serve(host: Optional[str] = None, port: Optional[int] = None) -> int:
    cfg = config.load()
    host, port = host or cfg["host"], port or int(cfg["port"])
    if not auth.list_users():
        sys.stderr.write("Нет учётных записей панели. Создайте: sudo npanel passwd ИМЯ\n")
        return 2
    tls = bool(cfg.get("tls"))
    if tls and not all(os.path.isfile(p) for p in tls_paths()):
        sys.stderr.write("Включён HTTPS, но нет сертификата. Создайте его: sudo npanel cert АДРЕС_СЕРВЕРА\n")
        return 2
    sysinfo.start_sampler()
    srv = make_server(host, port, tls)
    sys.stderr.write(f"n.panel {__version__}: слушаю {'https' if tls else 'http'}://{host}:{port}\n")
    sys.stderr.flush()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0
