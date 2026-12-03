"""Пользователи и группы системы, пароли и ключи SSH."""
from __future__ import annotations

import grp
import os
import pwd
import re
import time
from typing import Any, Dict, List

from . import config
from .util import ApiError, need, opt, run

NAME_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
ADMIN_GROUPS = ("sudo", "wheel", "admin")
SHELLS_NOLOGIN = ("/usr/sbin/nologin", "/sbin/nologin", "/bin/false", "/usr/bin/false")


def _shadow() -> Dict[str, Dict[str, str]]:
    out = {}
    try:
        with open("/etc/shadow", encoding="utf-8") as f:
            for ln in f:
                p = ln.rstrip("\n").split(":")
                if len(p) >= 8:
                    out[p[0]] = {"hash": p[1], "changed": p[2], "max": p[4], "expire": p[7]}
    except OSError:
        pass
    return out


def _group_members() -> Dict[str, List[str]]:
    res: Dict[str, List[str]] = {}
    for g in grp.getgrall():
        for m in g.gr_mem:
            res.setdefault(m, []).append(g.gr_name)
    return res


def _last_logins() -> Dict[str, str]:
    rc, out, _ = run(["lastlog"], 10)
    res = {}
    for ln in out.splitlines()[1:]:
        f = ln.split(None, 1)
        if len(f) == 2:
            res[f[0]] = "никогда" if "Never" in f[1] or "**" in f[1] else re.sub(r"\s{2,}", " ", f[1].strip())
    return res


def list_all(q: dict) -> Dict[str, Any]:
    sh, gm, ll = _shadow(), _group_members(), _last_logins()
    users = []
    for p in pwd.getpwall():
        extra = gm.get(p.pw_name, [])
        prim = grp.getgrgid(p.pw_gid).gr_name if p.pw_gid in [g.gr_gid for g in grp.getgrall()] else str(p.pw_gid)
        s = sh.get(p.pw_name, {})
        h = s.get("hash", "")
        locked = h.startswith(("!", "*")) if h else False
        users.append({"name": p.pw_name, "uid": p.pw_uid, "gid": p.pw_gid, "group": prim, "groups": sorted(set(extra + [prim])), "home": p.pw_dir,
                      "shell": p.pw_shell, "comment": p.pw_gecos.split(",")[0], "system": p.pw_uid < 1000 and p.pw_uid != 0,
                      "login": p.pw_shell not in SHELLS_NOLOGIN, "locked": locked, "nopass": h == "",
                      "admin": p.pw_uid == 0 or any(g in ADMIN_GROUPS for g in extra + [prim]), "last": ll.get(p.pw_name, ""),
                      "home_exists": os.path.isdir(p.pw_dir), "has_keys": os.path.isfile(os.path.join(p.pw_dir, ".ssh", "authorized_keys"))})
    users.sort(key=lambda u: (u["system"], u["uid"]))
    groups = [{"name": g.gr_name, "gid": g.gr_gid, "members": list(g.gr_mem), "system": g.gr_gid < 1000 and g.gr_gid != 0}
              for g in sorted(grp.getgrall(), key=lambda g: g.gr_gid)]
    shells = []
    try:
        with open("/etc/shells", encoding="utf-8") as f:
            shells = [l.strip() for l in f if l.startswith("/")]
    except OSError:
        pass
    return {"users": users, "groups": groups, "shells": shells}


def _name(n: str) -> str:
    if not NAME_RE.match(n):
        raise ApiError("Имя: латиница в нижнем регистре, цифры, «_» и «-», до 32 символов, не с цифры.")
    return n


def _user(n: str):
    try:
        return pwd.getpwnam(n)
    except KeyError:
        raise ApiError("Нет такого пользователя.", 404)


def _admins() -> List[str]:
    out = set()
    for g in ADMIN_GROUPS:
        try:
            out.update(grp.getgrnam(g).gr_mem)
        except KeyError:
            pass
    return sorted(out)


def _fail(rc: int, out: str, err: str) -> None:
    if rc:
        raise ApiError((err or out).strip() or f"Команда завершилась с кодом {rc}", 500)


def create(body: dict, ctx) -> Dict[str, Any]:
    name = _name(need(body, "name"))
    try:
        pwd.getpwnam(name)
        raise ApiError("Такой пользователь уже есть.", 409)
    except KeyError:
        pass
    shell = opt(body, "shell", "/bin/bash")
    cmd = ["useradd", "-m", "-s", shell]
    if opt(body, "comment"):
        cmd += ["-c", opt(body, "comment")[:100].replace(":", " ").replace("\n", " ")]
    groups = [g for g in (body.get("groups") or []) if isinstance(g, str)]
    for g in groups:
        try:
            grp.getgrnam(g)
        except KeyError:
            raise ApiError(f"Нет группы {g}.")
    if body.get("admin"):
        ag = next((g for g in ADMIN_GROUPS if g in [x.gr_name for x in grp.getgrall()]), None)
        if ag and ag not in groups:
            groups.append(ag)
    if groups:
        cmd += ["-G", ",".join(groups)]
    rc, out, err = run(cmd + [name], 30)
    _fail(rc, out, err)
    pw = opt(body, "password")
    if pw:
        rc, out, err = run(["chpasswd"], 15, inp=f"{name}:{pw}\n")
        _fail(rc, out, err)
    else:
        run(["passwd", "-l", name], 10)
    ctx.audit("user-create", f"{name} groups={groups}")
    return {"ok": True}


def set_password(body: dict, ctx) -> Dict[str, Any]:
    name = _user(need(body, "name")).pw_name
    pw = need(body, "password")
    if len(pw) < 8:
        raise ApiError("Пароль короче 8 символов.")
    rc, out, err = run(["chpasswd"], 15, inp=f"{name}:{pw}\n")
    _fail(rc, out, err)
    ctx.audit("user-passwd", name)
    return {"ok": True}


def lock(body: dict, ctx) -> Dict[str, Any]:
    u = _user(need(body, "name"))
    if u.pw_uid == 0 and body.get("lock", True):
        raise ApiError("Администратора root блокировать нельзя.", 403)
    if body.get("lock", True) and u.pw_name in _admins() and len(_admins()) <= 1:
        raise ApiError("Это единственный администратор: блокировка закроет доступ к sudo.", 403)
    rc, out, err = run(["usermod", "-L" if body.get("lock", True) else "-U", u.pw_name], 15)
    _fail(rc, out, err)
    if body.get("lock", True):
        run(["chage", "-E", "-1", u.pw_name], 5)
    ctx.audit("user-lock" if body.get("lock", True) else "user-unlock", u.pw_name)
    return {"ok": True}


def delete(body: dict, ctx) -> Dict[str, Any]:
    u = _user(need(body, "name"))
    if u.pw_uid < 1000:
        raise ApiError("Системных пользователей удалять нельзя.", 403)
    if u.pw_name in _admins() and len(_admins()) <= 1:
        raise ApiError("Это последний администратор: удаление закроет доступ к sudo.", 403)
    rc, out, _ = run(["pgrep", "-u", str(u.pw_uid)], 5)
    if rc == 0 and out.strip():
        raise ApiError(f"У пользователя есть запущенные процессы ({len(out.split())} шт.). Завершите их или заблокируйте вход.", 409)
    remove_home = bool(body.get("remove_home"))
    if remove_home:
        home = os.path.realpath(u.pw_dir)
        if not home.startswith("/home/") or home == "/home":
            raise ApiError("Домашняя папка вне /home: удалите её вручную через «Файлы».", 403)
        if body.get("archive", True) and os.path.isdir(home):
            d = os.path.join(config.data_dir(), "removed-users")
            os.makedirs(d, mode=0o700, exist_ok=True)
            arc = os.path.join(d, f"{u.pw_name}-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz")
            rc, o, e = run(["tar", "-czf", arc, "-C", "/home", os.path.basename(home)], 600)
            _fail(rc, o, e)
            os.chmod(arc, 0o600)
    rc, out, err = run(["userdel"] + (["-r"] if remove_home else []) + [u.pw_name], 60)
    _fail(rc, out, err)
    ctx.audit("user-delete", f"{u.pw_name} home={'удалена' if remove_home else 'оставлена'}")
    return {"ok": True}


def modify(body: dict, ctx) -> Dict[str, Any]:
    u = _user(need(body, "name"))
    if u.pw_uid == 0 and ("shell" in body):
        raise ApiError("Оболочку root менять нельзя.", 403)
    if "shell" in body:
        sh = opt(body, "shell")
        if sh not in analyse_shells():
            raise ApiError("Такой оболочки нет в /etc/shells.")
        rc, out, err = run(["usermod", "-s", sh, u.pw_name], 15)
        _fail(rc, out, err)
    if "comment" in body:
        rc, out, err = run(["usermod", "-c", opt(body, "comment")[:100].replace(":", " ").replace("\n", " "), u.pw_name], 15)
        _fail(rc, out, err)
    ctx.audit("user-modify", u.pw_name)
    return {"ok": True}


def analyse_shells() -> List[str]:
    try:
        with open("/etc/shells", encoding="utf-8") as f:
            return [l.strip() for l in f if l.startswith("/")] + list(SHELLS_NOLOGIN)
    except OSError:
        return list(SHELLS_NOLOGIN)


def group_member(body: dict, ctx) -> Dict[str, Any]:
    u, g = _user(need(body, "name")).pw_name, need(body, "group")
    try:
        grp.getgrnam(g)
    except KeyError:
        raise ApiError("Нет такой группы.", 404)
    add = bool(body.get("add", True))
    if not add and g in ADMIN_GROUPS and u in _admins() and len(_admins()) <= 1:
        raise ApiError("Это последний администратор: нельзя убрать его из группы администраторов.", 403)
    rc, out, err = run(["gpasswd", "-a" if add else "-d", u, g], 15)
    _fail(rc, out, err)
    ctx.audit("group-member", f"{'+' if add else '-'}{u} {g}")
    return {"ok": True}


def group_create(body: dict, ctx) -> Dict[str, Any]:
    g = _name(need(body, "name"))
    rc, out, err = run(["groupadd", g], 15)
    _fail(rc, out, err)
    ctx.audit("group-create", g)
    return {"ok": True}


def group_delete(body: dict, ctx) -> Dict[str, Any]:
    g = need(body, "name")
    try:
        gr = grp.getgrnam(g)
    except KeyError:
        raise ApiError("Нет такой группы.", 404)
    if gr.gr_gid < 1000:
        raise ApiError("Системные группы удалять нельзя.", 403)
    if gr.gr_mem:
        raise ApiError("В группе есть участники: сначала уберите их.", 409)
    if any(p.pw_gid == gr.gr_gid for p in pwd.getpwall()):
        raise ApiError("Это основная группа какого-то пользователя.", 409)
    rc, out, err = run(["groupdel", g], 15)
    _fail(rc, out, err)
    ctx.audit("group-delete", g)
    return {"ok": True}


def _keys_path(name: str) -> str:
    return os.path.join(_user(name).pw_dir, ".ssh", "authorized_keys")


def keys_get(q: dict) -> Dict[str, Any]:
    p = _keys_path(need(q, "name"))
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        text = ""
    return {"path": p, "text": text}


KEY_RE = re.compile(r"^(?:[^\s]+\s+)?(ssh-(?:rsa|ed25519|dss)|ecdsa-sha2-\S+|sk-\S+)\s+[A-Za-z0-9+/=]+(?:\s+.*)?$")


def keys_set(body: dict, ctx) -> Dict[str, Any]:
    u = _user(need(body, "name"))
    text = body.get("text", "")
    lines = [l.rstrip() for l in str(text).splitlines() if l.strip() and not l.lstrip().startswith("#")]
    for l in lines:
        if not KEY_RE.match(l):
            raise ApiError(f"Не похоже на публичный ключ SSH: {l[:60]}")
    d = os.path.join(u.pw_dir, ".ssh")
    os.makedirs(d, mode=0o700, exist_ok=True)
    p = os.path.join(d, "authorized_keys")
    with open(p, "w", encoding="utf-8") as f:
        f.write(str(text).rstrip("\n") + "\n" if lines else "")
    os.chmod(p, 0o600)
    for t in (d, p):
        os.chown(t, u.pw_uid, u.pw_gid)
    ctx.audit("ssh-keys", f"{u.pw_name}: {len(lines)} шт.")
    return {"ok": True, "count": len(lines)}


GET = {"list": list_all, "keys": keys_get}
POST = {"create": create, "password": set_password, "lock": lock, "delete": delete, "modify": modify, "group_member": group_member,
        "group_create": group_create, "group_delete": group_delete, "keys": keys_set}
