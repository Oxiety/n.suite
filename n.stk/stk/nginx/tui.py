"""dummy-nginx: интерфейс в духе IIS Manager — прямо в терминале."""
from __future__ import annotations

import copy
import json
import os
import socket
import subprocess
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from .. import core
from nui import term as ui
from nui.term import Act, C, Col, G, Term, box, confirm, dot, kv, list_view, menu, message, pager, prompt_text, spinner, st
from . import engine as E
from .engine import Site


# ───────────────────────── вспомогательное ─────────────────────────

def tail_lines(path: str, n: int = 300) -> List[str]:
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(size - 512 * 1024, 0))
            data = fh.read().decode("utf-8", "replace")
        lines = data.splitlines()
        return lines[-n:]
    except OSError:
        return []


def show_outcome(term: Term, out: E.Outcome, title: str = "Результат") -> Tuple[str, str]:
    """Показывает подробности при ошибке, возвращает (kind, text) для строки статуса."""
    if out.ok:
        return ("ok", out.message)
    lines = [st(out.message, C.bad, bold=True)]
    if out.detail:
        lines += [""] + out.detail.splitlines()[:14]
    message(term, "Не получилось", lines, "err")
    return ("err", out.message)


def state_color(r: Dict[str, Any]):
    return C.ok if r["site"].enabled else C.dim


def site_target(s: Site) -> str:
    if s.type == E.TYPE_STATIC:
        return s.root
    if s.type == E.TYPE_PROXY:
        return f"→ 127.0.0.1:{s.upstream_port}"
    if s.type == E.TYPE_REDIRECT:
        return f"⇒ {s.redirect_to}" if ui.UNICODE else f"=> {s.redirect_to}"
    return s.target_seen or "—"


def type_label(s: Site) -> str:
    if s.managed:
        return E.TYPE_TITLES.get(s.type, s.type) + (" *" if s.custom else "")
    return "Внешний конфиг"


# ───────────────────────── мастер создания/редактирования ─────────────────────────

class Cancel(Exception):
    pass


def _summary(d: Dict[str, Any]) -> List[str]:
    lines: List[str] = []
    if d.get("name"):
        lines.append(kv("Имя", st(d["name"], C.white, bold=True), 12))
    if d.get("type"):
        lines.append(kv("Тип", E.TYPE_TITLES.get(d["type"], d["type"]), 12))
    if "domains" in d and d.get("_domains_set"):
        lines.append(kv("Домены", " ".join(d["domains"]) or "любой хост", 12))
    if d.get("_port_set"):
        lines.append(kv("Порт", str(d["port"]), 12))
    return lines


def wizard(term: Term, existing: Optional[Site] = None) -> Optional[Tuple[Site, bool, bool]]:
    """Возвращает (site, start_now, want_cert) или None."""
    editing = existing is not None
    if existing:
        d: Dict[str, Any] = {k: v for k, v in existing.meta().items()}
        d["_domains_set"] = d["_port_set"] = True
    else:
        d = {"type": E.TYPE_STATIC, "name": "", "domains": [], "port": core.load_config()["nginx"]["default_port"],
             "root": "", "upstream_port": 0, "redirect_to": "", "redirect_code": 301, "websocket": False, "spa": False,
             "cache": True, "ssl": False, "force_https": True, "max_body": 50}
    want_cert = bool(d.get("ssl"))
    start_now = True
    sites = E.list_sites()
    names = [s.name for s in sites]
    ls = E.listeners()
    title = "Настройки сайта" if editing else "Новый сайт"

    steps: List[str] = []
    if not editing:
        steps += ["type", "name"]
    steps += ["domains", "port", "target"]
    steps += ["https", "review"]
    total = len(steps)
    i = 0
    while 0 <= i < total:
        step = steps[i]
        tag = f"шаг {i + 1}/{total}"
        ctx = _summary(d)
        if step == "type":
            r = menu(term, f"{title} · {tag}", [
                (E.TYPE_STATIC, "Статический сайт", "папка с HTML/CSS/JS"),
                (E.TYPE_PROXY, "Приложение", "перенаправлять на порт программы (Node, Python, Docker…)"),
                (E.TYPE_REDIRECT, "Редирект", "отправлять посетителей на другой адрес"),
            ], subtitle=[st("Что вы хотите выкатить?", C.text, bold=True)], width=84,
                selected=[E.TYPE_STATIC, E.TYPE_PROXY, E.TYPE_REDIRECT].index(d["type"]), keys=False)
            if r is None:
                return None
            d["type"] = r
            i += 1
        elif step == "name":
            r = prompt_text(term, title, "Короткое имя сайта (латиницей)", d["name"],
                            lambda v: E.validate_name(v, names), context=ctx, step=tag,
                            hint="Например: blog, shop, api. Станет именем конфиг-файла.")
            if r is None:
                i -= 1
                continue
            d["name"] = r
            i += 1
        elif step == "domains":
            r = prompt_text(term, title, "Домены сайта (через пробел). Пусто — любой запрос",
                            " ".join(d["domains"]), E.validate_domains, allow_empty=True, context=ctx, step=tag,
                            hint="Например: example.com www.example.com   ·   можно оставить пустым, если сайт по IP или за Cloudflare")
            if r is None:
                i -= 1
                continue
            d["domains"] = E.parse_domains(r)
            d["_domains_set"] = True
            i += 1
        elif step == "port":
            owner_hint = "80 — стандартный порт сайта. Другой порт нужен, если nginx стоит за Cloudflare/балансировщиком."
            r = prompt_text(term, title, "Порт, на котором nginx принимает запросы к сайту", str(d["port"]),
                            E.validate_port, context=ctx, step=tag, hint=owner_hint)
            if r is None:
                i -= 1
                continue
            d["port"] = int(r)
            d["_port_set"] = True
            tmp = _to_site(d, existing)
            errs = [x for x in E.check_issues(tmp, [s for s in sites if not existing or s.name != existing.name], ls)
                    if x.level == "error" and not x.text.startswith("HTTPS")]
            if errs:
                message(term, "Конфликт порта", [st(errs[0].text, C.bad), "", "Выберите другой порт или другой домен."], "err")
                continue
            i += 1
        elif step == "target":
            try:
                ok = _step_target(term, d, existing, ctx, tag, sites, ls)
            except Cancel:
                ok = False
            if not ok:
                i -= 1
                continue
            i += 1
        elif step == "https":
            if d["port"] == 80 and d["domains"]:
                have_cert = E.cert_exists(_to_site(d, existing))
                lines = [st("Включить HTTPS (бесплатный сертификат Let's Encrypt)?", C.text, bold=True), ""]
                if have_cert:
                    lines.append("Сертификат для этого домена уже есть на сервере — подключим его.")
                else:
                    lines.append("Домен должен уже указывать на IP этого сервера (A-запись в DNS).")
                    if not E.certbot_available():
                        lines.append(st("certbot не установлен — после создания сайта подскажу, как его поставить.", C.warn))
                    lines.append("Сначала сайт запустится по HTTP, затем выпустится сертификат.")
                want_cert = confirm(term, lines, "HTTPS · " + tag, yes="Включить", no="Пропустить",
                                    default_yes=bool(d.get("ssl") or have_cert))
                d["ssl"] = want_cert and have_cert
            else:
                want_cert = False
                d["ssl"] = False
            i += 1
        elif step == "review":
            tmp = _to_site(d, existing)
            issues = E.check_issues(tmp, [s for s in sites if not existing or s.name != existing.name], ls)
            lines = [kv("Имя", st(tmp.name, C.white, bold=True), 12),
                     kv("Тип", E.TYPE_TITLES[tmp.type], 12),
                     kv("Домены", " ".join(tmp.domains) or "любой хост", 12),
                     kv("Порт", str(tmp.port), 12)]
            if tmp.type == E.TYPE_STATIC:
                lines.append(kv("Папка", tmp.root, 12))
                lines.append(kv("Режим", ("SPA (всё → index.html) " if tmp.spa else "обычный ") +
                                ("· кэш статики" if tmp.cache else ""), 12))
            elif tmp.type == E.TYPE_PROXY:
                lines.append(kv("Приложение", f"127.0.0.1:{tmp.upstream_port}" + (" · WebSocket" if tmp.websocket else ""), 12))
            else:
                lines.append(kv("Редирект", f"{tmp.redirect_code} → {tmp.redirect_to}", 12))
            lines.append(kv("HTTPS", "да" if (tmp.ssl or want_cert) else "нет", 12))
            for it in issues:
                col, ic = (C.bad, G["bad"]) if it.level == "error" else (C.warn, G["warn"])
                lines.append(st(f"{ic} {it.text}", col))
            has_err = any(x.level == "error" for x in issues)
            items = []
            if not has_err:
                items.append(("c", "Сохранить и запустить" if not editing else "Сохранить и применить", ""))
                if not editing:
                    items.append(("s", "Создать, но не запускать", "сайт появится в списке остановленным"))
            items += [("v", "Показать конфиг", "как он будет записан"), ("b", "Назад", "изменить ответы"),
                      ("x", "Отмена", "ничего не создавать")]
            r = menu(term, "Проверьте и подтвердите", items, subtitle=lines + [""], width=84)
            if r in (None, "x"):
                if r is None or confirm(term, ["Выйти из мастера без сохранения?"]):
                    return None
                continue
            if r == "b":
                i -= 1
            elif r == "v":
                pager(term, "Предпросмотр конфига", E.render_file(tmp).splitlines())
            else:
                start_now = (r == "c")
                return tmp, start_now, want_cert
    return None


def _to_site(d: Dict[str, Any], existing: Optional[Site]) -> Site:
    s = Site(name=d["name"], file=existing.file if existing else "", managed=True, type=d["type"],
             domains=list(d["domains"]), port=int(d["port"]), root=d.get("root", ""),
             upstream_port=int(d.get("upstream_port") or 0), redirect_to=d.get("redirect_to", ""),
             redirect_code=int(d.get("redirect_code", 301)), websocket=bool(d.get("websocket")),
             spa=bool(d.get("spa")), cache=bool(d.get("cache", True)), ssl=bool(d.get("ssl")),
             force_https=bool(d.get("force_https", True)), max_body=int(d.get("max_body", 50)),
             created=d.get("created", ""))
    return s


def _step_target(term: Term, d: Dict[str, Any], existing: Optional[Site], ctx: List[str], tag: str,
                 sites: List[Site], ls: List[E.Listener]) -> bool:
    title = "Настройки сайта" if existing else "Новый сайт"
    if d["type"] == E.TYPE_STATIC:
        default = d.get("root") or (E.web_root().rstrip("/") + "/" + d["name"])
        r = prompt_text(term, title, "Папка с файлами сайта", default, E.validate_path, context=ctx, step=tag,
                        hint="Если папки нет — создам и положу красивую заглушку.")
        if r is None:
            return False
        d["root"] = r.rstrip("/") or r
        d["spa"] = confirm(term, ["Это одностраничное приложение (React/Vue/SPA)?",
                                  "Тогда все неизвестные адреса будут отдавать index.html."],
                           title, yes="Да, SPA", no="Нет, обычный сайт", default_yes=bool(d.get("spa")))
        return True
    if d["type"] == E.TYPE_PROXY:
        suggested = d.get("upstream_port") or 0
        if not suggested:
            try:
                suggested = E.free_port()
            except RuntimeError:
                suggested = 8001
        busy = {l.port: l.process for l in ls if l.process}
        hint = f"Порт, на котором слушает ваше приложение. Свободный порт для нового: {suggested}."
        r = prompt_text(term, title, "Порт приложения (на 127.0.0.1)", str(suggested), E.validate_port,
                        context=ctx, step=tag, hint=hint)
        if r is None:
            return False
        d["upstream_port"] = int(r)
        own = E.port_owner(int(r), ls)
        if own is None:
            message(term, "Заметка", ["Сейчас на этом порту никто не слушает.",
                                      "Это нормально, если приложение ещё не запущено — сайт начнёт работать, как только оно стартует."],
                    "warn")
        d["websocket"] = confirm(term, ["Приложению нужен WebSocket?", "(чаты, live-обновления, Socket.IO и т. п.)"],
                                 title, yes="Да", no="Нет", default_yes=bool(d.get("websocket")))
        return True
    r = prompt_text(term, title, "Куда перенаправлять (полный адрес)", d.get("redirect_to") or "https://", E.validate_url,
                    context=ctx, step=tag, hint="Например: https://example.com — путь запроса добавится автоматически.")
    if r is None:
        return False
    d["redirect_to"] = r
    d["redirect_code"] = 301 if confirm(term, ["Редирект постоянный (301)?", "Постоянный запоминают браузеры и поисковики."],
                                        title, yes="Постоянный 301", no="Временный 302", default_yes=d.get("redirect_code", 301) == 301) else 302
    return True


# ───────────────────────── HTTPS ─────────────────────────

def _state_file() -> str:
    return os.path.join(core.STATE_DIR, "dummy-nginx.json")


def _load_state() -> Dict[str, Any]:
    try:
        return json.loads(core.read_text(_state_file()) or "{}")
    except ValueError:
        return {}


def issue_cert(term: Term, s: Site) -> Tuple[str, str]:
    if not s.domains:
        return ("err", "Для HTTPS нужен домен.")
    if s.port != 80:
        return ("err", "HTTPS поддерживается для сайтов на порту 80.")
    if not E.certbot_available():
        message(term, "Нужен certbot", [
            "На сервере не установлен certbot — программа выпуска сертификатов Let's Encrypt.", "",
            st("Установка (одна команда):", C.text, bold=True),
            "  sudo apt install certbot", "",
            "Потом снова выберите «HTTPS» для этого сайта."], "warn")
        return ("warn", "certbot не установлен.")
    if not s.enabled:
        return ("warn", "Сначала запустите сайт — Let's Encrypt проверяет его по HTTP.")
    ips = []
    for dom in s.domains:
        if dom.startswith("*."):
            continue
        try:
            ips.append(f"{dom} → {socket.gethostbyname(dom)}")
        except OSError:
            ips.append(f"{dom} → " + st("не резолвится!", C.bad))
    if not confirm(term, ["Let's Encrypt проверит, что домен ведёт на ЭТОТ сервер:", ""] + ips + ["",
                    "Если IP не совпадает с адресом VPS — сертификат не выпустится. Продолжить?"],
                   "Выпуск сертификата", yes="Выпустить", no="Отмена", default_yes=True):
        return ("info", "Отменено.")
    st_ = _load_state()
    email = prompt_text(term, "Выпуск сертификата", "E-mail для уведомлений Let's Encrypt (пусто — без e-mail)",
                        st_.get("email", ""), lambda v: None if (not v or "@" in v) else "Похоже, это не e-mail.",
                        allow_empty=True, hint="Туда придут предупреждения, если автопродление сломается.")
    if email is None:
        return ("info", "Отменено.")
    if email != st_.get("email", ""):
        st_["email"] = email
        core.atomic_write(_state_file(), json.dumps(st_), 0o600)
    cmd = E.certbot_command(s, email or None)
    with term.suspended(wait=True):
        print(st("Запускаю certbot…\n", C.acc))
        rc = subprocess.call(cmd)
    core.audit("certbot " + s.name, f"rc={rc}")
    if rc != 0 or not E.cert_exists(s):
        return ("err", "Сертификат не выпущен. Проверьте DNS и что порт 80 открыт в файрволе / Security Group.")
    s2 = copy.deepcopy(s)
    s2.ssl = True
    out = E.save_site(s2, start=True)
    if not out.ok:
        return show_outcome(term, out)
    return ("ok", "HTTPS включён. Продление выполняется автоматически (certbot).")


# ───────────────────────── действия над сайтом ─────────────────────────

def _site(row: Dict[str, Any]) -> Site:
    return row["site"]


from . import gitsite as _G   # noqa: E402
from . import gittui as _GT   # noqa: E402


def act_new(term: Term, row: Optional[Dict[str, Any]]):
    res = wizard(term)
    if not res:
        return ("info", "Создание отменено.")
    s, start, want_cert = res
    out = spinner(term, "Создаю сайт и проверяю конфигурацию…", lambda: E.save_site(s, start=start, creating=True))
    if not out.ok:
        return show_outcome(term, out)
    cur = E.get_site(s.name)
    try:
        from .. import firewall
        for p in [s.port] + ([443] if want_cert else []):
            if start and firewall.port_allowed(p) is False and confirm(
                    term, [f"Файрвол ufw включён, а порт {p} закрыт — сайт не будет виден снаружи.", "Открыть порт?"],
                    "Файрвол", yes=f"Открыть {p}", no="Позже", default_yes=True):
                firewall.add_rule("allow", str(p), "tcp", "")
    except Exception:  # noqa: BLE001
        pass
    status = f"Сайт «{s.name}» создан" + (" и запущен." if start else ".")
    if want_cert and not s.ssl and cur and cur.enabled:
        r = issue_cert(term, cur)
        return r
    if start and cur:
        ok, desc = E.probe(cur)
        lines = [st(f"Сайт «{s.name}» работает." if ok else f"Сайт создан, но ответ вызывает вопросы: {desc}", C.ok if ok else C.warn, bold=True),
                 "", kv("Проверка", desc, 12)]
        for u in cur.urls():
            lines.append(kv("Адрес", st(u, C.acc), 12))
        if cur.type == E.TYPE_STATIC:
            lines.append(kv("Файлы", cur.root, 12))
        message(term, "Готово", lines, "ok" if ok else "warn")
    return ("ok", status)


def act_toggle(term: Term, row):
    s = _site(row)
    if s.enabled:
        if not confirm(term, [f"Остановить сайт «{s.name}»?", "Посетители получат ответ от другого сайта или ошибку. Файлы не удаляются."],
                       "Остановка", yes="Остановить", no="Отмена"):
            return ("info", "Отменено.")
    out = spinner(term, "Применяю изменения…", lambda: E.set_enabled(s.name, not s.enabled))
    return show_outcome(term, out)


def act_reload(term: Term, row):
    s = _site(row) if row else None
    out = spinner(term, "Проверяю конфигурацию и применяю…", lambda: E.reload_site(s.name if s else ""))
    return show_outcome(term, out)


def act_edit(term: Term, row):
    s = _site(row)
    if not s.managed:
        message(term, "Это внешний конфиг", [
            "Сайт создан не мастером dummy-nginx, поэтому настройки через мастер недоступны.", "",
            "Используйте «Редактировать конфиг» (X) — изменения проверяются и откатываются при ошибке."], "warn")
        return None
    if s.custom and not confirm(term, [st("Конфиг этого сайта правили вручную.", C.warn, bold=True),
                                       "Мастер перезапишет файл по настройкам, ручные правки будут потеряны",
                                       "(копия сохранится в бэкапах и доступна через «Откат»). Продолжить?"],
                                "Ручные правки", yes="Продолжить", no="Отмена"):
        return ("info", "Отменено.")
    res = wizard(term, s)
    if not res:
        return ("info", "Изменения отменены.")
    ns, _start, want_cert = res
    ns.created = s.created
    out = spinner(term, "Применяю…", lambda: E.save_site(ns, start=s.enabled))
    if not out.ok:
        return show_outcome(term, out)
    cur = E.get_site(ns.name)
    if want_cert and cur and not cur.ssl and cur.enabled:
        return issue_cert(term, cur)
    return ("ok", "Настройки сохранены и применены.")


def act_view(term: Term, row):
    s = _site(row)
    text = core.read_text(s.file)
    lines = _highlight(text.splitlines())
    pager(term, f"Конфиг · {s.name}", lines)
    return None


def _highlight(lines: List[str]) -> List[str]:
    out = []
    for ln in lines:
        t = ln.strip()
        if t.startswith("#"):
            out.append(st(ln, C.dim))
        elif t.endswith("{") or t == "}":
            out.append(st(ln, C.acc, bold=True))
        elif t and t.split()[0] in ("listen", "server_name", "root", "proxy_pass", "return", "ssl_certificate", "ssl_certificate_key"):
            first, _, rest = t.partition(" ")
            indent = ln[:len(ln) - len(ln.lstrip())]
            out.append(indent + st(first, C.blue, bold=True) + " " + st(rest, C.white))
        else:
            out.append(ln)
    return out


def act_raw_edit(term: Term, row):
    s = _site(row)
    original = core.read_text(s.file)
    work = original
    while True:
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False, encoding="utf-8", prefix="dnx-edit-") as tf:
            tf.write(work)
            tmp = tf.name
        try:
            with term.suspended(wait=False):
                subprocess.call(core.pick_editor() + [tmp])
            new = core.read_text(tmp)
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        if new == original:
            return ("info", "Изменений нет.")
        out = spinner(term, "Проверяю конфигурацию…", lambda: E.write_raw(s.name, new))
        if out.ok:
            return ("ok", "Конфиг сохранён и применён." if s.enabled else out.message)
        r = menu(term, "Конфиг не прошёл проверку", [
            ("e", "Исправить", "вернуться в редактор с вашими правками"),
            ("d", "Отбросить правки", "оставить как было")],
            subtitle=[st(out.message, C.bad, bold=True)] + [""] + out.detail.splitlines()[:10], width=96)
        if r == "e":
            work = new
            continue
        return ("info", "Правки отброшены — конфиг остался прежним.")


def act_logs(term: Term, row):
    s = _site(row)
    acc, err = s.log_paths()
    if not s.managed:
        acc = err = ""
        txt = core.read_text(s.file)
        import re
        ma = re.search(r"^\s*access_log\s+(/[^\s;]+)", txt, re.M)
        me = re.search(r"^\s*error_log\s+(/[^\s;]+)", txt, re.M)
        base = E.cfg()["log_dir"]
        acc = ma.group(1) if ma else f"{base}/access.log"
        err = me.group(1) if me else f"{base}/error.log"
    r = menu(term, f"Журналы · {s.name}", [("a", "Журнал доступа", acc), ("e", "Журнал ошибок", err)], width=90)
    if not r:
        return None
    path = acc if r == "a" else err

    def follow() -> None:
        with term.suspended(wait=False):
            print(st(f"Слежу за {path}  (Ctrl+C — вернуться)\n", C.acc))
            try:
                subprocess.call(["tail", "-n", "40", "-F", core.P(path)])
            except KeyboardInterrupt:
                pass
        return None

    lines = tail_lines(core.P(path))
    if not lines:
        lines = [st("Журнал пока пуст или файл не найден: " + path, C.dim)]
    pager(term, os.path.basename(path), lines, extra={"f": ("следить онлайн", lambda: (follow(), None)[1])}, start_bottom=True)
    return None


def act_probe(term: Term, row):
    s = _site(row)
    if not s.enabled:
        return ("warn", "Сайт остановлен — проверять нечего.")
    ok, desc = spinner(term, "Стучусь на сайт…", lambda: E.probe(s))
    return ("ok" if ok else "err", desc)


def act_delete(term: Term, row):
    s = _site(row)
    if not confirm(term, [st(f"Удалить сайт «{s.name}» из nginx?", C.bad, bold=True),
                          "Конфиг будет остановлен и убран, но его копия сохранится в бэкапах.",
                          "Файлы сайта и журналы НЕ удаляются."], "Удаление", danger=True, yes="Удалить", no="Отмена"):
        return ("info", "Отменено.")
    typed = prompt_text(term, "Подтверждение", f"Для подтверждения введите имя сайта: {s.name}", "",
                        lambda v: None if v == s.name else "Имя не совпадает.", allow_empty=True)
    if typed != s.name:
        return ("info", "Отменено.")
    out = spinner(term, "Удаляю…", lambda: E.delete_site(s.name))
    if out.ok and out.detail:
        message(term, "Сайт удалён", [out.message, "", out.detail], "ok")
    return show_outcome(term, out) if not out.ok else ("ok", out.message)


def act_backups(term: Term, row):
    s = _site(row)
    bks = E.list_backups(s.name)
    if not bks:
        return ("info", "Копий конфига пока нет — они создаются автоматически при каждом изменении.")
    items = [(str(i), os.path.basename(b), time.strftime("%d.%m.%Y %H:%M", time.localtime(os.path.getmtime(b))))
             for i, b in enumerate(bks[:12])]
    r = menu(term, f"Откат · {s.name}", items, subtitle=[st("Выберите копию — покажу её и предложу вернуть.", C.dim)], width=90, keys=False)
    if r is None:
        return None
    path = bks[int(r)]
    pager(term, "Копия " + os.path.basename(path), _highlight(core.read_text(path).splitlines()))
    if confirm(term, [f"Вернуть конфиг «{s.name}» к этой копии?", "Текущая версия тоже сохранится в бэкапах."],
               "Откат", yes="Вернуть", no="Не надо"):
        out = spinner(term, "Откатываю…", lambda: E.restore_backup(s.name, path))
        return show_outcome(term, out)
    return None


def act_https(term: Term, row):
    s = _site(row)
    if not s.managed:
        return ("warn", "Для внешнего конфига HTTPS настраивается вручную (certbot --nginx).")
    if s.ssl and E.cert_exists(s):
        return ("info", "HTTPS уже включён. Сертификат: " + (E.cert_expiry(s) or "?"))
    return issue_cert(term, s)


def act_service(term: Term, row):
    t = E.nginx_active()
    r = menu(term, "Служба nginx", [
        ("t", "Проверить конфигурацию", "nginx -t"),
        ("r", "Применить (reload)", "мягко, без обрыва соединений"),
        ("R", "Перезапустить полностью", "кратко прервёт соединения"),
        ("s", "Остановить" if t else "Запустить", "остановит ВСЕ сайты" if t else "поднимет nginx"),
    ], subtitle=[kv("Состояние", (st("работает", C.ok) if t else st("остановлен", C.bad)), 12), ""], keys=False)
    if r is None:
        return None
    if r == "t":
        res = E.nginx_test()
        message(term, "nginx -t", (res.text or "…").splitlines()[:14], "ok" if res.ok else "err")
        return ("ok" if res.ok else "err", "Конфигурация в порядке." if res.ok else "Есть ошибки.")
    if r == "r":
        res = spinner(term, "Reload…", lambda: E.nginx_service("reload"))
    elif r == "R":
        if not confirm(term, ["Полный перезапуск nginx кратко оборвёт активные соединения. Продолжить?"]):
            return None
        res = spinner(term, "Restart…", lambda: E.nginx_service("restart"))
    else:
        if t and not confirm(term, [st("Остановить nginx?", C.bad, bold=True), "ВСЕ сайты на сервере перестанут отвечать."],
                             danger=True, yes="Остановить", no="Отмена"):
            return None
        res = spinner(term, "Работаю…", lambda: E.nginx_service("stop" if t else "start"))
    if res.ok:
        return ("ok", "Готово.")
    message(term, "Ошибка", res.text.splitlines()[:14], "err")
    return ("err", "Не получилось.")


def act_ports(term: Term, row):
    ls = E.listeners()
    sites = E.list_sites()
    lines = []
    lines.append(st("Порты, которые заняты или используются конфигами сайтов", C.text, bold=True))
    lines.append("")
    rows = []
    for l in sorted(ls, key=lambda x: x.port):
        if not l.proto.startswith("tcp"):
            continue
        users = [s.name for s in sites if l.port in (s.ports_seen or [s.port]) or s.upstream_port == l.port]
        scope = st("публичный", C.warn) if l.public else st("локальный", C.ok)
        rows.append(f"{st(str(l.port).rjust(6), C.acc, bold=True)}  {ui.pad(scope, 10)}  {ui.pad(l.process or '—', 16)}  {st(', '.join(users) or '', C.dim)}")
    lines += rows or ["Нет данных (ss не вернул портов)."]
    try:
        lines += ["", kv("Свободный порт", st(str(E.free_port()), C.ok, bold=True) + st("  — можно отдать новому приложению", C.dim), 16)]
    except RuntimeError:
        pass
    lines += ["", st("Напоминание: публичная доступность зависит ещё и от Security Groups Yandex Cloud и файрвола.", C.dim)]
    pager(term, "Карта портов", lines)
    return None


def act_open_menu(term: Term, row):
    s = _site(row)
    items = [
        ("s", "Остановить" if s.enabled else "Запустить", "включает/выключает сайт в nginx"),
        ("r", "Применить (reload)", "проверка + мягкая перезагрузка"),
        ("u", "Обновить из GitHub", "подтянуть новые файлы сайта (Обновить / Принудительно / Отменить)"),
        ("e", "Настройки…", "мастер: домены, порт, папка/приложение"),
        ("c", "Показать конфиг", "только просмотр"),
        ("x", "Редактировать конфиг", "в редакторе, с проверкой и откатом"),
        ("l", "Журналы", "доступа и ошибок, можно следить онлайн"),
        ("t", "Проверить ответ", "стучимся на сайт и смотрим код"),
        ("h", "HTTPS", "сертификат Let's Encrypt"),
        ("b", "Откат конфига", "вернуться к прошлой версии"),
        ("d", "Удалить", "убрать сайт из nginx"),
    ]
    sub = [kv("Сайт", st(s.name, C.white, bold=True) + "  " + dot("active" if s.enabled else "inactive") + " " + s.state, 8)]
    if ui.is_compact():
        sub += [kv("Адрес", st(s.urls()[0], C.acc), 8), kv("Порт", ",".join(map(str, s.ports_seen or [s.port])), 8),
                kv("Цель", site_target(s), 8)]
    sub.append("")
    r = menu(term, "Действия", items, subtitle=sub, width=76)
    fn = {"u": _GT.act_update, "s": act_toggle, "r": act_reload, "e": act_edit, "c": act_view, "x": act_raw_edit, "l": act_logs,
          "t": act_probe, "h": act_https, "b": act_backups, "d": act_delete}.get(r or "")
    return fn(term, row) if fn else None


# ───────────────────────── главный экран ─────────────────────────

class _Cache:
    version = ""


def _load_rows() -> List[Dict[str, Any]]:
    rows = []
    for s in E.list_sites():
        rows.append({"id": s.name, "site": s})
    return rows


def _info() -> List[str]:
    if not _Cache.version:
        _Cache.version = E.nginx_version() or "?"
    active = E.nginx_active()
    t = E.nginx_test()
    sites = E.list_sites()
    run_n = sum(1 for s in sites if s.enabled)
    a = (st(G["dot"], C.ok) + " " + st("работает", C.ok, bold=True)) if active else (st(G["ring"], C.bad) + " " + st("остановлен", C.bad, bold=True))
    c = (st(G["ok"], C.ok) + " " + st("конфиг OK", C.ok)) if t.ok else (st(G["bad"], C.bad) + " " + st("ошибка в конфиге! (G → подробности)", C.bad, bold=True))
    if ui.is_compact():
        short = (st(G["dot"], C.ok) if active else st(G["ring"], C.bad)) + " nginx " + (st(G["ok"], C.ok) if t.ok else st(G["bad"] + " ошибка в конфиге!", C.bad, bold=True))
        return [" " + short + st(f"  {run_n}/{len(sites)} сайтов", C.dim)]
    line = (" " + st("nginx " + _Cache.version, C.acc, bold=True) + "  " + a + "   " + c + "   " +
            st(f"сайтов: {len(sites)}, запущено: {run_n}", C.dim))
    return [line, ""]


def _card(row: Dict[str, Any]):
    s: Site = row["site"]
    t1 = f"{G['dot'] if s.enabled else G['ring']} {s.name}  {s.state}"
    ports = ",".join(map(str, s.ports_seen or [s.port])) + ("+443" if s.ssl and s.managed else "")
    t2 = f"{' '.join(s.domains) or '—'} · порт {ports} · {site_target(s)}"
    return t1, t2, (C.ok if s.enabled else C.dim)


def _detail(row: Dict[str, Any]) -> List[str]:
    s: Site = row["site"]
    lines = []
    head = st(s.name, C.white, bold=True) + "  " + dot("active" if s.enabled else "inactive") + " " + \
        (st(s.state, C.ok) if s.enabled else st(s.state, C.dim))
    if s.managed:
        head += "  " + st("[создан мастером" + (", правился вручную" if s.custom else "") + "]", C.faint)
    else:
        head += "  " + st("[внешний конфиг]", C.faint)
    lines.append(head)
    lines.append(kv("Адреса", "   ".join(st(u, C.acc) for u in s.urls()), 12))
    lines.append(kv("Порт", ", ".join(str(p) for p in (s.ports_seen or [s.port])) + ("  + 443 (HTTPS)" if s.ssl and s.managed else ""), 12))
    if s.type == E.TYPE_STATIC or (not s.managed and s.root):
        lines.append(kv("Папка", s.root, 12))
    if s.type == E.TYPE_PROXY or (not s.managed and s.upstream_port):
        own = E.port_owner(s.upstream_port)
        lines.append(kv("Приложение", f"127.0.0.1:{s.upstream_port}  " +
                        (st("слушает: " + (own.process or "да"), C.ok) if own else st("порт свободен — приложение не запущено?", C.warn)), 12))
    if s.type == E.TYPE_REDIRECT:
        lines.append(kv("Редирект", f"{s.redirect_code} → {s.redirect_to}", 12))
    if s.ssl and s.managed:
        lines.append(kv("Сертификат", E.cert_expiry(s) or "не найден", 12))
    g = _G.describe(s.name) if s.managed else None
    if g:
        lines.append(kv("GitHub", f"{g['repo']} · {g['branch']} · {g['deployed'] or 'не выложено'}  (U — обновить)", 12))
    lines.append(kv("Конфиг", s.file, 12))
    return lines


def run(term: Term) -> None:
    if not E.nginx_bin():
        message(term, "nginx не найден", [
            "На этом сервере не установлен nginx.", "",
            st("Установка:", C.text, bold=True), "  sudo apt update && sudo apt install nginx"], "err")
        return
    cols = [
        Col("", lambda r: G["dot"] if r["site"].enabled else G["ring"], 2, color=state_color),
        Col("Состояние", lambda r: r["site"].state, 11, color=state_color),
        Col("Сайт", lambda r: r["site"].name, 0, min=10),
        Col("Домены", lambda r: " ".join(r["site"].domains) or "—", 0, min=12),
        Col("Порт", lambda r: ",".join(map(str, (r["site"].ports_seen or [r["site"].port]))) + ("+443" if r["site"].ssl and r["site"].managed else ""), 9),
        Col("Тип", lambda r: type_label(r["site"]), 20, color=lambda r: C.acc if r["site"].managed else C.dim),
        Col("Цель", lambda r: site_target(r["site"]), 0, min=10, color=lambda r: C.dim),
    ]
    acts = [
        Act("n", "Новый сайт", act_new, needs_row=False),
        Act("u", "Обновить из GitHub", _GT.act_update),
        Act("i", "Сайт из GitHub", _GT.act_new_from_git, needs_row=False),
        Act("s", "Старт/Стоп", act_toggle),
        Act("r", "Reload", act_reload, needs_row=False),
        Act("e", "Настройки", act_edit),
        Act("c", "Конфиг", act_view),
        Act("x", "Править", act_raw_edit),
        Act("l", "Логи", act_logs),
        Act("t", "Тест", act_probe, hint=False),
        Act("h", "HTTPS", act_https, hint=False),
        Act("b", "Откат", act_backups, hint=False),
        Act("d", "Удалить", act_delete),
        Act("p", "Порты", act_ports, needs_row=False),
        Act("g", "nginx", act_service, needs_row=False),
    ]
    with term.section("dummy-nginx"):
        list_view(term, "Сайты", cols, _load_rows, acts, detail=_detail, info=_info, refresh=4.0,
                  empty="Сайтов пока нет. Нажмите N — мастер создаст первый за минуту.", on_enter=act_open_menu,
                  sel_hint="меню", card=_card)
