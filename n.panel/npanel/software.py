"""Программы и обновления: apt (список обновлений, установленные пакеты, поиск) и nginx-сайты."""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List

from . import shell
from .util import ApiError, need, opt, run

PKG_RE = re.compile(r"^[a-z0-9][a-z0-9+.\-:]{0,100}$")


def upgradable(q: dict) -> Dict[str, Any]:
    rc, out, err = run(["apt", "list", "--upgradable"], 60)
    if rc == 127:
        raise ApiError("Нет apt: панель обновлений работает на Debian и Ubuntu.", 501)
    rows = []
    for ln in out.splitlines():
        m = re.match(r"^(\S+?)/(\S+)\s+(\S+)\s+(\S+)\s+\[upgradable from: (\S+)\]", ln)
        if m:
            rows.append({"name": m.group(1), "repo": m.group(2), "new": m.group(3), "arch": m.group(4), "old": m.group(5),
                         "security": "security" in m.group(2)})
    reboot = os.path.exists("/var/run/reboot-required")
    return {"packages": rows, "security": len([r for r in rows if r["security"]]), "reboot_required": reboot}


def installed(q: dict) -> Dict[str, Any]:
    needle = opt(q, "q").lower()
    rc, out, _ = run(["dpkg-query", "-W", "-f", "${Package}\t${Version}\t${Installed-Size}\t${binary:Summary}\n"], 30)
    rows = []
    for ln in out.splitlines():
        f = ln.split("\t")
        if len(f) >= 4 and (not needle or needle in f[0].lower() or needle in f[3].lower()):
            rows.append({"name": f[0], "version": f[1], "size": int(f[2] or 0) * 1024, "desc": f[3]})
    return {"packages": rows[:1500], "total": len(rows)}


def search(q: dict) -> Dict[str, Any]:
    needle = need(q, "q")
    if not re.match(r"^[\w.+\- ]{2,60}$", needle):
        raise ApiError("Слишком короткий или странный запрос.")
    rc, out, _ = run(["apt-cache", "search", needle], 30)
    rows = []
    for ln in out.splitlines()[:200]:
        n, _, d = ln.partition(" - ")
        rows.append({"name": n.strip(), "desc": d.strip()})
    return {"packages": rows}


def apt_job(body: dict, ctx) -> Dict[str, Any]:
    act = need(body, "action")
    pk = [p for p in (body.get("packages") or []) if isinstance(p, str)]
    for p in pk:
        if not PKG_RE.match(p):
            raise ApiError(f"Некорректное имя пакета: {p}")
    lock = "while fuser /var/lib/dpkg/lock-frontend >/dev/null 2>&1; do echo 'Жду, пока другая программа закончит работу с пакетами…'; sleep 3; done; "
    base = "DEBIAN_FRONTEND=noninteractive apt-get -y -o Dpkg::Options::=--force-confold "
    if act == "update":
        cmd = base + "update"
    elif act == "upgrade":
        cmd = base + "update && " + base + "upgrade"
    elif act == "dist-upgrade":
        cmd = base + "update && " + base + "dist-upgrade"
    elif act in ("install", "remove", "purge") and pk:
        cmd = f"{base}{act} {' '.join(pk)}"
    elif act == "autoremove":
        cmd = base + "autoremove"
    else:
        raise ApiError("Неизвестное действие или не указаны пакеты.")
    job = shell.start(lock + cmd, "/", f"apt {act}", timeout=3600)
    ctx.audit("apt", f"{act} {' '.join(pk)}")
    return {"id": job.id}


# ── nginx ────────────────────────────────────────────────────────────────────
NG_AV, NG_EN = "/etc/nginx/sites-available", "/etc/nginx/sites-enabled"
SITE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,100}$")


def nginx_sites(q: dict) -> Dict[str, Any]:
    if not os.path.isdir(NG_AV) and not os.path.isdir("/etc/nginx"):
        return {"installed": False, "sites": []}
    sites = []
    names = set(os.listdir(NG_AV)) if os.path.isdir(NG_AV) else set()
    enabled = set(os.listdir(NG_EN)) if os.path.isdir(NG_EN) else set()
    for n in sorted(names | enabled):
        p = os.path.join(NG_AV, n) if n in names else os.path.join(NG_EN, n)
        text = ""
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                text = f.read(30000)
        except OSError:
            pass
        sn = re.findall(r"server_name\s+([^;]+);", text)
        sites.append({"name": n, "enabled": n in enabled, "path": p, "server_names": " ".join(sn).split()[:8],
                      "listen": sorted(set(re.findall(r"listen\s+([^;]+);", text)))[:6], "ssl": "ssl_certificate" in text,
                      "root": (re.findall(r"^\s*root\s+([^;]+);", text, re.M) or [""])[0]})
    rc, out, err = run(["nginx", "-t"], 15)
    return {"installed": rc != 127, "sites": sites, "test": (out + err).strip(), "test_ok": rc == 0}


def nginx_action(body: dict, ctx) -> Dict[str, Any]:
    act = need(body, "action")
    if act in ("enable", "disable"):
        n = need(body, "name")
        if not SITE_RE.match(n):
            raise ApiError("Некорректное имя сайта.")
        link = os.path.join(NG_EN, n)
        if act == "enable":
            if not os.path.isfile(os.path.join(NG_AV, n)):
                raise ApiError("Нет такого сайта в sites-available.", 404)
            if not os.path.lexists(link):
                os.symlink(os.path.join(NG_AV, n), link)
        elif os.path.lexists(link):
            os.unlink(link)
        rc, out, err = run(["nginx", "-t"], 15)
        if rc:
            # откат: не оставляем сломанную конфигурацию
            if act == "enable" and os.path.lexists(link):
                os.unlink(link)
            elif act == "disable" and not os.path.lexists(link) and os.path.isfile(os.path.join(NG_AV, n)):
                os.symlink(os.path.join(NG_AV, n), link)
            raise ApiError("Проверка nginx не прошла, изменение отменено:\n" + (err or out).strip(), 409)
        ctx.audit("nginx-site", f"{act} {n}")
        return {"ok": True, "note": "Чтобы применить, перезагрузите конфигурацию nginx."}
    if act == "test":
        rc, out, err = run(["nginx", "-t"], 15)
        return {"ok": rc == 0, "output": (out + err).strip()}
    if act == "reload":
        rc, out, err = run(["nginx", "-t"], 15)
        if rc:
            raise ApiError("Конфигурация с ошибкой, перезагрузка отменена:\n" + (err or out).strip(), 409)
        rc, out, err = run(["systemctl", "reload", "nginx"], 30)
        ctx.audit("nginx-reload", str(rc))
        if rc:
            raise ApiError((err or out).strip() or "reload не удался", 500)
        return {"ok": True}
    raise ApiError("Неизвестное действие.")


GET = {"upgradable": upgradable, "installed": installed, "search": search, "nginx": nginx_sites}
POST = {"apt": apt_job, "nginx": nginx_action}
