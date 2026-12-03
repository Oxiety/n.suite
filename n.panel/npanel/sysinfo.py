"""Состояние системы из /proc: процессор, память, диски, сеть, процессы. Фоновый сборщик хранит историю."""
from __future__ import annotations

import os
import platform
import pwd
import signal
import threading
import time
from collections import deque
from typing import Any, Dict, List, Optional, Tuple

from .util import ApiError, need, run, to_int

HIST = 90
_hist: Dict[str, deque] = {k: deque(maxlen=HIST) for k in ("cpu", "mem", "rx", "tx")}
_last: Dict[str, Any] = {}
_started = False
_lk = threading.Lock()


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def cpu_times() -> Tuple[int, int]:
    line = _read("/proc/stat").split("\n", 1)[0].split()[1:]
    vals = [int(x) for x in line[:8]] if line else [0] * 8
    idle = vals[3] + vals[4]
    return sum(vals), idle


def net_totals() -> Tuple[int, int]:
    rx = tx = 0
    for ln in _read("/proc/net/dev").splitlines()[2:]:
        if ":" not in ln:
            continue
        name, data = ln.split(":", 1)
        if name.strip() == "lo":
            continue
        f = data.split()
        if len(f) >= 9:
            rx += int(f[0]); tx += int(f[8])
    return rx, tx


def meminfo() -> Dict[str, int]:
    out = {}
    for ln in _read("/proc/meminfo").splitlines():
        k, _, v = ln.partition(":")
        try:
            out[k] = int(v.split()[0]) * 1024
        except (ValueError, IndexError):
            pass
    return out


def mem_summary() -> Dict[str, Any]:
    m = meminfo()
    total = m.get("MemTotal", 0)
    avail = m.get("MemAvailable", m.get("MemFree", 0))
    st, sf = m.get("SwapTotal", 0), m.get("SwapFree", 0)
    return {"total": total, "used": max(0, total - avail), "available": avail, "buffers": m.get("Buffers", 0),
            "cached": m.get("Cached", 0), "swap_total": st, "swap_used": max(0, st - sf)}


def _sample() -> None:
    t, idle = cpu_times()
    rx, tx = net_totals()
    now = time.time()
    with _lk:
        if _last:
            dt, di = t - _last["t"], idle - _last["idle"]
            cpu = 100.0 * (1 - di / dt) if dt > 0 else 0.0
            secs = max(0.001, now - _last["now"])
            _hist["cpu"].append(round(max(0.0, min(100.0, cpu)), 1))
            m = mem_summary()
            _hist["mem"].append(round(100.0 * m["used"] / m["total"], 1) if m["total"] else 0)
            _hist["rx"].append(int(max(0, rx - _last["rx"]) / secs))
            _hist["tx"].append(int(max(0, tx - _last["tx"]) / secs))
        _last.update({"t": t, "idle": idle, "rx": rx, "tx": tx, "now": now})


def start_sampler(interval: float = 2.0) -> None:
    global _started
    if _started:
        return
    _started = True
    _sample()

    def loop() -> None:
        while True:
            time.sleep(interval)
            try:
                _sample()
            except Exception:  # noqa: BLE001
                pass
    threading.Thread(target=loop, daemon=True, name="npanel-sampler").start()


def disks() -> List[Dict[str, Any]]:
    seen, out = set(), []
    skip = {"proc", "sysfs", "devpts", "tmpfs", "devtmpfs", "cgroup", "cgroup2", "overlay", "squashfs", "securityfs",
            "pstore", "bpf", "autofs", "mqueue", "hugetlbfs", "debugfs", "tracefs", "configfs", "fusectl", "binfmt_misc",
            "nsfs", "ramfs", "efivarfs", "fuse.lxcfs"}
    for ln in _read("/proc/mounts").splitlines():
        f = ln.split()
        if len(f) < 3 or f[2] in skip or f[0] in seen or not f[0].startswith(("/", "//")) and ":" not in f[0]:
            continue
        seen.add(f[0])
        mnt = f[1].replace("\\040", " ")
        try:
            st = os.statvfs(mnt)
        except OSError:
            continue
        total = st.f_blocks * st.f_frsize
        if total <= 0:
            continue
        free = st.f_bavail * st.f_frsize
        out.append({"device": f[0], "mount": mnt, "fs": f[2], "total": total, "used": total - st.f_bfree * st.f_frsize,
                    "free": free, "inodes_total": st.f_files, "inodes_free": st.f_ffree})
    return out


def uptime() -> float:
    try:
        return float(_read("/proc/uptime").split()[0])
    except (ValueError, IndexError):
        return 0.0


def os_name() -> str:
    for ln in _read("/etc/os-release").splitlines():
        if ln.startswith("PRETTY_NAME="):
            return ln.split("=", 1)[1].strip().strip('"')
    return platform.system()


def cpu_model() -> str:
    for ln in _read("/proc/cpuinfo").splitlines():
        if ln.lower().startswith(("model name", "hardware", "cpu model")):
            return ln.split(":", 1)[1].strip()
    return platform.processor() or platform.machine()


def overview(q: dict) -> Dict[str, Any]:
    la = os.getloadavg() if hasattr(os, "getloadavg") else (0, 0, 0)
    with _lk:
        hist = {k: list(v) for k, v in _hist.items()}
    return {
        "hostname": platform.node(), "os": os_name(), "kernel": platform.release(), "arch": platform.machine(),
        "python": platform.python_version(), "cpu_model": cpu_model(), "cores": os.cpu_count() or 1,
        "uptime": uptime(), "boot": int(time.time() - uptime()), "load": list(la), "mem": mem_summary(),
        "disks": disks(), "hist": hist, "cpu_now": hist["cpu"][-1] if hist["cpu"] else 0.0,
        "users_online": _who(),
    }


def _who() -> List[Dict[str, str]]:
    rc, out, _ = run(["who"], 5)
    res = []
    for ln in out.splitlines():
        f = ln.split()
        if len(f) >= 3:
            res.append({"user": f[0], "tty": f[1], "since": " ".join(f[2:4]), "from": f[-1].strip("()") if "(" in f[-1] else ""})
    return res


# ── процессы ─────────────────────────────────────────────────────────────────
_prev_proc: Dict[int, Tuple[int, float]] = {}
_CLK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100


def _uid_name(uid: int, cache: Dict[int, str] = {}) -> str:
    if uid not in cache:
        try:
            cache[uid] = pwd.getpwuid(uid).pw_name
        except KeyError:
            cache[uid] = str(uid)
    return cache[uid]


def processes(q: dict) -> Dict[str, Any]:
    now = time.time()
    total_mem = mem_summary()["total"] or 1
    page = os.sysconf("SC_PAGE_SIZE")
    rows, cur = [], {}
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        pid = int(name)
        try:
            stat = _read(f"/proc/{pid}/stat")
            if not stat:
                continue
            rp = stat.rindex(")")
            comm = stat[stat.index("(") + 1:rp]
            f = stat[rp + 2:].split()
            state, ppid = f[0], int(f[1])
            ticks = int(f[11]) + int(f[12])
            threads = int(f[17])
            rss = int(f[21]) * page
            start = int(f[19]) / _CLK
            uid = os.stat(f"/proc/{pid}").st_uid
            cmdline = _read(f"/proc/{pid}/cmdline").replace("\0", " ").strip()
        except (OSError, ValueError, IndexError):
            continue
        cur[pid] = (ticks, now)
        cpu = 0.0
        if pid in _prev_proc:
            pt, pn = _prev_proc[pid]
            if now > pn:
                cpu = 100.0 * (ticks - pt) / _CLK / (now - pn)
        rows.append({"pid": pid, "ppid": ppid, "name": comm, "user": _uid_name(uid), "state": state, "cpu": round(max(0.0, cpu), 1),
                     "rss": rss, "mem": round(100.0 * rss / total_mem, 1), "threads": threads, "cmd": cmdline or f"[{comm}]",
                     "age": max(0, int(uptime() - start))})
    _prev_proc.clear()
    _prev_proc.update(cur)
    rows.sort(key=lambda r: (-r["cpu"], -r["rss"]))
    return {"processes": rows, "count": len(rows), "mem": mem_summary(), "load": list(os.getloadavg()),
            "cpu_now": _hist["cpu"][-1] if _hist["cpu"] else 0.0}


SIGNALS = {"TERM": signal.SIGTERM, "KILL": signal.SIGKILL, "HUP": signal.SIGHUP, "INT": signal.SIGINT,
           "STOP": signal.SIGSTOP, "CONT": signal.SIGCONT}


def kill(body: dict, ctx) -> Dict[str, Any]:
    pid = to_int(body.get("pid"), "pid", 2)
    sig = str(body.get("signal", "TERM")).upper()
    if sig not in SIGNALS:
        raise ApiError("Неизвестный сигнал")
    if pid == os.getpid():
        raise ApiError("Это процесс самой панели: остановите её через раздел «Службы».")
    try:
        os.kill(pid, SIGNALS[sig])
    except ProcessLookupError:
        raise ApiError("Процесс уже завершён.", 404)
    except PermissionError:
        raise ApiError("Недостаточно прав.", 403)
    ctx.audit("kill", f"pid={pid} {sig}")
    return {"ok": True}


GET = {"overview": overview, "processes": processes}
POST = {"kill": kill}
