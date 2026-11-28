"""Панель состояния: красивый дашборд (разовый вывод и live-режим)."""
from __future__ import annotations

import time
from collections import deque
from typing import Deque, List, Optional

from . import core, sysinfo as S
from nui import term as ui
from nui.term import C, G, box, dot, gauge, hjoin, kv, pad, spark, st, vlen


class Snapshot:
    """Собирает данные; хранит историю для спарклайнов."""

    def __init__(self) -> None:
        self.cpu = S.CpuSampler()
        self.cpu_hist: Deque[float] = deque(maxlen=40)
        self.rx_hist: Deque[float] = deque(maxlen=40)
        self.tx_hist: Deque[float] = deque(maxlen=40)
        self._net = S.net_bytes()
        self._t = time.time()
        self.rx_rate = self.tx_rate = 0.0
        self.cpu_now = 0.0
        self._slow_t = 0.0
        self.services: dict = {}
        self.sites = (0, 0)
        self.docker = None
        self.failed: List[str] = []
        self.ips: List[str] = []

    def update(self) -> None:
        self.cpu_now = self.cpu.percent()
        self.cpu_hist.append(self.cpu_now)
        now = time.time()
        rx, tx = S.net_bytes()
        dt = max(now - self._t, 0.001)
        self.rx_rate, self.tx_rate = max(rx - self._net[0], 0) / dt, max(tx - self._net[1], 0) / dt
        self._net, self._t = (rx, tx), now
        self.rx_hist.append(self.rx_rate)
        self.tx_hist.append(self.tx_rate)
        if now - self._slow_t > 6 or not self.services:
            self._slow_t = now
            cfg = core.load_config()
            self.services = S.service_states(list(cfg["services"]))
            self.failed = S.failed_units()
            self.docker = S.docker_counts()
            self.ips = S.local_ips()
            try:
                from .nginx import engine as E
                sites = E.list_sites() if E.nginx_bin() else []
                self.sites = (sum(1 for s in sites if s.enabled), len(sites))
            except Exception:
                self.sites = (0, 0)


def _rate(b: float) -> str:
    return core.human_size(b) + "/с"


def render(snap: Snapshot, width: int, height: int = 0) -> List[str]:
    comp = ui.is_compact(width)
    two = width >= 108 and not comp
    col_w = (width - 1) // 2 if two else width
    mem = S.memory()
    ld = S.loadavg()
    nproc = S.cpu_count()
    inner = col_w - 4
    gw = max(inner - (13 if comp else 34), 8)

    sysl = [
        kv("Хост", st(S.hostname(), C.white, bold=True), 11),
        kv("Система", S.os_name(), 11),
        kv("Ядро", S.kernel(), 11),
        kv("Аптайм", core.human_duration(S.uptime_seconds()), 11),
        kv("IP", "  ".join(snap.ips) or "—", 11),
        kv("Нагрузка", f"{ld[0]:.2f}  {ld[1]:.2f}  {ld[2]:.2f}   " + st(f"({nproc} ядер)", C.dim), 11),
    ]
    if comp:
        sysl = [sysl[0], sysl[3], sysl[5]]
    if S.reboot_required():
        sysl.append(st(f"{G['warn']} Нужна перезагрузка после обновлений", C.warn, bold=True))

    def meter(label: str, frac: float, text: str) -> str:
        pct = f"{frac * 100:4.0f}%"
        col = C.bad if frac >= .92 else C.warn if frac >= .8 else C.text
        return st(pad(label, 5 if comp else 6), C.dim) + gauge(frac, gw) + " " + st(pct, col, bold=True) + ("" if comp else " " + st(text, C.dim))

    cpu_line = meter("CPU", snap.cpu_now / 100, "")
    ram_txt = f"{core.human_size(mem.used)} / {core.human_size(mem.total)}"
    res = [cpu_line]
    if not comp:
        res.append("      " + spark(list(snap.cpu_hist), gw, 100) + st("  нагрузка CPU", C.faint))
    res.append(meter("RAM", mem.used / mem.total if mem.total else 0, ram_txt))
    if comp:
        res.append(st("      " + ram_txt, C.dim))
    if mem.swap_total:
        res.append(meter("SWAP", mem.swap_used / mem.swap_total, f"{core.human_size(mem.swap_used)} / {core.human_size(mem.swap_total)}"))
    res.append(st(pad("СЕТЬ", 6), C.dim) + st(G["down"], C.ok) + " " + pad(_rate(snap.rx_rate), 11) + st(G["up"], C.acc) + " " + _rate(snap.tx_rate))

    dl = []
    for d in S.disks():
        frac = d.frac
        col = C.bad if frac >= .92 else C.warn if frac >= core.load_config()["disk_warn_percent"] / 100 else C.text
        mw = 8 if comp else 12
        dl.append(st(pad(d.mount, mw), C.acc, bold=True) + gauge(frac, max(gw - (0 if comp else 6), 8)) + " " + st(f"{frac * 100:3.0f}%", col, bold=True))
        dl.append(st(pad("", mw) + f"{core.human_size(d.used)} из {core.human_size(d.total)}" + ("" if comp else f" · {d.fstype}"), C.dim))
    if not dl:
        dl = [st("Диски не найдены", C.dim)]

    sv = []
    for name, state in snap.services.items():
        label = {"active": "работает", "inactive": "остановлена", "failed": "ОШИБКА", "not-found": "не установлена", "unknown": "неизвестно"}.get(state, state)
        col = C.ok if state == "active" else C.bad if state == "failed" else C.dim
        sv.append(dot(state) + " " + pad(name, 12) + st(label, col, bold=state == "failed"))
    if snap.failed:
        sv.append(st(f"{G['warn']} Упавшие службы: " + ", ".join(snap.failed[:4]), C.bad))
    ex = [kv("Сайты nginx", f"{snap.sites[0]} запущено из {snap.sites[1]}", 13)]
    if snap.docker:
        ex.append(kv("Docker", f"{snap.docker[0]} из {snap.docker[1]} контейнеров работает", 13))
    tp = [] if comp else S.top_processes(3)
    if tp:
        ex.append(kv("Топ по RAM", ", ".join(f"{n} {m:.0f}%" for n, _c, m in tp), 13))

    if two:
        h1 = max(len(sysl), len(dl)) + 2
        h2 = max(len(res), len(sv) + 1 + len(ex)) + 2
        row1 = hjoin(box(sysl, col_w, "Система", h1), box(dl, col_w, "Диски", h1), col_w, 1)
        row2 = hjoin(box(res, col_w, "Ресурсы", h2), box(sv + [""] + ex, col_w, "Службы и сайты", h2), col_w, 1)
        return row1 + row2
    return (box(sysl, width, "Система") + box(res, width, "Ресурсы") + box(dl, width, "Диски") +
            box(sv + [""] + ex, width, "Службы и сайты"))


def live(term: "ui.Term") -> None:
    snap = Snapshot()
    snap.update()
    time.sleep(0.4)
    top = 0
    with term.section("Панель состояния"):
        while True:
            snap.update()
            w, h = term.size()
            if ui.too_small(term):
                ui.draw_too_small(term)
            else:
                lines = render(snap, w)
                top = max(0, min(top, max(len(lines) - (h - 4), 0)))
                hints = [("↑↓", "прокрутка"), ("Esc", "назад")] if len(lines) > h - 4 else [("Esc", "назад")]
                term.render(ui.frame(term, lines[top:], hints))
            k = term.key(timeout=1.0)
            if k in ("esc", "q") or ui.hk(k) == "q":
                return
            if k == "up":
                top -= 1
            elif k == "down":
                top += 1
            elif k == "pgup":
                top -= 8
            elif k == "pgdn":
                top += 8


def once(width: Optional[int] = None) -> None:
    import shutil
    w = width or min(shutil.get_terminal_size((120, 30)).columns, 132)
    snap = Snapshot()
    snap.update()
    time.sleep(0.35)
    snap.update()
    print()
    for ln in ui.logo_lines(w):
        print(ln)
    print()
    for ln in render(snap, w):
        print(ln)
    print()
