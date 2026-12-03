"""Службы systemd: список, состояние, управление, таймеры, журнал службы."""
from __future__ import annotations

import re
from typing import Any, Dict, List

from .util import ApiError, need, opt, run, to_int

UNIT_RE = re.compile(r"^[A-Za-z0-9:_.@\\-]+\.(service|socket|timer|target|mount|path)$")
ACTIONS = {"start", "stop", "restart", "reload", "enable", "disable", "mask", "unmask", "reload-or-restart"}
CRITICAL = {"ssh.service", "sshd.service", "systemd-logind.service", "dbus.service", "n-panel.service", "networking.service",
            "systemd-networkd.service", "NetworkManager.service"}


def _unit(name: str) -> str:
    if not UNIT_RE.match(name):
        raise ApiError("Некорректное имя службы.")
    return name


def list_units(q: dict) -> Dict[str, Any]:
    kind = opt(q, "type", "service")
    if kind not in ("service", "socket", "timer", "target"):
        raise ApiError("Тип: service, socket, timer или target.")
    rc, out, err = run(["systemctl", "list-units", f"--type={kind}", "--all", "--no-legend", "--plain", "--no-pager"], 15)
    if rc == 127:
        raise ApiError("На этом сервере нет systemd.", 501)
    units: Dict[str, Dict[str, Any]] = {}
    for ln in out.splitlines():
        f = ln.split(None, 4)
        if len(f) >= 4:
            units[f[0]] = {"unit": f[0], "load": f[1], "active": f[2], "sub": f[3], "desc": f[4] if len(f) > 4 else "", "enabled": ""}
    rc, out, _ = run(["systemctl", "list-unit-files", f"--type={kind}", "--no-legend", "--plain", "--no-pager"], 15)
    for ln in out.splitlines():
        f = ln.split()
        if len(f) >= 2:
            u = units.setdefault(f[0], {"unit": f[0], "load": "not-loaded", "active": "inactive", "sub": "dead", "desc": "", "enabled": ""})
            u["enabled"] = f[1]
    rows = [u for u in units.values() if u["load"] != "not-found"]
    rows.sort(key=lambda u: (u["active"] != "failed", u["active"] != "active", u["unit"]))
    return {"units": rows, "failed": len([u for u in rows if u["active"] == "failed"]), "type": kind}


def timers(q: dict) -> Dict[str, Any]:
    rc, out, _ = run(["systemctl", "list-timers", "--all", "--no-legend", "--no-pager", "--plain"], 15)
    rows = []
    for ln in out.splitlines():
        m = re.match(r"^(.*?)\s{2,}(.*?)\s{2,}(.*?)\s{2,}(.*?)\s+(\S+\.timer)\s+(\S+)\s*$", ln.strip())
        if m:
            rows.append({"next": m.group(1), "left": m.group(2), "last": m.group(3), "passed": m.group(4), "unit": m.group(5), "activates": m.group(6)})
        else:
            f = ln.split()
            if len(f) >= 2 and f[-2].endswith(".timer"):
                rows.append({"next": "", "left": "", "last": "", "passed": "", "unit": f[-2], "activates": f[-1]})
    return {"timers": rows}


def show(q: dict) -> Dict[str, Any]:
    u = _unit(need(q, "unit"))
    rc, out, _ = run(["systemctl", "show", u, "--no-pager", "-p",
                      "Id,Description,LoadState,ActiveState,SubState,UnitFileState,MainPID,MemoryCurrent,TasksCurrent,ExecMainStartTimestamp,"
                      "FragmentPath,ExecStart,Restart,User,Result,NRestarts,ActiveEnterTimestamp"], 10)
    info = dict(ln.split("=", 1) for ln in out.splitlines() if "=" in ln)
    rc, st, _ = run(["systemctl", "status", u, "--no-pager", "-n", "0", "--full"], 10)
    unit_text = ""
    if info.get("FragmentPath"):
        try:
            with open(info["FragmentPath"], encoding="utf-8", errors="replace") as f:
                unit_text = f.read(20000)
        except OSError:
            pass
    return {"unit": u, "info": info, "status": st, "file": unit_text}


def action(body: dict, ctx) -> Dict[str, Any]:
    u = _unit(need(body, "unit"))
    act = need(body, "action")
    if act not in ACTIONS:
        raise ApiError("Неизвестное действие.")
    if act in ("stop", "disable", "mask") and u in CRITICAL and not body.get("confirm"):
        raise ApiError(f"{u} — важная служба: её остановка может отрезать вас от сервера. Подтвердите действие явно.", 409)
    cmd = ["systemctl", "--no-pager", act] + (["--now"] if act in ("enable", "disable") and body.get("now") else []) + [u]
    rc, out, err = run(cmd, 60)
    ctx.audit("service", f"{act} {u} -> {rc}")
    if rc != 0:
        raise ApiError((err or out).strip() or f"systemctl вернул код {rc}", 500)
    return {"ok": True}


def reload_daemon(body: dict, ctx) -> Dict[str, Any]:
    rc, out, err = run(["systemctl", "daemon-reload"], 30)
    ctx.audit("daemon-reload", str(rc))
    if rc:
        raise ApiError(err.strip() or "daemon-reload не удался", 500)
    return {"ok": True}


GET = {"list": list_units, "timers": timers, "show": show}
POST = {"action": action, "daemon_reload": reload_daemon}
