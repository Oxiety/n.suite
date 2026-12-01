"""«Что случилось?» — одна кнопка: собрать симптомы сервера и объяснить их человеческим языком.

collect() читает систему, diagnose() — чистая функция (факты → выводы), поэтому она целиком покрыта тестами.
Ничего не меняет и не читает секреты: только нагрузка, память, диски, упавшие службы и хвост журнала nginx.
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List, NamedTuple

from . import core, sysinfo as S
from nui import term as ui
from nui.term import C, Term, pager, spinner, st
from .core import run


class Finding(NamedTuple):
    level: str        # fail | warn | info
    title: str
    why: str          # что это значит, простыми словами
    todo: str         # что делать


NGINX_LOG = "/var/log/nginx/error.log"
NGINX_KINDS = (
    ("upstream", re.compile(r"connect\(\) failed|upstream (?:prematurely|timed out)|no live upstreams", re.I),
     "сайт не достучался до приложения за ним (оно выключено, упало или слушает другой порт)",
     "посмотри «Службы» и «Порты»: работает ли приложение и на том ли порту, что в конфиге nginx"),
    ("perm", re.compile(r"Permission denied", re.I),
     "nginx не имеет права читать файлы сайта",
     "раздел «Права на папки»: откройте путь до сайта и дайте nginx (www-data) просмотр"),
    ("missing", re.compile(r"No such file or directory", re.I),
     "nginx ищет файл, которого нет (кривой путь в конфиге или сайт не выложен)",
     "проверьте путь root в конфиге сайта (раздел «Сайты»)"),
    ("emerg", re.compile(r"\[(?:emerg|crit|alert)\]", re.I),
     "nginx сообщает о серьёзной ошибке конфигурации или системы",
     "«Сайты» → проверка конфигурации, затем смотрите журнал nginx"),
    ("conns", re.compile(r"worker_connections|too many open files", re.I),
     "nginx упёрся в лимит соединений или открытых файлов",
     "это бывает при большом наплыве или утечке; перезапустите nginx и смотрите, растёт ли снова"),
)
LABELS = {"upstream": "не достучался до приложения", "perm": "нет прав на файлы", "missing": "не нашёл файл", "emerg": "серьёзная ошибка", "conns": "упёрся в лимит соединений"}
_TS = re.compile(r"^(\d{4})/(\d\d)/(\d\d) (\d\d):(\d\d):(\d\d)")


def _recent(line: str, now: float, hours: float = 1.0) -> bool:
    m = _TS.match(line)
    if not m:
        return True
    try:
        t = time.mktime(tuple(int(x) for x in m.groups()) + (0, 0, -1))
    except (ValueError, OverflowError):
        return True
    return now - t <= hours * 3600


def collect() -> Dict[str, Any]:
    now = time.time()
    f: Dict[str, Any] = {"now": now, "load1": S.loadavg()[0], "cpus": S.cpu_count(), "uptime": S.uptime_seconds()}
    m = S.memory()
    f.update(mem_total=m.total, mem_avail=m.avail, swap_total=m.swap_total, swap_used=m.swap_used)
    f["disks"] = [(d.mount, d.frac, d.used, d.total) for d in S.disks()]
    inodes = []
    for ln in run(["df", "-Pi"], timeout=8).out.splitlines()[1:]:
        p = ln.split()
        if len(p) >= 6 and p[4].endswith("%") and p[0].startswith("/dev/"):
            try:
                inodes.append((p[5], int(p[4].rstrip("%"))))
            except ValueError:
                pass
    f["inodes"] = inodes
    f["failed"] = S.failed_units()
    f["reboot_required"] = S.reboot_required()
    f["top"] = S.top_processes(3)
    o = run(["journalctl", "-k", "--since", "24 hours ago", "--no-pager", "-q", "-g", "Out of memory|oom-kill"], timeout=15)
    f["oom"] = len([l for l in o.out.splitlines() if "kill" in l.lower() or "out of memory" in l.lower()])
    errs: Dict[str, int] = {}
    total = 0
    for ln in core.read_text(core.P(NGINX_LOG)).splitlines()[-400:]:
        if not _recent(ln, now):
            continue
        total += 1
        for key, rx, _w, _t in NGINX_KINDS:
            if rx.search(ln):
                errs[key] = errs.get(key, 0) + 1
                break
    f["nginx_errors"], f["nginx_total"] = errs, total
    return f


def diagnose(f: Dict[str, Any]) -> List[Finding]:
    out: List[Finding] = []
    add = lambda *a: out.append(Finding(*a))      # noqa: E731
    for mount, frac, used, total in f.get("disks", []):
        free = total - used
        if frac >= .95:
            add("fail", f"Диск {mount} почти полон ({frac * 100:.0f}%)",
                f"Свободно всего {core.human_size(free)}. Когда место кончится, перестанут писаться журналы и базы, сайты начнут падать.",
                "«Диски и проекты» — найдите самые большие каталоги; почисти журналы и старые копии")
        elif frac >= .85:
            add("warn", f"Диск {mount} заполнен на {frac * 100:.0f}%",
                f"Свободно {core.human_size(free)}. Пока работает, но запас тает.", "загляните в «Диски и проекты», что съело место")
    for mount, pct in f.get("inodes", []):
        if pct >= 90:
            add("fail" if pct >= 97 else "warn", f"На {mount} кончаются «ячейки» файлов ({pct}%)",
                "Место на диске может быть свободно, но файлов создать уже нельзя: слишком много мелких файлов (кэш, сессии, почта).",
                "найдите папку с миллионами мелких файлов и очисти её")
    if f.get("oom"):
        top = ", ".join(f"{n} ({m:.0f}% памяти)" for n, _c, m in f.get("top", [])[:2])
        add("fail", f"Система убивала программы из-за нехватки памяти (случаев за сутки: {f['oom']})",
            "Память кончилась, и ядро само «пристрелило» самую прожорливую программу — отсюда внезапные падения." + (f" Сейчас больше всех ест: {top}." if top else ""),
            "добавьте памяти/swap или ограничь аппетит приложения; смотрите «Журналы» → ошибки")
    total, avail = f.get("mem_total", 0), f.get("mem_avail", 0)
    if total:
        free = avail / total
        if free < .05:
            add("fail", f"Память на исходе (свободно {free * 100:.0f}%)", "Ещё чуть-чуть — и система начнёт убивать программы или тормозить.",
                "перезапустите самую прожорливую службу или увеличь память/swap")
        elif free < .12:
            add("warn", f"Памяти маловато (свободно {free * 100:.0f}%)", "Работает, но запас небольшой.", "проверьте, кто ест память, в «Панели состояния»")
    if f.get("swap_total") and f["swap_used"] / f["swap_total"] > .8:
        add("warn", "Swap забит почти целиком", "Системе не хватает памяти и она уходит в медленный диск — всё тормозит.", "освободи память или добавьте её")
    load, cpus = f.get("load1", 0), max(1, f.get("cpus", 1))
    if load > cpus * 2:
        top = ", ".join(f"{n} ({c:.0f}% CPU)" for n, c, _m in sorted(f.get("top", []), key=lambda x: -x[1])[:2])
        add("fail", f"Нагрузка очень высокая ({load:.1f} при {cpus} ядрах)", "Процессор не успевает: всё работает с задержками." + (f" Заметнее всего: {top}." if top else ""),
            "найдите, что грузит (панель состояния), и перезапустите или останови это")
    elif load > cpus * 1.2:
        add("warn", f"Нагрузка повышена ({load:.1f} при {cpus} ядрах)", "Процессор загружен под завязку, но пока справляется.", "если так постоянно — смотрите, что грузит")
    if f.get("failed"):
        names = ", ".join(u.replace(".service", "") for u in f["failed"][:5])
        add("fail", f"Упавшие службы: {names}", "Эти программы запускались и аварийно остановились — то, что от них зависит, не работает.",
            "«Службы» → выберите службу → журнал (там причина) → перезапуск")
    ne = f.get("nginx_errors", {})
    for key, rx, why, todo in NGINX_KINDS:
        n = ne.get(key, 0)
        if n:
            add("fail" if key in ("upstream", "emerg") and n >= 5 else "warn", f"nginx за последний час: {LABELS[key]} (×{n})", why.capitalize() + ".", todo)
    if f.get("reboot_required"):
        add("info", "Нужна перезагрузка", "Обновления установлены, но заработают только после перезагрузки.", "перезагрузи в удобное время: sudo reboot")
    if f.get("uptime", 1e9) < 600:
        add("info", "Сервер только что перезагружался", f"Работает всего {core.human_duration(f['uptime'])}. Служебные программы могли ещё не подняться.", "подождите пару минут и проверьте снова")
    order = {"fail": 0, "warn": 1, "info": 2}
    return sorted(out, key=lambda x: order[x.level])


def verdict(fs: List[Finding]) -> str:
    nf = sum(1 for x in fs if x.level == "fail")
    nw = sum(1 for x in fs if x.level == "warn")
    if nf:
        return f"[!] Есть что чинить: серьёзных проблем {nf}" + (f", предупреждений {nw}" if nw else "")
    if nw:
        return f"[~] Работает, но есть на что обратить внимание: {nw}"
    return "[ok] Всё в порядке. Ничего страшного не нашёл."


def lines(fs: List[Finding]) -> List[str]:
    out = [st(verdict(fs), C.text, bold=True), ""]
    icon = {"fail": ("✗", C.bad), "warn": ("▲", C.warn), "info": ("•", C.acc)}
    for x in fs:
        ic, col = icon[x.level]
        out += [st(f"{ic} {x.title}", col, bold=True), "   " + x.why, st("   Что делать: ", C.dim) + x.todo, ""]
    if not fs:
        out.append("Нагрузка, память, диски, службы и журнал nginx — без замечаний.")
    return out


def run_view(term: Term) -> None:
    fs = spinner(term, "Разбираюсь, что с сервером…", lambda: diagnose(collect()))
    pager(term, "Что случилось?", lines(fs))


def plain() -> int:
    fs = diagnose(collect())
    for ln in lines(fs):
        print(ln)
    return 1 if any(x.level == "fail" for x in fs) else 0
