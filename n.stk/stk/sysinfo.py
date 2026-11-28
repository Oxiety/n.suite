"""Чтение состояния системы из /proc, /sys и стандартных утилит (только чтение)."""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from . import core
from .core import P, read_text, run


def os_name() -> str:
    m = re.search(r'^PRETTY_NAME="?([^"\n]+)', read_text(P("/etc/os-release")), re.M)
    return m.group(1) if m else "Linux"


def kernel() -> str:
    try:
        return os.uname().release
    except AttributeError:
        return ""


def hostname() -> str:
    try:
        return os.uname().nodename
    except AttributeError:
        return "vps"


def uptime_seconds() -> float:
    try:
        return float(read_text(P("/proc/uptime")).split()[0])
    except (ValueError, IndexError):
        return 0.0


def loadavg() -> Tuple[float, float, float]:
    try:
        a = read_text(P("/proc/loadavg")).split()
        return float(a[0]), float(a[1]), float(a[2])
    except (ValueError, IndexError):
        return 0.0, 0.0, 0.0


def cpu_count() -> int:
    return os.cpu_count() or 1


def _cpu_times() -> Tuple[int, int]:
    line = read_text(P("/proc/stat")).splitlines()[0].split()[1:]
    vals = [int(x) for x in line]
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    return sum(vals), idle


class CpuSampler:
    def __init__(self) -> None:
        try:
            self.prev = _cpu_times()
        except (IndexError, ValueError):
            self.prev = (0, 0)

    def percent(self) -> float:
        try:
            cur = _cpu_times()
        except (IndexError, ValueError):
            return 0.0
        dt, di = cur[0] - self.prev[0], cur[1] - self.prev[1]
        self.prev = cur
        return max(0.0, min(100.0, (1 - di / dt) * 100)) if dt > 0 else 0.0


@dataclass
class Mem:
    total: int
    used: int
    avail: int
    swap_total: int
    swap_used: int


def memory() -> Mem:
    info: Dict[str, int] = {}
    for ln in read_text(P("/proc/meminfo")).splitlines():
        m = re.match(r"(\w+):\s+(\d+)", ln)
        if m:
            info[m.group(1)] = int(m.group(2)) * 1024
    total = info.get("MemTotal", 0)
    avail = info.get("MemAvailable", info.get("MemFree", 0))
    st = info.get("SwapTotal", 0)
    return Mem(total, total - avail, avail, st, st - info.get("SwapFree", 0))


@dataclass
class Disk:
    mount: str
    device: str
    fstype: str
    total: int
    used: int

    @property
    def frac(self) -> float:
        return self.used / self.total if self.total else 0.0


REAL_FS = {"ext4", "ext3", "ext2", "xfs", "btrfs", "zfs", "f2fs", "vfat", "ntfs", "fuseblk", "reiserfs"}


def disks() -> List[Disk]:
    out, seen = [], set()
    for ln in read_text(P("/proc/mounts")).splitlines():
        parts = ln.split()
        if len(parts) < 3 or parts[2] not in REAL_FS:
            continue
        dev, mnt, fs = parts[0], parts[1].replace("\\040", " "), parts[2]
        if dev in seen or mnt.startswith(("/var/lib/docker", "/snap")):
            continue
        seen.add(dev)
        try:
            v = os.statvfs(P(mnt) if core.ROOT else mnt)
        except OSError:
            continue
        total = v.f_blocks * v.f_frsize
        if not total:
            continue
        out.append(Disk(mnt, dev, fs, total, total - v.f_bavail * v.f_frsize))
    return out


def net_bytes() -> Tuple[int, int]:
    rx = tx = 0
    for ln in read_text(P("/proc/net/dev")).splitlines()[2:]:
        if ":" not in ln:
            continue
        name, data = ln.split(":", 1)
        if name.strip() == "lo" or name.strip().startswith(("docker", "br-", "veth")):
            continue
        f = data.split()
        if len(f) >= 9:
            rx += int(f[0])
            tx += int(f[8])
    return rx, tx


def local_ips() -> List[str]:
    r = run(["hostname", "-I"], timeout=3)
    return r.out.split()[:3]


def service_states(names: List[str]) -> Dict[str, str]:
    """Состояния служб одним вызовом systemctl."""
    if not names:
        return {}
    units = [n if "." in n else n + ".service" for n in names]
    r = run(["systemctl", "is-active", *units], timeout=8)
    states = r.out.split()
    res: Dict[str, str] = {}
    for n, s in zip(names, states + ["unknown"] * len(names)):
        res[n] = s
    # not-found определяем по списку unit-файлов
    lf = run(["systemctl", "list-unit-files", "--type=service", "--no-legend", "--plain"], timeout=8).out
    known = {ln.split()[0] for ln in lf.splitlines() if ln.split()}
    for n, u in zip(names, units):
        if u not in known and res.get(n) in ("inactive", "unknown"):
            res[n] = "not-found"
    return res


def failed_units() -> List[str]:
    r = run(["systemctl", "--failed", "--no-legend", "--plain"], timeout=8)
    return [ln.split()[0] for ln in r.out.splitlines() if ln.split()]


def reboot_required() -> bool:
    return os.path.exists(P("/var/run/reboot-required")) or os.path.exists(P("/run/reboot-required"))


def top_processes(n: int = 5) -> List[Tuple[str, float, float]]:
    r = run(["ps", "-eo", "comm,%cpu,%mem", "--sort=-%mem", "--no-headers"], timeout=5)
    out = []
    for ln in r.out.splitlines()[:n]:
        p = ln.rsplit(None, 2)
        if len(p) == 3:
            try:
                out.append((p[0], float(p[1]), float(p[2])))
            except ValueError:
                pass
    return out


def docker_counts() -> Optional[Tuple[int, int]]:
    if not core.have("docker"):
        return None
    r = run(["docker", "ps", "-a", "--format", "{{.State}}"], timeout=6)
    if not r.ok:
        return None
    states = r.out.split()
    return states.count("running"), len(states)
