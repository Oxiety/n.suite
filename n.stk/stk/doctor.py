"""Комплексная проверка сервера (замена vps-check из STK 1)."""
from __future__ import annotations

import time
import urllib.request
from typing import List, Tuple

from . import core, sysinfo as S
from nui import term as ui
from .core import run
from nui.term import C, G, Term, pager, spinner, st

Check = Tuple[str, str, str]  # (level ok|warn|fail|info, title, detail)


def _http(url: str) -> Tuple[bool, str]:
    t0 = time.time()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "stk-doctor"})
        with urllib.request.urlopen(req, timeout=4) as r:
            return True, f"HTTP {r.status} за {int((time.time() - t0) * 1000)} мс"
    except urllib.error.HTTPError as e:
        return e.code < 500, f"HTTP {e.code}"
    except Exception as e:  # noqa: BLE001
        return False, str(getattr(e, "reason", e))


def run_checks() -> List[Check]:
    cfg = core.load_config()
    res: List[Check] = []
    # ресурсы
    for d in S.disks():
        lim = cfg["disk_warn_percent"] / 100
        lvl = "fail" if d.frac >= .95 else "warn" if d.frac >= lim else "ok"
        res.append((lvl, f"Диск {d.mount}", f"занято {d.frac * 100:.0f}% ({core.human_size(d.used)} из {core.human_size(d.total)})"))
    m = S.memory()
    if m.total:
        free = m.avail / m.total
        res.append(("fail" if free < .05 else "warn" if free < .12 else "ok", "Оперативная память", f"доступно {free * 100:.0f}% ({core.human_size(m.avail)})"))
    ld = S.loadavg()[0]
    n = S.cpu_count()
    res.append(("warn" if ld > n * 1.5 else "ok", "Нагрузка CPU", f"load {ld:.2f} на {n} ядр."))
    # службы
    states = S.service_states(list(cfg["services"]))
    for name, s in states.items():
        if s == "active":
            res.append(("ok", f"Служба {name}", "работает"))
        elif s == "failed":
            res.append(("fail", f"Служба {name}", "УПАЛА (failed)"))
        elif s == "not-found":
            res.append(("info", f"Служба {name}", "не установлена — пропускаю"))
        else:
            res.append(("warn", f"Служба {name}", f"не активна ({s})"))
    fu = S.failed_units()
    res.append(("fail" if fu else "ok", "Упавшие службы systemd", ", ".join(fu) if fu else "нет"))
    # nginx
    try:
        from .nginx import engine as E
        if E.nginx_bin():
            t = E.nginx_test()
            res.append(("ok" if t.ok else "fail", "Конфигурация nginx", "nginx -t: OK" if t.ok else (t.text.splitlines() or ["ошибка"])[0]))
            ls = E.listeners()
            for s in E.list_sites():
                if s.enabled and s.type == E.TYPE_PROXY and s.upstream_port and not E.port_owner(s.upstream_port, ls):
                    res.append(("warn", f"Сайт {s.name}", f"приложение на порту {s.upstream_port} не отвечает"))
                if s.ssl and s.managed:
                    ex = E.cert_expiry(s)
                    if ex and "осталось" in ex:
                        days = int(ex.split("осталось")[1].split()[0])
                        res.append(("fail" if days < 5 else "warn" if days < 14 else "ok", f"Сертификат {s.name}", ex))
    except Exception as exc:  # noqa: BLE001
        res.append(("warn", "dummy-nginx", f"не удалось проверить: {exc}"))
    try:
        from . import firewall
        if firewall.available():
            fs = firewall.status()
            if fs["active"]:
                res.append(("ok", "Файрвол ufw", f"включён, правил: {len(fs['rules'])}"))
            elif fs["active"] is False:
                res.append(("warn", "Файрвол ufw", "установлен, но выключен"))
    except Exception:  # noqa: BLE001
        pass
    # программы набора n.suite
    try:
        from . import suiteview
        res.extend(suiteview.checks())
    except Exception:  # noqa: BLE001
        pass
    # http
    for hc in cfg.get("health_checks", []):
        ok, desc = _http(hc["url"])
        res.append(("ok" if ok else "warn", hc["name"], f"{hc['url']} → {desc}"))
    # система
    res.append(("warn" if S.reboot_required() else "ok", "Перезагрузка", "требуется после обновлений" if S.reboot_required() else "не требуется"))
    ts = run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"], timeout=5).out.strip()
    if ts:
        res.append(("ok" if ts == "yes" else "warn", "Синхронизация времени", "включена" if ts == "yes" else "не синхронизировано"))
    sim = run(["apt-get", "-s", "upgrade"], timeout=60)
    cnt = sum(1 for ln in sim.out.splitlines() if ln.startswith("Inst "))
    if sim.ok:
        res.append(("warn" if cnt > 20 else "ok" if cnt == 0 else "info", "Обновления Ubuntu", f"доступно пакетов: {cnt}" if cnt else "всё свежее"))
    # бэкапы
    try:
        from . import backups
        arch = backups.list_archives()
        for pn in backups.profiles():
            mine = [a for a in arch if a["profile"] == pn]
            if not mine:
                res.append(("warn", f"Резервные копии «{pn}»", "ни одной копии"))
            else:
                age = (time.time() - mine[0]["mtime"]) / 86400
                res.append(("warn" if age > 7 else "ok", f"Резервные копии «{pn}»", f"последняя {age:.0f} дн. назад"))
    except Exception:  # noqa: BLE001
        pass
    return res


ICON = {"ok": (G["ok"], C.ok), "warn": (G["warn"], C.warn), "fail": (G["bad"], C.bad), "info": (G["info"], C.dim)}


def format_checks(res: List[Check]) -> List[str]:
    nf = sum(1 for r in res if r[0] == "fail")
    nw = sum(1 for r in res if r[0] == "warn")
    head = (st("Всё хорошо" if not nf and not nw else f"Проблем: {nf}, предупреждений: {nw}",
               C.ok if not nf and not nw else C.bad if nf else C.warn, bold=True))
    lines = [head, ""]
    for lvl, title, detail in res:
        ic, col = ICON[lvl]
        lines.append(st(ic, col, bold=True) + " " + st(title.ljust(30), C.text, bold=lvl != "ok") + " " + st(detail, C.dim if lvl in ("ok", "info") else col))
    return lines


def run_view(term: Term) -> None:
    res = spinner(term, "Проверяю сервер…", run_checks)
    pager(term, "Диагностика", format_checks(res))


def plain() -> int:
    res = run_checks()
    for ln in format_checks(res):
        print(ln)
    return 1 if any(r[0] == "fail" for r in res) else 0
