"""Сторож — «швейцарский нож» для сервера. Только читает состояние, ничем не управляет.

Что умеет: сводка с оценкой здоровья 1.0–5.0 ★, тревоги, уведомления о включении/выключении VPS и о новых SSH-входах,
проверка SSL-сертификатов, сети, обновлений, температуры, OOM; настройки прямо в чате (хранятся в состоянии бота).
"""
from __future__ import annotations

import datetime as dt
import os
import re
import shutil
import socket
import ssl
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..bot import Bot
from .. import deps, restart_acl
from ..core import run
from ..tg import TgError, TgNetError, esc, kb

BOOT_ID = "/proc/sys/kernel/random/boot_id"
SLOW_EVERY = 10                     # «дорогие» проверки (сеть, SSL, журнал) — раз в N минут


# — мелочи —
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


def read_first(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def stars(score: float) -> str:
    n = max(1, min(5, int(round(score))))
    return "★" * n + "·" * (5 - n)


def verdict(score: float) -> Tuple[str, str]:
    """(ярлык, живая фраза) по оценке. Ярлыки — как в ТЗ."""
    if score >= 5.0:
        return "Все отлично!", "Придраться не к чему — сервер в отличной форме."
    if score >= 4.0:
        return "Минорные сбои", "Есть мелочи, на которые стоит взглянуть, но в целом всё работает."
    if score >= 3.0:
        return "Умеренные сбои", "Есть над чем поработать — проверьте отмеченные пункты  ⚠️"
    if score >= 2.0:
        return "Серьезные сбои", "Тут всё серьёзно, лучше разобраться сейчас."
    return "VPS'у очень плохо", "Срочно нужна помощь: сервер еле дышит."


class Check:
    """Одна «галочка» в сводке: ok / warn / crit / na. penalty вычитается из оценки здоровья."""

    def __init__(self, key: str, title: str, status: str, text: str, penalty: float = 0.0) -> None:
        self.key, self.title, self.status, self.text = key, title, status, text
        self.penalty = penalty if status in ("warn", "crit") else 0.0

    @property
    def icon(self) -> str:
        return {"ok": "✅", "warn": "⚠️", "crit": "🚨"}.get(self.status, "➖")


DEFAULTS: Dict[str, Any] = {
    "notify_boot": True, "notify_shutdown": True, "notify_ssh_login": True,
    "alert_services": True, "alert_disk": True, "alert_mem": True, "alert_load": True, "alert_net": True,
    "alert_cert": True, "alert_ssh_fail": True, "alert_oom": True, "alert_reboot": False, "alert_temp": True,
    "disk": None, "mem": None, "load": None,
    "quiet": False, "quiet_idx": 0, "digest": False, "digest_hour": 9, "repeat_h": 6,
    "ssl_hosts": "", "watch": "",
}
QUIET_PRESETS = [(23, 8), (0, 7), (22, 9), (1, 6)]
REPEATS = [1, 3, 6, 12, 24]
AUTO_UNITS = ["nginx", "ssh", "sshd", "docker", "fail2ban", "n-mail", "postfix", "dovecot", "cron"]

TOGGLES = [("notify_boot", "Сообщать о включении VPS"), ("notify_shutdown", "Сообщать о выключении VPS"),
           ("notify_ssh_login", "Новые SSH-входы")]
ALERTS = [("alert_services", "Службы"), ("alert_disk", "Диск"), ("alert_mem", "Память"), ("alert_load", "Нагрузка"),
          ("alert_net", "Сеть"), ("alert_cert", "SSL"), ("alert_ssh_fail", "Подбор SSH"), ("alert_oom", "OOM"),
          ("alert_temp", "Жара"), ("alert_reboot", "Нужен ребут")]


class Sentinel(Bot):
    id = "sentinel"
    title = "Сторож"
    COMMANDS = [("menu", "показать кнопки"), ("status", "сводка и оценка ★"), ("more", "ещё полезное"),
                ("settings", "настройки Сторожа"), ("id", "мой Telegram ID")]
    MENU = [["📊 Сводка", "🚨 Тревоги"],
            ["💾 Диски", "🧠 Память", "🔥 Нагрузка"],
            ["⚙️ Сервисы", "🌐 Порты", "🔑 Входы"],
            ["🧰 Ещё", "🛠 Настройки"]]
    BUTTONS = {"📊 Сводка": "cmd_status", "💾 Диски": "cmd_disk", "🧠 Память": "cmd_mem", "🔥 Нагрузка": "cmd_top",
               "⚙️ Сервисы": "cmd_services", "🌐 Порты": "cmd_ports", "🔑 Входы": "cmd_logins", "🚨 Тревоги": "cmd_alerts",
               "🧰 Ещё": "cmd_more", "🛠 Настройки": "cmd_settings"}
    PLACEHOLDER = "Что показать?"
    tick_interval = 60

    PHRASES = {
        "welcome": ["Здравствуйте! Я Сторож: 🛡 слежу за сервером и сам напишу, если что-то пойдёт не так. "
                    "Остальное доступно кнопками внизу 👇"],
        "a.disk": ["🚨 На диске почти не осталось места: занято {pct}%. Стоит освободить место.",
                   "🚨 Диск заполняется: уже {pct}%. Лучше разобраться заранее."],
        "a.disk_ok": ["✅ С диском снова порядок: занято {pct}%.", "✅ Место на диске освободилось: занято {pct}%."],
        "a.mem": ["🚨 Память почти исчерпана: занято {pct}%. Какой-то процесс потребляет больше обычного.",
                  "🚨 Оперативная память почти закончилась ({pct}%). Подробности в разделе «Нагрузка»."],
        "a.mem_ok": ["✅ С памятью снова всё хорошо ({pct}%).", "✅ Память освободилась: {pct}%."],
        "a.load": ["🚨 Сервер сильно загружен: нагрузка {load} на {cpus} яд. Проверьте, какой процесс её создаёт.",
                   "🚨 Нагрузка высокая: {load} на {cpus} яд. Возможно, завис какой-то процесс."],
        "a.load_ok": ["✅ Нагрузка пришла в норму.", "✅ Нагрузка снизилась до нормальной."],
        "a.services": ["🚨 Остановилась служба <code>{u}</code>. Проверьте её состояние.", "🚨 Служба <code>{u}</code> не работает."],
        "a.services_ok": ["✅ Служба <code>{u}</code> снова работает.", "✅ Служба <code>{u}</code> запущена."],
        "a.net": ["🌐 Похоже, у сервера проблемы с сетью: не удалось подключиться к {hosts}.",
                  "🌐 Связь с внешней сетью потеряна (не отвечают {hosts})."],
        "a.net_ok": ["✅ Соединение с интернетом восстановлено.", "✅ Связь с внешней сетью восстановилась."],
        "a.cert": ["🔐 Требуется внимание к сертификату: {text}", "🔐 Сертификат требует внимания: {text}"],
        "a.cert_ok": ["✅ С сертификатами снова всё в порядке."],
        "a.ssh_fail": ["🛑 Похоже на подбор пароля по SSH: {n} неудачных попыток за 10 минут. Проверьте файрвол и fail2ban."],
        "a.ssh_fail_ok": ["✅ Попытки подбора по SSH прекратились."],
        "a.oom": ["🧠 Ядро завершало процессы из-за нехватки памяти ({n} раз за сутки)."],
        "a.oom_ok": ["✅ Принудительных завершений процессов из-за памяти больше нет."],
        "a.temp": ["🌡 Повышенная температура: {text}"], "a.temp_ok": ["✅ Температура вернулась в норму."],
        "a.reboot": ["🔁 Серверу нужна перезагрузка (после обновлений)."], "a.reboot_ok": ["✅ Перезагрузка больше не нужна."],
        "ssh_login": ["🔑 Вход по SSH: <b>{user}</b> с <code>{ip}</code> ({when}). Если это были не вы, проверьте доступы."],
        "boot": ["🟢 Я снова на связи: VPS загрузился в {at}, был недоступен {down}."],
        "boot_crash": ["🟠 VPS загрузился в {at}, но предыдущее выключение было внезапным. "
                       "Последний раз сервер был на связи в {seen} (недоступен {down}). Проверьте питание, провайдера и журнал."],
        "shutdown_reboot": ["🔁 VPS уходит на перезагрузку. Сообщу, когда он снова будет доступен."],
        "shutdown_off": ["VPS выключается. До связи."],
        "digest": ["☀️ Доброе утро! Вот что у {host}:"],
        "nothing": ["Пока всё спокойно ✨"],
    }

    def __init__(self, *a: Any, **k: Any) -> None:
        super().__init__(*a, **k)
        self.prefs.defaults = dict(DEFAULTS)
        self.active: Dict[str, float] = {}      # ключ тревоги -> когда сообщали
        self.prev_failed: Optional[set] = None
        self.slow: Dict[str, Check] = {}
        self.slow_ts = 0.0
        self.ticks = 0
        self.restarts: Dict[str, List[float]] = {}

    # — настройки —
    def pref(self, key: str) -> Any:
        return self.prefs.get(key)

    @property
    def disk_limit(self) -> int:
        return int(self.pref("disk") or self.cfg.opt("disk_percent", 90))

    @property
    def mem_limit(self) -> int:
        return int(self.pref("mem") or self.cfg.opt("mem_percent", 92))

    @property
    def load_limit(self) -> float:
        return float(self.pref("load") or self.cfg.opt("load_per_cpu", 2.0))

    def welcome(self) -> str:
        return self.v("welcome")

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

    def watched_units(self) -> List[str]:
        raw = str(self.pref("watch") or "")
        names = [x.strip() for x in re.split(r"[,\s]+", raw) if x.strip()]
        if names:
            return [n if "." in n else n + ".service" for n in names]
        r = run(["systemctl", "list-unit-files", "--type=service", "--no-legend", "--plain", "--no-pager"])
        have = {ln.split()[0] for ln in r.out.splitlines() if ln.split()}
        found = [u + ".service" for u in AUTO_UNITS if u + ".service" in have]
        if "ssh.service" in found and "sshd.service" in found:
            found.remove("sshd.service")
        return found

    def unit_active(self, unit: str) -> bool:
        return run(["systemctl", "is-active", "--quiet", unit]).ok

    # — проверки («галочки») —
    def chk_services(self) -> Check:
        failed = self.failed_units()
        down = [u for u in self.watched_units() if not self.unit_active(u) and u not in failed]
        bad = sorted(set(failed) | set(down))
        if not bad:
            return Check("services", "Службы", "ok", "все работают")
        shown = ", ".join(x.replace(".service", "") for x in bad[:4]) + ("…" if len(bad) > 4 else "")
        return Check("services", "Службы", "crit", "не работают: " + shown, min(1.6, 0.8 + 0.2 * (len(bad) - 1)))

    def chk_disk(self, s: Dict[str, Any]) -> Check:
        worst, where = s["disk_pct"], "/"
        for mp in self.other_mounts():
            try:
                du = shutil.disk_usage(mp)
                p = du.used / du.total * 100 if du.total else 0
            except OSError:
                continue
            if p > worst:
                worst, where = p, mp
        txt = f"{where}: {worst:.0f}% (порог {self.disk_limit}%)"
        if worst >= self.disk_limit:
            return Check("disk", "Диск", "crit", txt, 1.2)
        if worst >= self.disk_limit - 10:
            return Check("disk", "Диск", "warn", txt, 0.4)
        return Check("disk", "Диск", "ok", txt)

    @staticmethod
    def other_mounts() -> List[str]:
        out = []
        for line in read_first("/proc/mounts").splitlines():
            p = line.split()
            if len(p) > 2 and p[2] in ("ext4", "xfs", "btrfs", "ext3") and p[1] != "/" and not p[1].startswith(("/snap", "/var/lib/docker")):
                out.append(p[1])
        return out[:6]

    def chk_inodes(self) -> Check:
        try:
            st = os.statvfs("/")
            pct = (st.f_files - st.f_ffree) / st.f_files * 100 if st.f_files else 0
        except OSError:
            return Check("inodes", "Inodes", "na", "нет данных")
        txt = f"занято {pct:.0f}%"
        if pct >= 90:
            return Check("inodes", "Inodes", "crit", txt, 0.6)
        if pct >= 80:
            return Check("inodes", "Inodes", "warn", txt, 0.2)
        return Check("inodes", "Inodes", "ok", txt)

    def chk_mem(self, s: Dict[str, Any]) -> Check:
        txt = f"{s['mem_pct']:.0f}% (порог {self.mem_limit}%)"
        if s["mem_pct"] >= self.mem_limit:
            return Check("mem", "Память", "crit", txt, 0.9)
        if s["mem_pct"] >= self.mem_limit - 10:
            return Check("mem", "Память", "warn", txt, 0.3)
        return Check("mem", "Память", "ok", txt)

    def chk_swap(self, s: Dict[str, Any]) -> Check:
        if not s["swap_total"]:
            return Check("swap", "Swap", "na", "не настроен")
        pct = s["swap_used"] / s["swap_total"] * 100
        txt = f"{pct:.0f}% занято"
        return Check("swap", "Swap", "warn" if pct >= 80 else "ok", txt, 0.3)

    def chk_load(self, s: Dict[str, Any]) -> Check:
        per = s["load"][1] / s["cpus"]
        txt = f"{s['load'][1]:.2f} на {s['cpus']} яд. (порог {self.load_limit:g}/яд.)"
        if per >= self.load_limit:
            return Check("load", "Нагрузка", "crit", txt, 0.8)
        if per >= self.load_limit * 0.7:
            return Check("load", "Нагрузка", "warn", txt, 0.3)
        return Check("load", "Нагрузка", "ok", txt)

    @staticmethod
    def temperature() -> Optional[float]:
        best = None
        base = "/sys/class/thermal"
        try:
            for name in os.listdir(base):
                if name.startswith("thermal_zone"):
                    v = read_first(f"{base}/{name}/temp")
                    if v.lstrip("-").isdigit():
                        t = int(v) / 1000
                        best = t if best is None else max(best, t)
        except OSError:
            pass
        return best

    def chk_temp(self) -> Check:
        t = self.temperature()
        if t is None:
            return Check("temp", "Температура", "na", "датчиков нет")
        txt = f"{t:.0f} °C"
        if t >= 85:
            return Check("temp", "Температура", "crit", txt, 0.8)
        if t >= 75:
            return Check("temp", "Температура", "warn", txt, 0.3)
        return Check("temp", "Температура", "ok", txt)

    def chk_time(self) -> Check:
        r = run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"])
        if not r.ok or not r.out.strip():
            return Check("time", "Время", "na", "нет данных")
        ok = r.out.strip() == "yes"
        return Check("time", "Время", "ok" if ok else "warn", "синхронизировано" if ok else "не синхронизировано", 0.2)

    def chk_reboot(self) -> Check:
        need = os.path.exists("/var/run/reboot-required")
        return Check("reboot", "Перезагрузка", "warn" if need else "ok", "нужна после обновлений" if need else "не требуется", 0.2)

    def pending_updates(self) -> Tuple[Optional[int], int]:
        txt = read_first("/var/lib/update-notifier/updates-available")
        if not txt:
            return None, 0
        nums = [int(x) for x in re.findall(r"(\d+) (?:updates?|обновл)", txt)]
        sec = [int(x) for x in re.findall(r"(\d+) (?:of these updates are security|security)", txt)]
        return (nums[0] if nums else 0), (sec[0] if sec else 0)

    def chk_updates(self) -> Check:
        n, sec = self.pending_updates()
        if n is None:
            return Check("updates", "Обновления", "na", "нет данных")
        if sec:
            return Check("updates", "Обновления", "warn", f"{n} шт., из них {sec} безопасности", 0.3)
        return Check("updates", "Обновления", "ok", f"доступно {n}" if n else "всё свежее")

    def tcp_ms(self, host: str, port: int = 443, timeout: float = 2.5) -> Optional[float]:
        t0 = time.time()
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return (time.time() - t0) * 1000
        except OSError:
            return None

    def chk_net(self) -> Check:
        targets = [("1.1.1.1", 443), ("8.8.8.8", 443)]
        res = {h: self.tcp_ms(h, p) for h, p in targets}
        up = [h for h, ms in res.items() if ms is not None]
        if len(up) == len(targets):
            return Check("net", "Интернет", "ok", f"отвечает ({min(res.values()):.0f} мс)")
        if not up:
            return Check("net", "Интернет", "crit", "не отвечают " + ", ".join(res), 1.0)
        return Check("net", "Интернет", "warn", "частично: молчит " + ", ".join(h for h in res if h not in up), 0.3)

    def chk_ssl(self) -> Check:
        hosts = [h.strip() for h in re.split(r"[,\s]+", str(self.pref("ssl_hosts") or "")) if h.strip()]
        if not hosts:
            return Check("cert", "SSL", "na", "домены не заданы (🛠 см. Настройки)")
        worst, notes = 99999, []
        ctx = ssl.create_default_context()
        for h in hosts[:8]:
            try:
                with socket.create_connection((h, 443), timeout=4) as raw, ctx.wrap_socket(raw, server_hostname=h) as sk:
                    cert = sk.getpeercert()
                days = int((ssl.cert_time_to_seconds(cert["notAfter"]) - time.time()) // 86400)
                worst = min(worst, days)
                if days < 14:
                    notes.append(f"{h}: осталось {days} дн.")
            except ssl.SSLCertVerificationError as exc:
                worst = -1
                notes.append(f"{h}: {getattr(exc, 'verify_message', 'сертификат не прошёл проверку')}")
            except (OSError, ssl.SSLError, KeyError, ValueError):
                notes.append(f"{h}: не удалось проверить")
        if worst < 7 and worst != 99999:
            return Check("cert", "SSL", "crit", "; ".join(notes), 0.8)
        if notes:
            return Check("cert", "SSL", "warn", "; ".join(notes), 0.3)
        return Check("cert", "SSL", "ok", f"доменов: {len(hosts)}, ближайший истекает через {worst} дн.")

    def journal_count(self, args: List[str], pattern: str) -> Optional[int]:
        r = run(["journalctl", "-q", "--no-pager", *args], timeout=15)
        if not r.ok and not r.out:
            return None
        return len(re.findall(pattern, r.out, flags=re.I))

    def chk_ssh_fail(self) -> Check:
        n = self.journal_count(["-t", "sshd", "-S", "-10 min"], r"Failed password|Invalid user|authentication failure")
        if n is None:
            return Check("ssh_fail", "Подбор SSH", "na", "журнал недоступен")
        txt = f"{n} неудачных попыток за 10 мин"
        if n >= 100:
            return Check("ssh_fail", "Подбор SSH", "crit", txt, 0.6)
        if n >= 30:
            return Check("ssh_fail", "Подбор SSH", "warn", txt, 0.3)
        return Check("ssh_fail", "Подбор SSH", "ok", txt if n else "спокойно")

    def chk_oom(self) -> Check:
        n = self.journal_count(["-k", "-S", "-24 hours"], r"Out of memory|oom-kill|Killed process")
        if n is None:
            return Check("oom", "OOM", "na", "журнал ядра недоступен")
        return Check("oom", "OOM", "warn" if n else "ok", f"{n} раз за сутки" if n else "не было", 0.6)

    def slow_checks(self, force: bool = False) -> Dict[str, Check]:
        if force or not self.slow or time.time() - self.slow_ts >= SLOW_EVERY * 60:
            fns: List[Callable[[], Check]] = [self.chk_net, self.chk_ssl, self.chk_ssh_fail, self.chk_oom,
                                              self.chk_updates, self.chk_time]
            for fn in fns:
                try:
                    c = fn()
                    self.slow[c.key] = c
                except Exception as exc:  # noqa: BLE001
                    self.slow[fn.__name__[4:]] = Check(fn.__name__[4:], fn.__name__[4:], "na", f"ошибка проверки: {type(exc).__name__}")
            self.slow_ts = time.time()
        return self.slow

    def all_checks(self, s: Optional[Dict[str, Any]] = None, force: bool = False) -> List[Check]:
        s = s or self.collect()
        slow = self.slow_checks(force)
        fast = [self.chk_services(), self.chk_disk(s), self.chk_inodes(), self.chk_mem(s), self.chk_swap(s),
                self.chk_load(s), self.chk_temp(), self.chk_reboot()]
        order = ["net", "cert", "ssh_fail", "oom", "updates", "time"]
        return fast + [slow[k] for k in order if k in slow]

    @staticmethod
    def score(checks: List[Check]) -> float:
        return round(max(1.0, 5.0 - sum(c.penalty for c in checks)), 1)

    # — сводка —
    REFRESH = kb([[("🔄 Обновить", "st:refresh")]])

    def status_text(self) -> str:
        s = self.collect()
        checks = self.all_checks(s, force=True)
        sc = self.score(checks)
        label, phrase = verdict(sc)
        l1, l5, l15 = s["load"]
        boot = dt.datetime.now() - dt.timedelta(seconds=s["up"])
        lines = [f"🛡 <b>{esc(socket.gethostname())}</b>",
                 f"{stars(sc)}  <b>{sc:.1f}</b> / 5.0 — <b>{esc(label)}</b>", f"<i>{esc(phrase)}</i>", "",
                 f"⏱ Аптайм {human_dur(s['up'])} · загружен {boot:%d.%m %H:%M}", "",
                 f"CPU   <code>{bar(min(100, l1 / s['cpus'] * 100))}</code> {l1:.2f} · {l5:.2f} · {l15:.2f} ({s['cpus']} яд.)",
                 f"RAM   <code>{bar(s['mem_pct'])}</code> {human_size(s['mem_used'])} / {human_size(s['mem_total'])} ({s['mem_pct']:.0f}%)",
                 f"Диск  <code>{bar(s['disk_pct'])}</code> {human_size(s['disk_used'])} / {human_size(s['disk_total'])} ({s['disk_pct']:.0f}%)"]
        if s["swap_total"]:
            lines.append(f"Swap  <code>{bar(s['swap_used'] / s['swap_total'] * 100)}</code> {human_size(s['swap_used'])} / {human_size(s['swap_total'])}")
        lines.append("")
        for c in checks:
            if c.status != "na":
                lines.append(f"{c.icon} {esc(c.title)}: {esc(c.text)}")
        tops = run(["ps", "-eo", "pcpu,pmem,comm", "--sort=-pcpu", "--no-headers"]).out.splitlines()[:3]
        if tops:
            lines += ["", "🔥 Топ процессов: " + ", ".join(f"{esc(t.split(None, 2)[2])} {t.split()[0]}%" for t in tops if len(t.split(None, 2)) == 3)]
        last = self.last_logins(1)
        if last:
            lines.append("🔑 Последний вход: " + esc(last[0][:80]))
        return "\n".join(lines)

    def cmd_status(self, msg: Dict[str, Any], args: str) -> None:
        self.tg.chat_action(msg["chat"]["id"])
        self.say(msg["chat"]["id"], self.status_text(), self.REFRESH)

    # — остальные кнопки —
    def cmd_disk(self, msg: Dict[str, Any], args: str) -> None:
        r = run(["df", "-hT", "-x", "tmpfs", "-x", "devtmpfs", "-x", "squashfs", "-x", "overlay"])
        self.say(msg["chat"]["id"], "💾 <b>Диски</b>\n<pre>" + esc(r.text[:3500]) + "</pre>")

    def cmd_mem(self, msg: Dict[str, Any], args: str) -> None:
        r = run(["free", "-h"])
        self.say(msg["chat"]["id"], "🧠 <b>Память</b>\n<pre>" + esc(r.text[:3000]) + "</pre>")

    def cmd_top(self, msg: Dict[str, Any], args: str) -> None:
        cpu = run(["ps", "-eo", "pid,pcpu,pmem,comm", "--sort=-pcpu"]).out.splitlines()[:7]
        mem = run(["ps", "-eo", "pid,pcpu,pmem,comm", "--sort=-pmem"]).out.splitlines()[1:7]
        self.say(msg["chat"]["id"], "🔥 <b>Кто грузит процессор</b>\n<pre>" + esc("\n".join(cpu)) +
                 "</pre>\n🧠 <b>Кто ест память</b>\n<pre>" + esc("\n".join(mem)) + "</pre>")

    def cmd_services(self, msg: Dict[str, Any], args: str) -> None:
        c = self.chk_services()
        watched = ", ".join(u.replace(".service", "") for u in self.watched_units()) or "—"
        allowed = restart_acl.load()
        note = ("\n<i>Можно перезапустить: " + esc(", ".join(u.replace(".service", "") for u in allowed)) + "</i>") if allowed else \
               "\n<i>Кнопки «Перезапустить» включает администратор: sudo nbots sentinel allow nginx docker</i>"
        mk = self.restart_markup(allowed) if allowed else None
        if c.status == "ok":
            self.say(msg["chat"]["id"], f"✅ Все службы работают.\n<i>Слежу за: {esc(watched)}</i>" + note, mk)
        else:
            self.say(msg["chat"]["id"], f"🚨 <b>Есть проблемы:</b> {esc(c.text)}\n<i>Слежу за: {esc(watched)}</i>" + note, mk)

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

    def last_logins(self, n: int = 8) -> List[str]:
        r = run(["last", "-n", str(n + 4), "-a", "-w"])
        return [x for x in r.out.splitlines() if x and not x.startswith(("wtmp", "reboot", "btmp"))][:n]

    def cmd_logins(self, msg: Dict[str, Any], args: str) -> None:
        rows = self.last_logins(8)
        self.say(msg["chat"]["id"], "🔑 <b>Последние входы</b>\n<pre>" + esc("\n".join(rows) or "нет данных") + "</pre>")

    def cmd_alerts(self, msg: Dict[str, Any], args: str) -> None:
        on = [t for k, t in ALERTS if self.pref(k)]
        act = ", ".join(self.active) or "нет"
        self.say(msg["chat"]["id"],
                 f"🚨 <b>Тревоги</b>\n\nПороги: диск ≥ {self.disk_limit}%, память ≥ {self.mem_limit}%, "
                 f"нагрузка ≥ {self.load_limit:g} на ядро.\n"
                 f"Слежу за: {esc(', '.join(on) or 'ничем (всё выключено)')}.\n"
                 f"Сейчас горит: <b>{esc(act)}</b>\n\n<i>Всё это меняется в разделе «🛠 Настройки».</i>")

    # — «Ещё» —
    MORE = kb([[("🌍 Сеть", "mo:net"), ("🔐 SSL", "mo:ssl")],
               [("📦 Обновления", "mo:upd"), ("🌡 Железо", "mo:hw")],
               [("🧾 Ошибки за сутки", "mo:err"), ("🧱 Ядро и OOM", "mo:oom")]])

    def cmd_more(self, msg: Dict[str, Any], args: str) -> None:
        self.say(msg["chat"]["id"], "🧰 <b>Дополнительно</b>\nВыберите раздел:", self.MORE)

    def more_text(self, what: str) -> str:
        if what == "net":
            rows = []
            for name, host, port in (("Cloudflare", "1.1.1.1", 443), ("Google", "8.8.8.8", 443), ("Telegram", "api.telegram.org", 443)):
                ms = self.tcp_ms(host, port)
                rows.append(f"{name:<11} " + (f"{ms:.0f} мс" if ms is not None else "не отвечает"))
            t0 = time.time()
            try:
                socket.getaddrinfo("example.com", 80)
                dns = f"{(time.time() - t0) * 1000:.0f} мс"
            except OSError:
                dns = "не работает"
            return "🌍 <b>Сеть</b>\n<pre>" + esc("\n".join(rows + [f"{'DNS':<11} {dns}"])) + "</pre>"
        if what == "ssl":
            c = self.chk_ssl()
            return f"🔐 <b>SSL</b>\n{c.icon} {esc(c.text)}\n<i>Домены задаются в разделе «🛠 Настройки».</i>"
        if what == "upd":
            n, sec = self.pending_updates()
            reb = "да, нужна" if os.path.exists("/var/run/reboot-required") else "нет"
            if n is None:
                return "📦 <b>Обновления</b>\nДанных об обновлениях на этом сервере нет."
            return f"📦 <b>Обновления</b>\nДоступно: <b>{n}</b>, из них безопасности: <b>{sec}</b>\nПерезагрузка нужна: {reb}"
        if what == "hw":
            osr = dict(re.findall(r'^(\w+)="?([^"\n]*)"?$', read_first("/etc/os-release"), flags=re.M))
            cpu = next((ln.split(":", 1)[1].strip() for ln in read_first("/proc/cpuinfo").splitlines() if ln.startswith("model name")), "?")
            virt = run(["systemd-detect-virt"]).out.strip() or "?"
            t = self.temperature()
            return ("🌡 <b>Железо</b>\n<pre>" + esc("\n".join([
                f"ОС      {osr.get('PRETTY_NAME', '?')}", f"Ядро    {os.uname().release}", f"CPU     {cpu} ×{os.cpu_count()}",
                f"Виртуал {virt}", f"Темп.   {f'{t:.0f} °C' if t is not None else 'нет датчиков'}",
                f"Аптайм  {human_dur(uptime_s())}"])) + "</pre>")
        if what == "err":
            r = run(["journalctl", "-q", "--no-pager", "-p", "err", "-S", "-24 hours", "-n", "15", "-o", "short"], timeout=15)
            return "🧾 <b>Ошибки за сутки</b>\n<pre>" + esc((r.out or "ошибок нет")[-3300:]) + "</pre>"
        c = self.chk_oom()
        return f"🧱 <b>Ядро и OOM</b>\n{c.icon} {esc(c.text)}"

    # — настройки в чате —
    def settings_view(self) -> Tuple[str, Dict[str, Any]]:
        def mark(v: Any) -> str:
            return "✅" if v else "⬜[ ]"
        rows: List[List[Tuple[str, str]]] = []
        for k, t in TOGGLES:
            rows.append([(f"{mark(self.pref(k))} {t}", f"sg:t:{k}")])
        rows.append([(f"{mark(self.pref(k))} {t}", f"sg:t:{k}") for k, t in ALERTS[:3]])
        rows.append([(f"{mark(self.pref(k))} {t}", f"sg:t:{k}") for k, t in ALERTS[3:6]])
        rows.append([(f"{mark(self.pref(k))} {t}", f"sg:t:{k}") for k, t in ALERTS[6:9]])
        rows.append([(f"{mark(self.pref(ALERTS[9][0]))} {ALERTS[9][1]}", f"sg:t:{ALERTS[9][0]}")])
        rows.append([(f"Диск ≥ {self.disk_limit}%", "sg:noop"), ("➖-", "sg:n:disk:-5"), ("➕+", "sg:n:disk:5")])
        rows.append([(f"Память ≥ {self.mem_limit}%", "sg:noop"), ("➖-", "sg:n:mem:-5"), ("➕+", "sg:n:mem:5")])
        rows.append([(f"Нагрузка ≥ {self.load_limit:g}/яд.", "sg:noop"), ("➖-", "sg:n:load:-0.5"), ("➕+", "sg:n:load:0.5")])
        qf, qt = QUIET_PRESETS[int(self.pref("quiet_idx")) % len(QUIET_PRESETS)]
        rows.append([(f"🌙 Тихие часы: {'%02d–%02d' % (qf, qt) if self.pref('quiet') else 'выкл'}", "sg:quiet"),
                     ("🔀 Другой интервал", "sg:qcycle")])
        rows.append([(f"📰 Утренняя сводка: {('в %02d:00' % int(self.pref('digest_hour'))) if self.pref('digest') else 'выкл'}", "sg:digest"),
                     ("➖-1 ч", "sg:dh:-1"), ("➕+1 ч", "sg:dh:1")])
        rows.append([(f"🔁 Повтор тревоги: каждые {int(self.pref('repeat_h'))} ч", "sg:repeat")])
        rows.append([("🔐 Домены для SSL", "sg:txt:ssl_hosts"), ("⚙️ Следить за службами", "sg:txt:watch")])
        rows.append([("✖️ Закрыть", "sg:close")])
        ssl_h = esc(str(self.pref("ssl_hosts") or "—"))
        watch = esc(str(self.pref("watch") or "авто"))
        text = (f"🛠 <b>Настройки Сторожа</b>\nИзменения применяются сразу.\n\n"
                f"SSL-домены: <code>{ssl_h}</code>\nСлужбы под присмотром: <code>{watch}</code>")
        return text, kb(rows)

    def cmd_settings(self, msg: Dict[str, Any], args: str) -> None:
        t, m = self.settings_view()
        self.say(msg["chat"]["id"], t, m)

    def refresh_settings(self, chat: int, mid: int) -> None:
        t, m = self.settings_view()
        try:
            self.tg.edit_message(chat, mid, t, m)
        except TgError:
            pass

    def on_state(self, msg: Dict[str, Any], st: Dict[str, Any]) -> None:
        user, chat = msg["from"]["id"], msg["chat"]["id"]
        text = (msg.get("text") or "").strip()
        if st.get("step") in ("ssl_hosts", "watch") and text:
            val = "" if text in ("-", "авто") else ", ".join(x for x in re.split(r"[,\s]+", text) if x)
            self.prefs.set(st["step"], val)
            self.state.pop(user, None)
            self.slow_ts = 0                                   # перепроверить с новыми настройками
            self.say(chat, "Сохранено  ✅")
            self.cmd_settings(msg, "")
            return
        self.state.pop(user, None)

    def on_callback(self, cb: Dict[str, Any]) -> None:
        data, m = cb.get("data", ""), cb["message"]
        chat, mid, user = m["chat"]["id"], m["message_id"], cb["from"]["id"]
        if data == "st:refresh":
            try:
                self.tg.edit_message(chat, mid, self.status_text(), self.REFRESH)
                self.tg.answer_callback(cb["id"], "Обновлено")
            except TgError:                       # текст не изменился — Telegram ругается, это нормально
                self.tg.answer_callback(cb["id"], "Без изменений")
            except TgNetError:
                pass
            return
        self.tg.answer_callback(cb["id"])
        if data.startswith("mo:"):
            self.say(chat, self.more_text(data[3:]))
        elif data.startswith("sr:"):
            self.do_restart(chat, data[3:])
        elif data.startswith("sg:"):
            self.on_setting(data[3:], chat, mid, user)

    def on_setting(self, d: str, chat: int, mid: int, user: int) -> None:
        p = d.split(":")
        if p[0] == "t" and p[1] in DEFAULTS:
            self.prefs.set(p[1], not bool(self.pref(p[1])))
        elif p[0] == "n" and p[1] in ("disk", "mem", "load"):
            cur = {"disk": self.disk_limit, "mem": self.mem_limit, "load": self.load_limit}[p[1]]
            lim = {"disk": (50, 99), "mem": (50, 99), "load": (0.5, 20.0)}[p[1]]
            self.prefs.set(p[1], max(lim[0], min(lim[1], round(cur + float(p[2]), 1))))
            if p[1] != "load":
                self.prefs.set(p[1], int(self.pref(p[1])))
        elif p[0] == "quiet":
            self.prefs.set("quiet", not bool(self.pref("quiet")))
        elif p[0] == "qcycle":
            self.prefs.set("quiet_idx", (int(self.pref("quiet_idx")) + 1) % len(QUIET_PRESETS))
            self.prefs.set("quiet", True)
        elif p[0] == "digest":
            self.prefs.set("digest", not bool(self.pref("digest")))
        elif p[0] == "dh":
            self.prefs.set("digest_hour", (int(self.pref("digest_hour")) + int(p[1])) % 24)
        elif p[0] == "repeat":
            cur = int(self.pref("repeat_h"))
            self.prefs.set("repeat_h", REPEATS[(REPEATS.index(cur) + 1) % len(REPEATS)] if cur in REPEATS else 6)
        elif p[0] == "txt" and p[1] in ("ssl_hosts", "watch"):
            hint = ("Отправьте домены через запятую, например: <code>example.com, mail.example.com</code>\nЧтобы очистить список, отправьте «-»."
                    if p[1] == "ssl_hosts" else
                    "Отправьте имена служб через запятую, например: <code>nginx, docker, n-mail</code>\nЧтобы подобрать автоматически, отправьте «авто».")
            self.ask(chat, user, hint, step=p[1])
            return
        elif p[0] == "close":
            try:
                self.tg.edit_message(chat, mid, "Настройки сохранены ✅", kb([]))
            except TgError:
                pass
            return
        self.refresh_settings(chat, mid)

    # — тревоги —
    def quiet_now(self) -> bool:
        if not self.pref("quiet"):
            return False
        f, t = QUIET_PRESETS[int(self.pref("quiet_idx")) % len(QUIET_PRESETS)]
        h = dt.datetime.now().hour
        return (f <= h or h < t) if f > t else (f <= h < t)

    def tell(self, text: str, markup: Optional[Dict[str, Any]] = None) -> None:
        self.notify_owners(text, silent=self.quiet_now(), markup=markup)

    # — перезапуск (только то, что разрешил root через `nbots sentinel allow`) —
    def restartable(self, unit: str) -> bool:
        return unit in restart_acl.load()

    def restart_markup(self, units: List[str]) -> Optional[Dict[str, Any]]:
        rows = [[(f"🔄 Перезапустить {u.replace('.service', '')}", "sr:" + u)] for u in units if self.restartable(u)][:4]
        return kb(rows) if rows else None

    def do_restart(self, chat: int, unit: str) -> None:
        if not self.restartable(unit):
            self.say(chat, "Перезапуск этой службы не разрешён. Разрешить его может администратор сервера командой <code>sudo nbots sentinel allow имя_службы</code>.")
            return
        hist = [t for t in self.restarts.get(unit, []) if time.time() - t < 600]
        if len(hist) >= 3:
            self.say(chat, f"Служба <code>{esc(unit)}</code> уже трижды перезапускалась за 10 минут. Повторять нет смысла: изучите журнал.")
            return
        self.restarts[unit] = hist + [time.time()]
        self.say(chat, f"🔄 Перезапускаю <code>{esc(unit)}</code>, подождите.")
        r = run(["systemctl", "restart", unit], timeout=60)
        time.sleep(2)
        ok = r.ok and self.unit_active(unit)
        print(f"restart {unit}: {'ok' if ok else 'fail'}", flush=True)
        if ok:
            self.say(chat, f"✅ <code>{esc(unit)}</code> снова работает.")
        else:
            tail = run(["journalctl", "-q", "--no-pager", "-u", unit, "-n", "6", "-o", "cat"], timeout=15).out
            self.say(chat, f"❌ <code>{esc(unit)}</code> не запустилась. {esc((r.err or '').strip()[:150])}\n<pre>{esc(tail[-600:] or 'журнал пуст')}</pre>")
            if "authori" in (r.err or "").lower() and not deps.has_polkit():
                self.say(chat, esc(deps.need("polkit")))

    def raise_alert(self, key: str, text: str) -> None:
        now = time.time()
        if key in self.active and now - self.active[key] < int(self.pref("repeat_h")) * 3600:
            return
        self.active[key] = now
        self.tell(text)

    def clear_alert(self, key: str, text: str) -> None:
        if key in self.active:
            del self.active[key]
            self.tell(text)

    def alert_from(self, c: Check, s: Dict[str, Any]) -> None:
        key = c.key
        if not self.pref("alert_" + key):
            self.active.pop(key, None)
            return
        bad = c.status == "crit" or (key in ("reboot",) and c.status == "warn") or (key == "temp" and c.status == "crit")
        if bad:
            kw = {"pct": f"{s['disk_pct']:.0f}" if key == "disk" else f"{s['mem_pct']:.0f}", "load": f"{s['load'][1]:.2f}",
                  "cpus": s["cpus"], "text": esc(c.text), "hosts": esc(c.text.replace("не отвечают ", "")),
                  "n": re.sub(r"\D.*", "", c.text) or "?"}
            self.raise_alert(key, self.v("a." + key, **kw))
        else:
            self.clear_alert(key, self.v("a." + key + "_ok", pct=f"{s['disk_pct']:.0f}" if key == "disk" else f"{s['mem_pct']:.0f}"))

    def tick(self) -> None:
        self.ticks += 1
        self.prefs.set("last_seen", time.time())
        s = self.collect()
        try:
            for c in self.all_checks(s):
                if c.key in ("services",):
                    continue                                   # службы — по каждому юниту отдельно ниже
                if c.status != "na":
                    self.alert_from(c, s)
        except Exception as exc:  # noqa: BLE001
            print(f"checks error: {type(exc).__name__}: {exc}", flush=True)
        if self.pref("alert_services"):
            failed = set(self.failed_units()) | {u for u in self.watched_units() if not self.unit_active(u)}
            if self.prev_failed is not None:
                for u in sorted(failed - self.prev_failed):
                    self.tell(self.v("a.services", u=esc(u.replace(".service", ""))), self.restart_markup([u]))
                for u in sorted(self.prev_failed - failed):
                    self.tell(self.v("a.services_ok", u=esc(u.replace(".service", ""))))
            self.prev_failed = failed
        self.watch_logins()
        self.maybe_digest()

    # — входы по SSH —
    def watch_logins(self) -> None:
        if not self.pref("notify_ssh_login"):
            return
        seen = list(self.prefs.get("seen_logins", []) or [])
        rows = [ln for ln in self.last_logins(10) if " pts/" in ln or "ssh" in ln]
        keys = [re.sub(r"\s+", " ", ln.split("  still")[0].split(" - ")[0]).strip() for ln in rows]
        if not self.prefs.get("seen_logins") and not seen:               # первый запуск — просто запоминаем
            self.prefs.set("seen_logins", keys[:30])
            return
        new = [(k, ln) for k, ln in zip(keys, rows) if k not in seen]
        for k, ln in reversed(new):
            parts = ln.split()
            ip = parts[2] if len(parts) > 2 else "?"
            self.tell(self.v("ssh_login", user=esc(parts[0]), ip=esc(ip), when=esc(" ".join(parts[3:7]))))
        if new:
            self.prefs.set("seen_logins", (keys + seen)[:30])

    # — утренняя сводка —
    def maybe_digest(self) -> None:
        if not self.pref("digest"):
            return
        now = dt.datetime.now()
        today = now.strftime("%Y-%m-%d")
        if now.hour == int(self.pref("digest_hour")) and self.prefs.get("last_digest") != today:
            self.prefs.set("last_digest", today)
            self.notify_owners(self.v("digest", host=esc(socket.gethostname())) + "\n\n" + self.status_text())

    # — включение и выключение VPS —
    @staticmethod
    def boot_id() -> str:
        return read_first(BOOT_ID)

    def on_start(self) -> None:
        bid, now = self.boot_id(), time.time()
        prev = self.prefs.get("boot_id")
        if prev and bid and prev != bid and self.pref("notify_boot"):
            clean = self.prefs.get("shutdown_kind")
            seen = float(self.prefs.get("shutdown_ts") if clean else (self.prefs.get("last_seen") or now))
            booted = now - uptime_s()
            down = human_dur(max(0, booted - seen))
            fmt = lambda ts: dt.datetime.fromtimestamp(ts).strftime("%d.%m %H:%M")  # noqa: E731
            if clean:
                self.tell(self.v("boot", at=fmt(booted), down=down))
            else:
                self.tell(self.v("boot_crash", at=fmt(booted), seen=fmt(seen), down=down))
        if bid:
            self.prefs.set("boot_id", bid)
        self.prefs.set("shutdown_kind", "")
        self.prefs.set("last_seen", now)

    def shutdown_kind(self) -> str:
        """reboot / poweroff / "" — выключается ли сейчас вся система (а не просто перезапускается этот бот)."""
        jobs = run(["systemctl", "list-jobs", "--no-legend", "--no-pager"]).out
        if re.search(r"(reboot|kexec)\.target", jobs):
            return "reboot"
        if re.search(r"(poweroff|halt)\.target", jobs):
            return "poweroff"
        state = run(["systemctl", "is-system-running"]).out.strip()
        return "poweroff" if state == "stopping" else ""

    def on_stop(self) -> None:
        kind = self.shutdown_kind()
        if not kind:
            return
        self.prefs.set("shutdown_kind", kind)
        self.prefs.set("shutdown_ts", time.time())
        if self.pref("notify_shutdown"):
            text = self.v("shutdown_reboot" if kind == "reboot" else "shutdown_off")
            for uid in self.owners():
                try:
                    self.tg.send_message(uid, text, timeout=8)
                except (TgError, TgNetError):
                    pass
