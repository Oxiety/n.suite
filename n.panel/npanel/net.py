"""Сеть: интерфейсы, слушающие порты, соединения, файрвол ufw, проверка доступности."""
from __future__ import annotations

import json
import re
import socket
from typing import Any, Dict, List

from .util import ApiError, need, opt, run, to_int


def ports(q: dict) -> Dict[str, Any]:
    rc, out, err = run(["ss", "-H", "-tulpn"], 15)
    if rc == 127:
        raise ApiError("Не найдена программа ss (пакет iproute2).", 501)
    rows = []
    for ln in out.splitlines():
        f = ln.split()
        if len(f) < 5:
            continue
        proto, state, local = f[0], f[1], f[4]
        host, _, port = local.rpartition(":")
        proc = ""
        m = re.search(r'users:\(\("([^"]+)",pid=(\d+)', ln)
        pid = 0
        if m:
            proc, pid = m.group(1), int(m.group(2))
        host = host.strip("[]")
        rows.append({"proto": proto, "local": host, "port": int(port) if port.isdigit() else 0, "process": proc, "pid": pid,
                     "public": host in ("0.0.0.0", "*", "::", "[::]"), "state": state})
    rows.sort(key=lambda r: (not r["public"], r["port"]))
    return {"ports": rows}


def connections(q: dict) -> Dict[str, Any]:
    rc, out, _ = run(["ss", "-H", "-tnp", "state", "established"], 15)
    rows = []
    for ln in out.splitlines():
        f = ln.split()
        if len(f) >= 4:
            m = re.search(r'users:\(\("([^"]+)",pid=(\d+)', ln)
            rows.append({"local": f[2], "remote": f[3], "process": m.group(1) if m else ""})
    return {"connections": rows[:500], "count": len(rows)}


def interfaces(q: dict) -> Dict[str, Any]:
    rc, out, _ = run(["ip", "-j", "addr"], 10)
    ifs = []
    try:
        for i in json.loads(out):
            ifs.append({"name": i.get("ifname"), "state": i.get("operstate"), "mac": i.get("address", ""), "mtu": i.get("mtu"),
                        "addrs": [f"{a['local']}/{a['prefixlen']}" for a in i.get("addr_info", [])]})
    except (ValueError, KeyError, TypeError):
        pass
    stats = {}
    try:
        with open("/proc/net/dev", encoding="utf-8") as f:
            for ln in f.read().splitlines()[2:]:
                n, _, d = ln.partition(":")
                v = d.split()
                if len(v) >= 16:
                    stats[n.strip()] = {"rx": int(v[0]), "rx_pk": int(v[1]), "rx_err": int(v[2]), "tx": int(v[8]), "tx_pk": int(v[9]), "tx_err": int(v[10])}
    except OSError:
        pass
    for i in ifs:
        i.update(stats.get(i["name"], {}))
    rc, route, _ = run(["ip", "route", "show", "default"], 5)
    dns = []
    try:
        with open("/etc/resolv.conf", encoding="utf-8") as f:
            dns = [l.split()[1] for l in f if l.startswith("nameserver") and len(l.split()) > 1]
    except OSError:
        pass
    return {"interfaces": ifs, "route": route.strip(), "dns": dns, "hostname": socket.gethostname()}


def ufw_status(q: dict) -> Dict[str, Any]:
    rc, out, err = run(["ufw", "status", "numbered"], 15)
    if rc == 127:
        return {"installed": False}
    if rc != 0:
        raise ApiError((err or out).strip() or "ufw вернул ошибку", 500)
    active = "Status: active" in out
    rules = []
    for ln in out.splitlines():
        m = re.match(r"^\[\s*(\d+)\]\s+(.*?)\s{2,}(ALLOW|DENY|REJECT|LIMIT)(?:\s+(IN|OUT|FWD))?\s+(.*)$", ln.strip())
        if m:
            rules.append({"n": int(m.group(1)), "to": m.group(2).strip(), "action": m.group(3), "dir": m.group(4) or "IN", "from": m.group(5).strip()})
    rc, v, _ = run(["ufw", "status", "verbose"], 10)
    default = next((l for l in v.splitlines() if l.startswith("Default:")), "")
    return {"installed": True, "active": active, "rules": rules, "default": default, "raw": out}


PORT_RE = re.compile(r"^\d{1,5}(:\d{1,5})?(/(tcp|udp))?$")


def ufw_action(body: dict, ctx) -> Dict[str, Any]:
    act = need(body, "action")
    if act in ("allow", "deny", "limit", "reject"):
        port = need(body, "port")
        if not PORT_RE.match(port):
            raise ApiError("Порт: число, диапазон 1000:2000 или с протоколом, например 443/tcp.")
        cmd = ["ufw", act, port]
        src = opt(body, "from")
        if src:
            if not re.match(r"^[0-9a-fA-F:./]+$", src):
                raise ApiError("Некорректный адрес источника.")
            cmd = ["ufw", act, "from", src, "to", "any", "port", port.split("/")[0]] + (["proto", port.split("/")[1]] if "/" in port else [])
    elif act == "delete":
        n = to_int(body.get("n"), "n", 1, 9999)
        cmd = ["ufw", "--force", "delete", str(n)]
    elif act in ("enable", "disable", "reload"):
        if act == "enable":
            # перед включением убеждаемся, что SSH не будет отрезан
            rc, out, _ = run(["ss", "-H", "-tlpn"], 10)
            ssh_ports = sorted({ln.split()[3].rpartition(":")[2] for ln in out.splitlines() if "sshd" in ln and len(ln.split()) > 3})
            for p in ssh_ports or ["22"]:
                run(["ufw", "allow", f"{p}/tcp"], 10)
        cmd = ["ufw", "--force", act]
    else:
        raise ApiError("Неизвестное действие.")
    rc, out, err = run(cmd, 30)
    ctx.audit("ufw", " ".join(cmd[1:]))
    if rc:
        raise ApiError((err or out).strip() or "ufw вернул ошибку", 500)
    return {"ok": True, "output": out.strip()}


def ping(body: dict, ctx) -> Dict[str, Any]:
    host = need(body, "host")
    if not re.match(r"^[A-Za-z0-9.\-:]{1,253}$", host):
        raise ApiError("Некорректное имя узла.")
    rc, out, err = run(["ping", "-c", "4", "-W", "2", host], 20)
    return {"output": out or err, "ok": rc == 0}


def dns_lookup(body: dict, ctx) -> Dict[str, Any]:
    host = need(body, "host")
    if not re.match(r"^[A-Za-z0-9.\-]{1,253}$", host):
        raise ApiError("Некорректное имя.")
    try:
        infos = sorted({i[4][0] for i in socket.getaddrinfo(host, None)})
    except OSError as exc:
        return {"ok": False, "output": f"Не удалось разрешить имя: {exc}"}
    return {"ok": True, "output": "\n".join(infos)}


GET = {"ports": ports, "connections": connections, "interfaces": interfaces, "ufw": ufw_status}
POST = {"ufw": ufw_action, "ping": ping, "dns": dns_lookup}
