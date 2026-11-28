"""Порты и сетевые сокеты, диски и проекты."""
from __future__ import annotations

import os
from typing import Any, Dict, List

from . import core
from nui import term as ui
from .core import run
from .nginx import engine as E
from nui.term import Act, C, Col, Term, list_view, pager, st

REMINDER = ("Публичная доступность также зависит от Security Groups Yandex Cloud и файрвола. "
            "Не открывай внутренние порты приложений (например, 3000/8080) наружу без причины.")


def rows() -> List[Dict[str, Any]]:
    out = []
    sites = E.list_sites() if E.nginx_bin() else []
    for l in sorted(E.listeners(), key=lambda x: (x.port, x.proto)):
        users = [s.name for s in sites if l.port in (s.ports_seen or [s.port]) or s.upstream_port == l.port]
        out.append({"id": f"{l.proto}{l.addr}{l.port}", "proto": l.proto.upper(), "port": l.port, "addr": l.addr,
                    "scope": "публичный" if l.public else "локальный", "proc": l.process or "—",
                    "pid": l.pid or "", "sites": ", ".join(users), "public": l.public})
    return out


def run_view(term: Term) -> None:
    cols = [
        Col("Порт", "port", 7, "r", color=lambda r: C.acc),
        Col("Протокол", "proto", 9),
        Col("Доступ", "scope", 11, color=lambda r: C.warn if r["public"] else C.ok),
        Col("Адрес", "addr", 18, color=lambda r: C.dim),
        Col("Процесс", "proc", 18),
        Col("PID", "pid", 8, "r", color=lambda r: C.dim),
        Col("Сайты nginx", "sites", 0, color=lambda r: C.acc),
    ]

    def info() -> List[str]:
        return [" " + st("Публичный", C.warn, bold=True) + st(" — слушает на всех интерфейсах, виден из интернета (если открыт файрвол). ", C.dim) +
                st("Локальный", C.ok, bold=True) + st(" — только сам сервер.", C.dim), ""]

    def card(r):
        return (f"{r['port']}  {r['proto']}  {r['scope']}", f"{r['proc']}" + (f" · {r['sites']}" if r["sites"] else ""),
                C.warn if r["public"] else C.ok)

    list_view(term, "Порты", cols, rows, [], info=info, refresh=5.0, empty="ss не вернул данных.", card=card)


def plain() -> None:
    print(f"{'ПОРТ':<7}{'ПРОТ':<6}{'ДОСТУП':<12}{'ПРОЦЕСС':<18}АДРЕС")
    for r in rows():
        print(f"{r['port']:<7}{r['proto']:<6}{r['scope']:<12}{r['proc']:<18}{r['addr']}")
    print("\n" + REMINDER)


# ───── диски ─────

def disk_lines() -> List[str]:
    from . import sysinfo as S
    cfg = core.load_config()
    lines = [st("Файловые системы", C.text, bold=True), ""]
    for d in S.disks():
        frac = d.frac
        col = C.bad if frac >= .92 else C.warn if frac >= cfg["disk_warn_percent"] / 100 else C.ok
        lines.append(f"{st(d.mount.ljust(18), C.acc, bold=True)} {ui.gauge(frac, 30)} {st(f'{frac*100:3.0f}%', col, bold=True)}  "
                     f"{st(core.human_size(d.used) + ' из ' + core.human_size(d.total) + ' · ' + d.fstype + ' · ' + d.device, C.dim)}")
    lines += ["", st("Самые крупные каталоги", C.text, bold=True), ""]
    for base in (cfg["shared_dir"], cfg["projects_dir"], "/opt", "/var/www", "/var/log"):
        p = core.P(base)
        if not os.path.isdir(p):
            continue
        r = run(["du", "-xd1", "-B1", p], timeout=40)
        items = []
        for ln in r.out.splitlines():
            a = ln.split(None, 1)
            if len(a) == 2 and a[0].isdigit() and a[1] != p:
                items.append((int(a[0]), a[1]))
        items.sort(reverse=True)
        total = next((int(ln.split()[0]) for ln in r.out.splitlines() if ln.endswith(p) and ln.split()[0].isdigit()), 0)
        lines.append(st(f"{base}", C.acc, bold=True) + st(f"  всего {core.human_size(total)}", C.dim))
        for sz, path in items[:6]:
            lines.append(f"   {core.human_size(sz).rjust(10)}  {os.path.basename(path)}")
        lines.append("")
    return lines


def projects_lines() -> List[str]:
    cfg = core.load_config()
    lines = [st("Проекты", C.text, bold=True), ""]
    base = core.P(cfg["projects_dir"])
    if os.path.isdir(base):
        for root, dirs, _f in os.walk(base):
            depth = root[len(base):].count(os.sep)
            if depth >= 2:
                dirs[:] = []
                continue
            for d in sorted(dirs):
                p = os.path.join(root, d)
                try:
                    stt = os.stat(p)
                    import pwd, grp, stat as _s
                    own = f"{pwd.getpwuid(stt.st_uid).pw_name}:{grp.getgrgid(stt.st_gid).gr_name}"
                    mode = _s.filemode(stt.st_mode)
                except Exception:
                    own, mode = "?", "?"
                lines.append(f"{st(mode, C.dim)}  {own.ljust(18)} {p[len(core.ROOT):] if core.ROOT else p}")
    else:
        lines.append(st(f"{cfg['projects_dir']} не найден", C.dim))
    lines += ["", st("Приложения в /opt", C.text, bold=True), ""]
    opt = core.P("/opt")
    if os.path.isdir(opt):
        lines += ["  " + n for n in sorted(os.listdir(opt)) if os.path.isdir(os.path.join(opt, n))]
    return lines


def run_disks(term: Term) -> None:
    from nui.term import menu
    with term.section("Диски и проекты"):
        while True:
            r = menu(term, "Диски и проекты", [("d", "Диски и место", "заполнение и крупные каталоги"),
                                               ("p", "Проекты и приложения", "/srv/projects, /opt")], width=70)
            if r == "d":
                lines = ui.spinner(term, "Считаю размеры каталогов…", disk_lines)
                pager(term, "Диски", lines)
            elif r == "p":
                pager(term, "Проекты", projects_lines())
            else:
                return
