"""dummy-nginx: движок. Модель сайта, генерация конфигов, порты, безопасное применение.

Принципы:
  * сайты, созданные мастером, помечены заголовком и полностью пересоздаются из настроек;
  * чужие (ручные) конфиги не трогаются, пока пользователь сам не попросит;
  * любое изменение: бэкап → запись → `nginx -t` → reload; при ошибке — автоматический откат.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import ssl
import tempfile
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .. import core
from ..core import P, atomic_write, audit, file_lock, read_text, run

HEADER_MARK = "# dummy-nginx:managed"
META_PREFIX = "# dummy-nginx:meta "
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
DOMAIN_RE = re.compile(r"^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
SAFE_PATH_RE = re.compile(r"^/[A-Za-z0-9._@%+=:,/-]*$")
FORBIDDEN_ROOTS = {"/", "/etc", "/bin", "/sbin", "/usr", "/lib", "/lib64", "/boot", "/dev", "/proc", "/sys", "/run",
                   "/var", "/root", "/home", "/opt", "/srv", "/tmp"}

TYPE_STATIC, TYPE_PROXY, TYPE_REDIRECT = "static", "proxy", "redirect"
TYPE_TITLES = {TYPE_STATIC: "Статический сайт", TYPE_PROXY: "Приложение (прокси)", TYPE_REDIRECT: "Редирект"}


# ───────────────────────── конфигурация путей ─────────────────────────

def cfg() -> Dict[str, Any]:
    return core.load_config()["nginx"]


def d_avail() -> str:
    return P(cfg()["sites_available"])


def d_enabled() -> str:
    return P(cfg()["sites_enabled"])


def d_logs() -> str:
    return P(cfg()["log_dir"])


def d_backups() -> str:
    return os.path.join(core.STATE_DIR, "nginx-backups")


def web_root() -> str:
    return core.load_config().get("web_root", "/var/www")


def acme_root() -> str:
    return cfg()["acme_webroot"]


def nginx_bin() -> Optional[str]:
    return shutil.which("nginx")


# ───────────────────────── валидаторы ─────────────────────────

def validate_name(name: str, existing: Optional[List[str]] = None) -> Optional[str]:
    if not NAME_RE.match(name):
        return "Только латиница в нижнем регистре, цифры, «-» и «_»; до 40 символов; начинается с буквы или цифры."
    if existing and name in existing:
        return "Сайт с таким именем уже есть."
    return None


def parse_domains(text: str) -> List[str]:
    return [d for d in re.split(r"[\s,;]+", text.strip().lower()) if d]


def validate_domains(text: str) -> Optional[str]:
    for d in parse_domains(text):
        if len(d) > 253 or not DOMAIN_RE.match(d):
            return f"Некорректное доменное имя: {d}"
    return None


def validate_port(text: str) -> Optional[str]:
    if not text.isdigit() or not (1 <= int(text) <= 65535):
        return "Порт — число от 1 до 65535."
    return None


def validate_path(text: str) -> Optional[str]:
    if not SAFE_PATH_RE.match(text) or ".." in text.split("/"):
        return "Нужен абсолютный путь без пробелов и спецсимволов (разрешены буквы, цифры, . _ - / + = : , @ %)."
    if text.rstrip("/") in FORBIDDEN_ROOTS or text == "/":
        return "Этот каталог системный — выберите отдельную папку, например /var/www/мой-сайт."
    return None


def validate_url(text: str) -> Optional[str]:
    if not re.match(r"^https?://[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]+$", text) or any(c in text for c in " \"'{};\\"):
        return "Нужен адрес вида https://example.com/ без пробелов и кавычек."
    return None


# ───────────────────────── порты ─────────────────────────

@dataclass
class Listener:
    proto: str
    addr: str
    port: int
    process: str
    pid: int = 0

    @property
    def public(self) -> bool:
        return self.addr in ("0.0.0.0", "*", "::", "[::]")


def listeners() -> List[Listener]:
    res = run(["ss", "-H", "-tulnp"], timeout=8)
    out: List[Listener] = []
    for ln in res.out.splitlines():
        parts = ln.split()
        if len(parts) < 5:
            continue
        local = parts[4]
        if ":" not in local:
            continue
        addr, _, port = local.rpartition(":")
        if not port.isdigit():
            continue
        proc, pid = "", 0
        m = re.search(r'\(\("([^"]+)",pid=(\d+)', ln)
        if m:
            proc, pid = m.group(1), int(m.group(2))
        out.append(Listener(parts[0], addr.strip("[]"), int(port), proc, pid))
    return out


def port_owner(port: int, ls: Optional[List[Listener]] = None) -> Optional[Listener]:
    for l in (ls if ls is not None else listeners()):
        if l.port == port and l.proto.startswith("tcp"):
            return l
    return None


# ───────────────────────── модель сайта ─────────────────────────

@dataclass
class Site:
    name: str
    file: str                         # путь к конфигу в sites-available
    managed: bool = False
    enabled: bool = False
    enabled_kind: str = "none"        # link | file | none
    type: str = "custom"
    domains: List[str] = field(default_factory=list)
    port: int = 80
    root: str = ""
    upstream_port: int = 0
    redirect_to: str = ""
    redirect_code: int = 301
    websocket: bool = False
    spa: bool = False
    cache: bool = True
    ssl: bool = False
    force_https: bool = True
    max_body: int = 50
    custom: bool = False              # конфиг правили вручную поверх мастера
    created: str = ""
    # для чужих конфигов (разбор текста)
    ports_seen: List[int] = field(default_factory=list)
    target_seen: str = ""

    @property
    def state(self) -> str:
        return "Запущен" if self.enabled else "Остановлен"

    @property
    def link(self) -> str:
        return os.path.join(d_enabled(), os.path.basename(self.file))

    def meta(self) -> Dict[str, Any]:
        keys = ["name", "type", "domains", "port", "root", "upstream_port", "redirect_to", "redirect_code",
                "websocket", "spa", "cache", "ssl", "force_https", "max_body", "created"]
        return {k: getattr(self, k) for k in keys}

    def urls(self) -> List[str]:
        out = []
        hosts = self.domains or ["<IP-сервера>"]
        for h in hosts:
            if self.ssl:
                out.append(f"https://{h}/")
            else:
                out.append(f"http://{h}" + ("" if self.port == 80 else f":{self.port}") + "/")
        return out

    def log_paths(self) -> Tuple[str, str]:
        """Пути, как они записаны в конфиге (для чтения файла оборачивать в P())."""
        base = cfg()["log_dir"]
        return (f"{base}/{self.name}.access.log", f"{base}/{self.name}.error.log")


# ───────────────────────── генерация конфига ─────────────────────────

def cert_dir(domain: str) -> str:
    """Путь, как он записывается в конфиг."""
    return f"/etc/letsencrypt/live/{domain}"


def cert_exists(site: Site) -> bool:
    if not site.domains:
        return False
    d = P(cert_dir(site.domains[0]))
    return os.path.exists(os.path.join(d, "fullchain.pem")) and os.path.exists(os.path.join(d, "privkey.pem"))


def _acme_block() -> str:
    return (f"    location ^~ /.well-known/acme-challenge/ {{\n"
            f"        root {acme_root()};\n"
            f"        default_type text/plain;\n"
            f"    }}\n")


def _location_body(s: Site) -> str:
    if s.type == TYPE_STATIC:
        try_files = "$uri /index.html" if s.spa else "$uri $uri/ =404"
        out = f"    root {s.root};\n    index index.html index.htm;\n\n"
        if s.cache:
            out += ("    location ~* \\.(?:css|js|mjs|jpg|jpeg|png|gif|webp|avif|svg|ico|woff2?|ttf)$ {\n"
                    "        expires 30d;\n        access_log off;\n    }\n\n")
        out += f"    location / {{\n        try_files {try_files};\n    }}\n"
        return out
    if s.type == TYPE_PROXY:
        out = ("    location / {\n"
               f"        proxy_pass http://127.0.0.1:{s.upstream_port};\n"
               "        proxy_http_version 1.1;\n"
               "        proxy_set_header Host $host;\n"
               "        proxy_set_header X-Real-IP $remote_addr;\n"
               "        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;\n"
               "        proxy_set_header X-Forwarded-Proto $scheme;\n")
        if s.websocket:
            out += ("        proxy_set_header Upgrade $http_upgrade;\n"
                    "        proxy_set_header Connection \"upgrade\";\n"
                    "        proxy_read_timeout 3600s;\n")
        out += "    }\n"
        return out
    if s.type == TYPE_REDIRECT:
        target = s.redirect_to.rstrip("/")
        return f"    location / {{\n        return {s.redirect_code} {target}$request_uri;\n    }}\n"
    return ""


def render_body(s: Site) -> str:
    """Тело конфига (без служебного заголовка)."""
    names = " ".join(s.domains) if s.domains else "_"
    acc, err = s.log_paths()
    common_head = (f"    server_name {names};\n\n"
                   f"    access_log {acc};\n"
                   f"    error_log {err};\n"
                   f"    client_max_body_size {s.max_body}m;\n\n")
    has_cert = s.ssl and cert_exists(s)
    use_acme = bool(s.domains) and s.port == 80
    out = ""
    if has_cert:
        # HTTP: ACME + редирект на HTTPS
        out += "server {\n    listen 80;\n    listen [::]:80;\n" + f"    server_name {names};\n\n"
        out += _acme_block() + "\n"
        if s.force_https:
            out += "    location / {\n        return 301 https://$host$request_uri;\n    }\n"
        else:
            out += f"    access_log {acc};\n    error_log {err};\n" + _location_body(s)
        out += "}\n\n"
        c = cert_dir(s.domains[0])
        out += "server {\n    listen 443 ssl http2;\n    listen [::]:443 ssl http2;\n"
        out += common_head
        out += (f"    ssl_certificate {c}/fullchain.pem;\n"
                f"    ssl_certificate_key {c}/privkey.pem;\n"
                "    ssl_protocols TLSv1.2 TLSv1.3;\n"
                "    ssl_prefer_server_ciphers off;\n"
                "    ssl_session_timeout 1d;\n\n")
        out += _location_body(s) + "}\n"
        return out
    out += f"server {{\n    listen {s.port};\n    listen [::]:{s.port};\n" + common_head
    if use_acme:
        out += _acme_block() + "\n"
    out += _location_body(s) + "}\n"
    return out


def render_file(s: Site) -> str:
    body = render_body(s)
    sha = hashlib.sha256(body.encode()).hexdigest()[:16]
    meta = s.meta()
    meta["body_sha"] = sha
    head = (f"{HEADER_MARK} (n. VPS STK 2) — файл создан мастером.\n"
            "# Меняй настройки через dummy-nginx. Ручные правки допустимы, но тогда сайт\n"
            "# будет помечен как «вручную изменён».\n"
            f"{META_PREFIX}{json.dumps(meta, ensure_ascii=False, sort_keys=True)}\n\n")
    return head + body


# ───────────────────────── разбор существующих файлов ─────────────────────────

def parse_file(path: str, enabled: bool, kind: str) -> Site:
    name = os.path.basename(path)
    if name.endswith(".conf"):
        name = name[:-5]
    text = read_text(path)
    site = Site(name=name, file=path, enabled=enabled, enabled_kind=kind)
    meta = None
    body_start = 0
    if text.startswith(HEADER_MARK):
        for ln in text.splitlines():
            body_start += len(ln) + 1
            if ln.startswith(META_PREFIX):
                try:
                    meta = json.loads(ln[len(META_PREFIX):])
                except ValueError:
                    meta = None
                break
    if meta:
        try:
            for k, v in meta.items():
                if k != "body_sha" and hasattr(site, k):
                    setattr(site, k, v)
            site.managed = True
            body = text[body_start:].lstrip("\n")
            site.custom = hashlib.sha256(body.encode()).hexdigest()[:16] != meta.get("body_sha")
        except Exception:
            site.managed = False
    if not site.managed:
        site.type = "custom"
        names = re.findall(r"^\s*server_name\s+([^;]+);", text, re.M)
        doms: List[str] = []
        for n in names:
            doms += [x for x in n.split() if x != "_"]
        site.domains = list(dict.fromkeys(doms))
        site.ports_seen = sorted({int(p) for p in re.findall(r"^\s*listen\s+(?:\[::\]:|[\d.]+:)?(\d+)", text, re.M)})
        site.port = site.ports_seen[0] if site.ports_seen else 80
        site.ssl = bool(re.search(r"^\s*listen\s+[^;]*\bssl\b", text, re.M))
        m = re.search(r"proxy_pass\s+([^;]+);", text)
        r = re.search(r"^\s*root\s+([^;]+);", text, re.M)
        if m:
            site.target_seen = "→ " + m.group(1).strip()
            pm = re.search(r":(\d+)", m.group(1))
            if pm:
                site.upstream_port = int(pm.group(1))
        elif r:
            site.target_seen = r.group(1).strip()
            site.root = site.target_seen
    return site


def list_sites() -> List[Site]:
    av, en = d_avail(), d_enabled()
    sites: Dict[str, Site] = {}
    if os.path.isdir(av):
        for fn in sorted(os.listdir(av)):
            p = os.path.join(av, fn)
            if not os.path.isfile(p) or fn.startswith(".") or fn.endswith((".bak", "~", ".dpkg-old", ".dpkg-dist")):
                continue
            ep = os.path.join(en, fn)
            kind, on = "none", False
            if os.path.islink(ep):
                on = os.path.exists(ep)
                kind = "link"
            elif os.path.isfile(ep):
                on, kind = True, "file"
            sites[fn] = parse_file(p, on, kind)
    if os.path.isdir(en):  # файлы, лежащие только в sites-enabled
        for fn in sorted(os.listdir(en)):
            if fn in sites or fn.startswith("."):
                continue
            p = os.path.join(en, fn)
            if os.path.isfile(p):
                sites[fn] = parse_file(p, True, "file")
    return sorted(sites.values(), key=lambda s: s.name)


def get_site(name: str) -> Optional[Site]:
    for s in list_sites():
        if s.name == name:
            return s
    return None


# ───────────────────────── nginx как служба ─────────────────────────

def nginx_version() -> str:
    r = run(["nginx", "-v"], timeout=5)
    m = re.search(r"nginx/([\d.]+)", r.text)
    return m.group(1) if m else ""


def nginx_active() -> bool:
    return run(["systemctl", "is-active", "nginx"], timeout=8).out.strip() == "active"


def nginx_test() -> core.Result:
    return run(["nginx", "-t"], timeout=20)


def validate_standalone(content: str) -> core.Result:
    """Проверка конфига отключённого сайта: оборачиваем в минимальный nginx.conf."""
    with tempfile.TemporaryDirectory(prefix="dnx-") as tmp:
        site = os.path.join(tmp, "site.conf")
        main = os.path.join(tmp, "nginx.conf")
        with open(site, "w", encoding="utf-8") as fh:
            fh.write(content)
        with open(main, "w", encoding="utf-8") as fh:
            fh.write(f"pid {tmp}/n.pid;\nevents {{}}\nhttp {{\n    include {site};\n}}\n")
        return run(["nginx", "-t", "-c", main], timeout=20)


def nginx_reload() -> core.Result:
    if not nginx_active():
        return core.Result(0, "nginx не запущен — изменения вступят в силу при его запуске.", "")
    return run(["systemctl", "reload", "nginx"], timeout=30)


def nginx_service(action: str) -> core.Result:
    if action not in ("start", "stop", "restart", "reload"):
        return core.Result(2, "", "неизвестное действие")
    if action in ("start", "restart", "reload"):
        t = nginx_test()
        if not t.ok:
            return core.Result(1, "", "Конфигурация nginx содержит ошибку, действие отменено:\n" + t.text)
    r = run(["systemctl", action, "nginx"], timeout=60)
    audit(f"nginx {action}", "ok" if r.ok else r.text)
    return r


# ───────────────────────── бэкапы конфигов ─────────────────────────

def backup_file(path: str, tag: str) -> Optional[str]:
    if not os.path.isfile(path):
        return None
    os.makedirs(d_backups(), exist_ok=True)
    dst = os.path.join(d_backups(), f"{tag}-{time.strftime('%Y%m%d-%H%M%S')}.conf")
    shutil.copy2(path, dst)
    keep = int(cfg().get("config_backups_keep", 20))
    olds = sorted(f for f in os.listdir(d_backups()) if f.startswith(tag + "-"))
    for f in olds[:-keep]:
        try:
            os.unlink(os.path.join(d_backups(), f))
        except OSError:
            pass
    return dst


def list_backups(name: str) -> List[str]:
    if not os.path.isdir(d_backups()):
        return []
    return sorted((os.path.join(d_backups(), f) for f in os.listdir(d_backups()) if f.startswith(name + "-")),
                  reverse=True)


# ───────────────────────── проверка конфликтов ─────────────────────────

@dataclass
class Issue:
    level: str   # error | warn
    text: str


def check_issues(site: Site, others: Optional[List[Site]] = None, ls: Optional[List[Listener]] = None) -> List[Issue]:
    issues: List[Issue] = []
    others = [o for o in (others if others is not None else list_sites()) if o.name != site.name]
    ls = ls if ls is not None else listeners()
    ports = [site.port] + ([443] if site.ssl else [])
    for o in others:
        if not o.enabled:
            continue
        o_ports = set(o.ports_seen or [o.port]) | ({443} if o.ssl else set())
        shared = set(ports) & o_ports
        if not shared:
            continue
        common = set(site.domains) & set(o.domains)
        if common:
            issues.append(Issue("error", f"Домен {', '.join(sorted(common))} на порту {sorted(shared)[0]} уже обслуживает сайт «{o.name}»."))
        elif not site.domains and not o.domains:
            issues.append(Issue("warn", f"Сайт «{o.name}» тоже без домена на порту {sorted(shared)[0]} — отвечать будет только один из двух."))
    # порт занят чужим процессом
    for p in ports:
        own = port_owner(p, ls)
        if own and own.process and own.process != "nginx":
            issues.append(Issue("error", f"Порт {p} уже занят процессом «{own.process}» (PID {own.pid})."))
    if site.type == TYPE_PROXY:
        if site.upstream_port == site.port:
            issues.append(Issue("error", "Порт приложения совпадает с портом сайта — получится петля."))
        elif not port_owner(site.upstream_port, ls):
            issues.append(Issue("warn", f"На порту {site.upstream_port} сейчас никто не слушает — приложение не запущено? Сайт будет отвечать 502."))
    if site.type == TYPE_STATIC and site.root and not os.path.isdir(P(site.root)):
        issues.append(Issue("warn", f"Папка {site.root} не существует — будет создана."))
    try:
        from .. import firewall
        for p in ports:
            if firewall.port_allowed(p) is False:
                issues.append(Issue("warn", f"Файрвол ufw включён, а порт {p} не открыт — снаружи сайт виден не будет (Файрвол → Открыть порт)."))
    except Exception:  # noqa: BLE001
        pass
    if site.ssl and site.port != 80:
        issues.append(Issue("error", "HTTPS через Let's Encrypt поддерживается только для сайтов на порту 80."))
    if site.ssl and not site.domains:
        issues.append(Issue("error", "Для HTTPS нужен хотя бы один домен."))
    return issues


def used_ports(sites: Optional[List[Site]] = None, ls: Optional[List[Listener]] = None) -> set:
    used = {l.port for l in (ls if ls is not None else listeners())}
    for s in (sites if sites is not None else list_sites()):
        used.update(s.ports_seen or [s.port])
        if s.upstream_port:
            used.add(s.upstream_port)
    return used


def free_port(start: Optional[int] = None) -> int:
    lo, hi = cfg()["port_range"]
    used = used_ports()
    p = start if start and lo <= start <= hi else lo
    while p <= hi:
        if p not in used:
            return p
        p += 1
    raise RuntimeError("В заданном диапазоне нет свободных портов.")


# ───────────────────────── применение изменений ─────────────────────────

@dataclass
class Outcome:
    ok: bool
    message: str
    detail: str = ""


def _enable_link(s_file: str) -> None:
    fn = os.path.basename(s_file)
    os.makedirs(d_enabled(), exist_ok=True)
    link = os.path.join(d_enabled(), fn)
    if os.path.lexists(link):
        os.unlink(link)
    os.symlink(os.path.relpath(s_file, d_enabled()), link)


def _disable_link(s_file: str) -> None:
    link = os.path.join(d_enabled(), os.path.basename(s_file))
    if os.path.islink(link):
        os.unlink(link)


def _apply_validated(rollback, reload_after: bool = True) -> Outcome:
    """nginx -t → reload. Если проверка не прошла — вызвать rollback()."""
    t = nginx_test()
    if not t.ok:
        rollback()
        return Outcome(False, "Конфигурация не прошла проверку — всё возвращено как было.", t.text)
    if reload_after:
        r = nginx_reload()
        if not r.ok:
            rollback()
            nginx_reload()
            return Outcome(False, "nginx не смог применить конфигурацию — всё возвращено как было.", r.text)
        return Outcome(True, "Применено.", r.out.strip())
    return Outcome(True, "Проверено.", "")


def ensure_root_dir(s: Site) -> None:
    if s.domains and s.port == 80:
        os.makedirs(P(acme_root()), exist_ok=True)
    if s.type != TYPE_STATIC or not s.root:
        return
    rp = P(s.root)
    if not os.path.isdir(rp):
        os.makedirs(rp, exist_ok=True)
        try:
            shutil.chown(rp, "www-data", "www-data")
        except (LookupError, PermissionError, OSError):
            pass
    idx = os.path.join(rp, "index.html")
    if not any(os.path.exists(os.path.join(rp, f)) for f in ("index.html", "index.htm")):
        atomic_write(idx, PLACEHOLDER.format(name=s.name), 0o644)
        try:
            shutil.chown(idx, "www-data", "www-data")
        except (LookupError, PermissionError, OSError):
            pass


def save_site(s: Site, start: bool = True, creating: bool = False) -> Outcome:
    """Создать/обновить управляемый сайт."""
    with file_lock("nginx"):
        existing = get_site(s.name)
        if creating and existing:
            return Outcome(False, "Сайт с таким именем уже существует.")
        if not creating and existing and not existing.managed:
            return Outcome(False, "Этот сайт создан не мастером — редактируй его конфиг напрямую.")
        if not s.created:
            s.created = time.strftime("%Y-%m-%d %H:%M")
        errs = [i for i in check_issues(s) if i.level == "error"]
        if errs:
            return Outcome(False, errs[0].text)
        path = os.path.join(d_avail(), s.name + ".conf")
        s.file = path
        os.makedirs(d_avail(), exist_ok=True)
        old = read_text(path) if os.path.exists(path) else None
        was_enabled = bool(existing and existing.enabled)
        ensure_root_dir(s)
        if old is not None:
            backup_file(path, s.name)
        content = render_file(s)
        atomic_write(path, content, 0o644)
        will_enable = start or was_enabled

        def rollback() -> None:
            if old is None:
                try:
                    os.unlink(path)
                except OSError:
                    pass
            else:
                atomic_write(path, old, 0o644)
            if will_enable and not was_enabled:
                _disable_link(path)

        if will_enable:
            if not (existing and existing.enabled_kind == "file"):
                _enable_link(path)
            out = _apply_validated(rollback)
        else:
            v = validate_standalone(content)
            if not v.ok:
                rollback()
                out = Outcome(False, "Конфигурация не прошла проверку — файл не сохранён.", v.text)
            else:
                out = Outcome(True, "Сохранено (сайт остановлен).", "")
        audit(("создан сайт " if creating else "изменён сайт ") + s.name, "ok" if out.ok else out.detail)
        return out


def set_enabled(name: str, on: bool) -> Outcome:
    with file_lock("nginx"):
        s = get_site(name)
        if not s:
            return Outcome(False, "Сайт не найден.")
        if s.enabled_kind == "file":
            return Outcome(False, "Файл лежит прямо в sites-enabled, а не ссылкой — STK не управляет его запуском. "
                                  "Перенесите его в sites-available и создайте ссылку.")
        if on == s.enabled:
            return Outcome(True, "Уже в нужном состоянии.")
        if on:
            _enable_link(s.file)
            out = _apply_validated(lambda: _disable_link(s.file))
        else:
            _disable_link(s.file)
            out = _apply_validated(lambda: _enable_link(s.file))
        audit(("запуск " if on else "остановка ") + name, "ok" if out.ok else out.detail)
        if out.ok:
            out.message = "Сайт запущен." if on else "Сайт остановлен."
        return out


def reload_site(name: str) -> Outcome:
    """У nginx нет «перезапуска сайта»: корректный аналог — проверка + мягкий reload."""
    with file_lock("nginx"):
        t = nginx_test()
        if not t.ok:
            return Outcome(False, "Конфигурация содержит ошибку — перезагрузка не выполнена.", t.text)
        r = nginx_reload()
        audit("reload nginx (сайт " + name + ")", "ok" if r.ok else r.text)
        return Outcome(r.ok, "Настройки применены (мягкий reload, без обрыва соединений)." if r.ok else "Ошибка reload.",
                       r.text)


def write_raw(name: str, new_content: str) -> Outcome:
    """Записать правки конфига, внесённые вручную; откат при ошибке."""
    with file_lock("nginx"):
        s = get_site(name)
        if not s:
            return Outcome(False, "Сайт не найден.")
        path = s.file
        old = read_text(path)
        if new_content == old:
            return Outcome(True, "Без изменений.")
        backup_file(path, s.name)
        atomic_write(path, new_content, 0o644)
        if s.enabled:
            out = _apply_validated(lambda: atomic_write(path, old, 0o644))
        else:
            v = validate_standalone(new_content)
            if v.ok:
                out = Outcome(True, "Сохранено (сайт остановлен).")
            else:
                atomic_write(path, old, 0o644)
                out = Outcome(False, "Конфигурация не прошла проверку — файл возвращён как был.", v.text)
        audit("правка конфига " + name, "ok" if out.ok else out.detail)
        return out


def restore_backup(name: str, backup: str) -> Outcome:
    return write_raw(name, read_text(backup))


def delete_site(name: str) -> Outcome:
    with file_lock("nginx"):
        s = get_site(name)
        if not s:
            return Outcome(False, "Сайт не найден.")
        if s.enabled_kind == "file":
            return Outcome(False, "Файл лежит прямо в sites-enabled — удалите его вручную.")
        was = s.enabled
        bk = backup_file(s.file, s.name)
        _disable_link(s.file)
        old = read_text(s.file)
        os.unlink(s.file)

        def rollback() -> None:
            atomic_write(s.file, old, 0o644)
            if was:
                _enable_link(s.file)

        out = _apply_validated(rollback) if was else Outcome(True, "")
        if out.ok:
            out.message = "Сайт удалён. Файлы сайта и логи не тронуты."
            out.detail = f"Копия конфига: {bk}" if bk else ""
        audit("удалён сайт " + name, "ok" if out.ok else out.detail)
        return out


# ───────────────────────── HTTPS (Let's Encrypt) ─────────────────────────

def certbot_available() -> bool:
    return core.have("certbot")


def certbot_command(s: Site, email: Optional[str]) -> List[str]:
    cmd = ["certbot", "certonly", "--webroot", "-w", acme_root(), "--non-interactive", "--agree-tos",
           "--keep-until-expiring", "--cert-name", s.domains[0],
           "--deploy-hook", "systemctl reload nginx"]
    if email:
        cmd += ["-m", email]
    else:
        cmd += ["--register-unsafely-without-email"]
    for d in s.domains:
        if d.startswith("*."):
            continue
        cmd += ["-d", d]
    return cmd


def cert_expiry(s: Site) -> Optional[str]:
    if not s.domains:
        return None
    pem = os.path.join(P(cert_dir(s.domains[0])), "fullchain.pem")
    if not os.path.exists(pem):
        return None
    r = run(["openssl", "x509", "-enddate", "-noout", "-in", pem], timeout=8)
    m = re.search(r"notAfter=(.+)", r.out)
    if not m:
        return None
    try:
        t = time.mktime(time.strptime(m.group(1).strip(), "%b %d %H:%M:%S %Y %Z"))
        days = int((t - time.time()) / 86400)
        return f"{time.strftime('%d.%m.%Y', time.localtime(t))} (осталось {days} дн.)"
    except ValueError:
        return m.group(1).strip()


# ───────────────────────── проба сайта ─────────────────────────

def probe(s: Site, timeout: float = 5.0) -> Tuple[bool, str]:
    """HTTP-запрос к самому себе с нужным Host. Возвращает (успех, описание)."""
    import http.client
    host = s.domains[0] if s.domains else "localhost"
    port = s.port
    t0 = time.time()
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        c.request("GET", "/", headers={"Host": host, "User-Agent": "dummy-nginx-probe"})
        r = c.getresponse()
        r.read(1024)
        ms = int((time.time() - t0) * 1000)
        c.close()
        ok = r.status < 500
        extra = ""
        loc = r.getheader("Location")
        if loc:
            extra = f" → {loc}"
        return ok, f"HTTP {r.status} {r.reason}{extra} за {ms} мс"
    except (OSError, http.client.HTTPException) as exc:
        return False, f"нет ответа на 127.0.0.1:{port} ({exc})"


# ───────────────────────── заготовка страницы ─────────────────────────

PLACEHOLDER = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{name}</title>
<style>
html,body{{height:100%;margin:0}}
body{{display:grid;place-items:center;background:radial-gradient(1200px 600px at 50% 0%,#2a2466,#0c0a1e);
color:#e2e2f5;font:16px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}}
main{{text-align:center;padding:24px}}
h1{{font-size:2.2rem;margin:.2em 0;background:linear-gradient(90deg,#b7a8ff,#608cff);-webkit-background-clip:text;color:transparent}}
p{{color:#797ea8}}code{{background:#1b1740;padding:2px 8px;border-radius:6px}}
</style></head><body><main>
<h1>Сайт «{name}» запущен</h1>
<p>Положите свои файлы в папку этого сайта — и эта заглушка исчезнет.</p>
<p>Создано с помощью <code>dummy-nginx</code> · n. VPS STK 2</p>
</main></body></html>
"""
