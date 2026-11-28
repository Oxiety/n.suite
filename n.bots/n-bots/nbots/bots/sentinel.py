"""Сторож — информационный бот. Только читает состояние сервера, ничем не управляет."""
from __future__ import annotations

import os
import shutil
import socket
import time
from typing import Any, Dict, List, Optional

from ..bot import Bot
from ..core import run
from ..tg import TgError, TgNetError, esc, kb

BARS = "▁▂▃▄▅▆▇█"


def bar(pct: float, width: int = 12) -> str:
    n = int(round(max(0, min(100, pct)) / 100 * width))
    return "█" * n + "░" * (width - n)


def meminfo() -> Dict[str, int]:
    d: Dict[str, int] = {}
    try:
        with open("/proc/meminfo") as fh:
            for line in fh:
                k, _, v = line.partition(":")
                d[k] = int(v.split()[0]) * 1024
    except (OSError, ValueError):
        pass
    return d


def uptime_s() -> float:
    try:
        with open("/proc/uptime") as fh:
            return float(fh.read().split()[0])
    except (OSError, ValueError):
        return 0.0


def human_dur(s: float) -> str:
    s = int(s)
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m = s // 60
    return (f"{d}д " if d else "") + (f"{h}ч " if h or d else "") + f"{m}м"


def human_size(n: float) -> str:
    for u in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if n < 1024 or u == "ТБ":
            return f"{n:.0f} {u}" if u == "Б" else f"{n:.1f} {u}"
        n /= 1024
    return str(n)


class Sentinel(Bot):
    id = "sentinel"
    title = "Сторож"
    COMMANDS = [("menu", "показать кнопки"), ("status", "сводка по серверу"), ("id", "мой Telegram ID")]
    MENU = [["📊 Сводка", "🚨 Тревоги"],
            ["💾 Диски", "🧠 Память", "🔥 Нагрузка"],
            ["⚙️ Сервисы", "🌐 Порты", "🔑 Входы"]]
    BUTTONS = {"📊 Сводка": "cmd_status", "💾 Диски": "cmd_disk", "🧠 Память": "cmd_mem", "🔥 Нагрузка": "cmd_top",
               "⚙️ Сервисы": "cmd_services", "🌐 Порты": "cmd_ports", "🔑 Входы": "cmd_logins", "🚨 Тревоги": "cmd_alerts"}
    PLACEHOLDER = "Что показать?"
    WELCOME = "Слежу за сервером и пишу сам, если что-то пошло не так. Остальное — кнопками 👇"
    tick_interval = 60

    def __init__(self, *a: Any, **k: Any) -> None:
        super().__init__(*a, **k)
        self.active: Dict[str, float] = {}      # ключ тревоги -> когда сообщали
        self.prev_failed: Optional[set] = None

    # — пороги —
    @property
    def disk_limit(self) -> int:
        return int(self.cfg.opt("disk_percent", 90))

    @property
    def mem_limit(self) -> int:
        return int(self.cfg.opt("mem_percent", 92))

    @property
    def load_limit(self) -> float:
        return float(self.cfg.opt("load_per_cpu", 2.0))

    # — сбор —
    def collect(self) -> Dict[str, Any]:
        mi = meminfo()
        total = mi.get("MemTotal", 0)
        avail = mi.get("MemAvailable", 0)
        swt, swf = mi.get("SwapTotal", 0), mi.get("SwapFree", 0)
        du = shutil.disk_usage("/")
        try:
            load = os.getloadavg()
        except OSError:
            load = (0.0, 0.0, 0.0)
        return {"mem_total": total, "mem_used": total - avail,
                "mem_pct": (total - avail) / total * 100 if total else 0,
                "swap_total": swt, "swap_used": swt - swf,
                "disk_total": du.total, "disk_used": du.used, "disk_pct": du.used / du.total * 100 if du.total else 0,
                "load": load, "cpus": os.cpu_count() or 1, "up": uptime_s()}

    def failed_units(self) -> List[str]:
        r = run(["systemctl", "--failed", "--no-legend", "--plain", "--no-pager"])
        out = []
        for line in r.out.splitlines():
            p = line.split()
            if p and p[0].endswith((".service", ".mount", ".timer", ".socket")):
                out.append(p[0])
        return out

    # — команды —
    REFRESH = kb([[("🔄 Обновить", "st:refresh")]])

    def status_text(self) -> str:
        s = self.collect()
        l1, l5, l15 = s["load"]
        lines = [f"🛡 <b>{esc(socket.gethostname())}</b> · аптайм {human_dur(s['up'])}", "",
                 f"CPU   <code>{bar(min(100, l1 / s['cpus'] * 100))}</code> load {l1:.2f} {l5:.2f} {l15:.2f} ({s['cpus']} яд.)",
                 f"RAM   <code>{bar(s['mem_pct'])}</code> {human_size(s['mem_used'])} / {human_size(s['mem_total'])} ({s['mem_pct']:.0f}%)",
                 f"Диск  <code>{bar(s['disk_pct'])}</code> {human_size(s['disk_used'])} / {human_size(s['disk_total'])} ({s['disk_pct']:.0f}%)"]
        if s["swap_total"]:
            lines.append(f"Swap  {human_size(s['swap_used'])} / {human_size(s['swap_total'])}")
        failed = self.failed_units()
        lines.append("")
        lines.append("✅ упавших сервисов нет" if not failed else "⚠️ упали: " + ", ".join(esc(f) for f in failed))
        return "\n".join(lines)

    def cmd_status(self, msg: Dict[str, Any], args: str) -> None:
        self.say(msg["chat"]["id"], self.status_text(), self.REFRESH)

    def on_callback(self, cb: Dict[str, Any]) -> None:
        if cb.get("data") == "st:refresh":
            m = cb["message"]
            try:
                self.tg.edit_message(m["chat"]["id"], m["message_id"], self.status_text(), self.REFRESH)
                self.tg.answer_callback(cb["id"], "Обновлено")
            except TgError:                       # текст не изменился — Telegram ругается, это нормально
                self.tg.answer_callback(cb["id"], "Без изменений")
            except TgNetError:
                pass
            return
        self.tg.answer_callback(cb["id"])

    def cmd_disk(self, msg: Dict[str, Any], args: str) -> None:
        r = run(["df", "-hT", "-x", "tmpfs", "-x", "devtmpfs", "-x", "squashfs", "-x", "overlay"])
        self.say(msg["chat"]["id"], "💾 <b>Диски</b>\n<pre>" + esc(r.text[:3500]) + "</pre>")

    def cmd_mem(self, msg: Dict[str, Any], args: str) -> None:
        r = run(["free", "-h"])
        self.say(msg["chat"]["id"], "🧠 <b>Память</b>\n<pre>" + esc(r.text[:3000]) + "</pre>")

    def cmd_top(self, msg: Dict[str, Any], args: str) -> None:
        r = run(["ps", "-eo", "pid,pcpu,pmem,comm", "--sort=-pcpu"])
        rows = r.out.splitlines()[:9]
        self.say(msg["chat"]["id"], "🔥 <b>Процессы по CPU</b>\n<pre>" + esc("\n".join(rows)) + "</pre>")

    def cmd_services(self, msg: Dict[str, Any], args: str) -> None:
        f = self.failed_units()
        self.say(msg["chat"]["id"], "✅ Всё работает." if not f else "⚠️ <b>Упавшие юниты:</b>\n" + "\n".join("• " + esc(x) for x in f))

    def cmd_ports(self, msg: Dict[str, Any], args: str) -> None:
        r = run(["ss", "-tulnH"])
        seen, rows = set(), []
        for line in r.out.splitlines():
            p = line.split()
            if len(p) >= 5:
                key = (p[0], p[4])
                if key not in seen:
                    seen.add(key)
                    rows.append(f"{p[0]:<4} {p[4]}")
        self.say(msg["chat"]["id"], "🌐 <b>Слушающие порты</b>\n<pre>" + esc("\n".join(rows[:40]) or "нет данных") + "</pre>")

    def cmd_logins(self, msg: Dict[str, Any], args: str) -> None:
        r = run(["last", "-n", "8", "-a", "-w"])
        rows = [x for x in r.out.splitlines() if x and not x.startswith(("wtmp", "reboot"))][:8]
        self.say(msg["chat"]["id"], "🔑 <b>Последние входы</b>\n<pre>" + esc("\n".join(rows) or "нет данных") + "</pre>")

    def cmd_alerts(self, msg: Dict[str, Any], args: str) -> None:
        act = ", ".join(self.active) or "нет"
        self.say(msg["chat"]["id"], f"🚨 <b>Тревоги</b>\n\nДиск ≥ {self.disk_limit}%\nRAM ≥ {self.mem_limit}%\n"
                                    f"Нагрузка ≥ {self.load_limit:g} на ядро\nСервисы: упавшие\n\nСейчас горят: {esc(act)}")

    # — тревоги —
    def raise_alert(self, key: str, text: str) -> None:
        now = time.time()
        if now - self.active.get(key, 0) < 6 * 3600 and key in self.active:
            return
        self.active[key] = now
        self.notify_owners("🚨 " + text)

    def clear_alert(self, key: str, text: str) -> None:
        if key in self.active:
            del self.active[key]
            self.notify_owners("✅ " + text)

    def tick(self) -> None:
        s = self.collect()
        checks = [("disk", s["disk_pct"] >= self.disk_limit, f"Диск заполнен на {s['disk_pct']:.0f}%", "Диск в норме"),
                  ("mem", s["mem_pct"] >= self.mem_limit, f"Память занята на {s['mem_pct']:.0f}%", "Память в норме"),
                  ("load", s["load"][1] / s["cpus"] >= self.load_limit,
                   f"Высокая нагрузка: {s['load'][1]:.2f} на {s['cpus']} яд.", "Нагрузка в норме")]
        for key, bad, t_bad, t_ok in checks:
            if bad:
                self.raise_alert(key, t_bad)
            else:
                self.clear_alert(key, t_ok)
        failed = set(self.failed_units())
        if self.prev_failed is not None:
            for u in sorted(failed - self.prev_failed):
                self.notify_owners(f"🚨 Сервис упал: <code>{esc(u)}</code>")
            for u in sorted(self.prev_failed - failed):
                self.notify_owners(f"✅ Сервис снова в порядке: <code>{esc(u)}</code>")
        self.prev_failed = failed
