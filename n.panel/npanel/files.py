"""Файловые операции панели: просмотр, правка, копирование, права, архивы, корзина, поиск."""
from __future__ import annotations

import grp
import json
import mimetypes
import os
import pwd
import shutil
import stat as st
import tarfile
import time
import zipfile
from typing import Any, Dict, List

from . import config
from .util import ApiError, need, opt, run, to_int

PROTECTED = {"/", "/bin", "/boot", "/dev", "/etc", "/home", "/lib", "/lib32", "/lib64", "/opt", "/proc", "/root", "/run",
             "/sbin", "/srv", "/sys", "/usr", "/var", "/usr/bin", "/usr/lib", "/usr/sbin", "/var/lib", "/var/log", "/etc/ssh"}
MAX_EDIT = 2 * 1024 * 1024
PLACES = [("Корень", "/"), ("Домашние папки", "/home"), ("Сайты", "/var/www"), ("Настройки", "/etc"), ("Журналы", "/var/log"),
          ("Программы", "/opt"), ("Данные служб", "/srv"), ("Временные", "/tmp"), ("Администратор", "/root")]


def norm(path: str) -> str:
    if not path or "\0" in path:
        raise ApiError("Некорректный путь.")
    p = os.path.normpath(os.path.join("/", path))
    return p


def _trash_dir() -> str:
    return os.path.join(config.data_dir(), "trash")


def _guard(path: str, what: str) -> None:
    p = norm(path)
    real = os.path.realpath(p)
    if p in PROTECTED or real in PROTECTED:
        raise ApiError(f"Системную папку {p} нельзя {what}.", 403)
    if real.startswith(_trash_dir() + os.sep) and what == "удалить":
        return


def rwx(mode: int) -> str:
    kind = "d" if st.S_ISDIR(mode) else "l" if st.S_ISLNK(mode) else "-"
    s = ""
    for who, (r, w, x) in enumerate(((st.S_IRUSR, st.S_IWUSR, st.S_IXUSR), (st.S_IRGRP, st.S_IWGRP, st.S_IXGRP), (st.S_IROTH, st.S_IWOTH, st.S_IXOTH))):
        s += ("r" if mode & r else "-") + ("w" if mode & w else "-") + ("x" if mode & x else "-")
    if mode & st.S_ISUID:
        s = s[:2] + ("s" if s[2] == "x" else "S") + s[3:]
    if mode & st.S_ISGID:
        s = s[:5] + ("s" if s[5] == "x" else "S") + s[6:]
    if mode & st.S_ISVTX:
        s = s[:8] + ("t" if s[8] == "x" else "T")
    return kind + s


def _owner(uid: int, gid: int) -> Dict[str, str]:
    try:
        u = pwd.getpwuid(uid).pw_name
    except KeyError:
        u = str(uid)
    try:
        g = grp.getgrgid(gid).gr_name
    except KeyError:
        g = str(gid)
    return {"user": u, "group": g}


def entry(path: str, name: str) -> Dict[str, Any]:
    full = os.path.join(path, name)
    try:
        lst = os.lstat(full)
    except OSError as exc:
        return {"name": name, "type": "broken", "error": str(exc), "size": 0, "mtime": 0, "mode": "", "perm": ""}
    kind, target = "file", ""
    if st.S_ISLNK(lst.st_mode):
        try:
            target = os.readlink(full)
        except OSError:
            pass
        try:
            kind = "dir" if os.path.isdir(full) else "file"
        except OSError:
            kind = "file"
        link = True
    else:
        link = False
        kind = "dir" if st.S_ISDIR(lst.st_mode) else "file" if st.S_ISREG(lst.st_mode) else "special"
    o = _owner(lst.st_uid, lst.st_gid)
    return {"name": name, "type": kind, "link": link, "target": target, "size": lst.st_size if kind != "dir" else 0,
            "mtime": int(lst.st_mtime), "mode": rwx(lst.st_mode), "perm": format(st.S_IMODE(lst.st_mode), "04o"),
            "user": o["user"], "group": o["group"], "hidden": name.startswith(".")}


def list_dir(q: dict) -> Dict[str, Any]:
    path = norm(opt(q, "path", "/"))
    if not os.path.isdir(path):
        raise ApiError("Папка не найдена или это не папка.", 404)
    try:
        names = os.listdir(path)
    except PermissionError:
        raise ApiError("Нет доступа к папке.", 403)
    items = [entry(path, n) for n in names]
    items.sort(key=lambda e: (e["type"] != "dir", e["name"].lower()))
    parent = os.path.dirname(path) if path != "/" else None
    try:
        sv = os.statvfs(path)
        free = {"free": sv.f_bavail * sv.f_frsize, "total": sv.f_blocks * sv.f_frsize}
    except OSError:
        free = {}
    return {"path": path, "parent": parent, "items": items, "places": [{"title": t, "path": p} for t, p in PLACES if os.path.isdir(p)],
            "space": free, "writable": os.access(path, os.W_OK)}


def _dir_size(path: str, budget: float = 4.0) -> Dict[str, Any]:
    total = files = dirs = 0
    t0 = time.time()
    done = True
    for root, ds, fs in os.walk(path, followlinks=False):
        dirs += len(ds)
        for f in fs:
            files += 1
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
        if time.time() - t0 > budget:
            done = False
            break
    return {"size": total, "files": files, "dirs": dirs, "complete": done}


def stat_path(q: dict) -> Dict[str, Any]:
    path = norm(need(q, "path"))
    if not os.path.lexists(path):
        raise ApiError("Не найдено.", 404)
    e = entry(os.path.dirname(path) or "/", os.path.basename(path) or "/")
    e["path"] = path
    if e["type"] == "dir":
        e.update(_dir_size(path))
    else:
        e["mime"] = mimetypes.guess_type(path)[0] or "application/octet-stream"
    try:
        s = os.lstat(path)
        e["atime"], e["ctime"], e["inode"], e["links"] = int(s.st_atime), int(s.st_ctime), s.st_ino, s.st_nlink
    except OSError:
        pass
    return e


def read_file(q: dict) -> Dict[str, Any]:
    path = norm(need(q, "path"))
    if not os.path.isfile(path):
        raise ApiError("Файл не найден.", 404)
    size = os.path.getsize(path)
    if size > MAX_EDIT:
        raise ApiError(f"Файл больше {MAX_EDIT // 1048576} МБ: откройте его скачиванием или просмотрите хвост в «Журналах».", 413)
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except PermissionError:
        raise ApiError("Нет доступа к файлу.", 403)
    if b"\0" in raw:
        return {"path": path, "binary": True, "size": size, "mtime": int(os.path.getmtime(path))}
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return {"path": path, "binary": True, "size": size, "mtime": int(os.path.getmtime(path)), "note": "не UTF-8"}
    return {"path": path, "content": text, "size": size, "mtime": os.path.getmtime(path), "binary": False,
            "writable": os.access(path, os.W_OK), "crlf": "\r\n" in text}


def _backup(path: str) -> None:
    try:
        if os.path.isfile(path) and os.path.getsize(path) <= MAX_EDIT:
            d = os.path.join(config.data_dir(), "file-backups")
            os.makedirs(d, exist_ok=True)
            shutil.copy2(path, os.path.join(d, f"{time.strftime('%Y%m%d-%H%M%S')}__{path.strip('/').replace('/', '__')}"))
            items = sorted(os.listdir(d))
            for old in items[:-200]:
                os.unlink(os.path.join(d, old))
    except OSError:
        pass


def write_file(body: dict, ctx) -> Dict[str, Any]:
    path = norm(need(body, "path"))
    content = body.get("content")
    if not isinstance(content, str):
        raise ApiError("Нет содержимого.")
    if len(content.encode("utf-8")) > MAX_EDIT:
        raise ApiError("Слишком большой файл для правки.", 413)
    exists = os.path.exists(path)
    if os.path.isdir(path):
        raise ApiError("Это папка.")
    exp = body.get("expect_mtime")
    if exists and exp is not None and abs(os.path.getmtime(path) - float(exp)) > 0.001 and not body.get("force"):
        raise ApiError("Файл изменился на сервере после открытия. Сохраните копию и откройте заново (или сохраните принудительно).", 409)
    parent = os.path.dirname(path)
    if not os.path.isdir(parent):
        raise ApiError("Нет такой папки.", 404)
    mode = uid = gid = None
    if exists:
        s = os.stat(path)
        mode, uid, gid = st.S_IMODE(s.st_mode), s.st_uid, s.st_gid
        _backup(path)
    tmp = os.path.join(parent, f".{os.path.basename(path)}.npanel-tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write(content)
        if mode is not None:
            os.chmod(tmp, mode)
            try:
                os.chown(tmp, uid, gid)
            except OSError:
                pass
        os.replace(tmp, path)
    except PermissionError:
        raise ApiError("Нет прав на запись.", 403)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
    ctx.audit("write", path)
    return {"ok": True, "mtime": os.path.getmtime(path), "size": os.path.getsize(path)}


def _check_name(name: str) -> str:
    if not name or name in (".", "..") or "/" in name or "\0" in name or len(name.encode()) > 255:
        raise ApiError("Некорректное имя (без «/», не длиннее 255 байт).")
    return name


def mkdir(body: dict, ctx) -> Dict[str, Any]:
    p = os.path.join(norm(need(body, "path")), _check_name(need(body, "name")))
    if os.path.lexists(p):
        raise ApiError("Такое имя уже есть.", 409)
    try:
        os.makedirs(p)
    except PermissionError:
        raise ApiError("Нет прав на создание.", 403)
    ctx.audit("mkdir", p)
    return {"ok": True, "path": p}


def newfile(body: dict, ctx) -> Dict[str, Any]:
    p = os.path.join(norm(need(body, "path")), _check_name(need(body, "name")))
    if os.path.lexists(p):
        raise ApiError("Такое имя уже есть.", 409)
    try:
        open(p, "x").close()
    except PermissionError:
        raise ApiError("Нет прав на создание.", 403)
    ctx.audit("newfile", p)
    return {"ok": True, "path": p}


def rename(body: dict, ctx) -> Dict[str, Any]:
    src = norm(need(body, "path"))
    _guard(src, "переименовать")
    dst = os.path.join(os.path.dirname(src), _check_name(need(body, "name")))
    if not os.path.lexists(src):
        raise ApiError("Не найдено.", 404)
    if os.path.lexists(dst):
        raise ApiError("Такое имя уже есть.", 409)
    try:
        os.rename(src, dst)
    except PermissionError:
        raise ApiError("Нет прав.", 403)
    ctx.audit("rename", f"{src} -> {dst}")
    return {"ok": True, "path": dst}


def _free_name(dst: str) -> str:
    if not os.path.lexists(dst):
        return dst
    base, ext = os.path.splitext(dst)
    n = 1
    while True:
        cand = f"{base} (копия{'' if n == 1 else ' ' + str(n)}){ext}"
        if not os.path.lexists(cand):
            return cand
        n += 1


def _paths(body: dict) -> List[str]:
    ps = body.get("paths") or ([body["path"]] if body.get("path") else [])
    if not isinstance(ps, list) or not ps:
        raise ApiError("Не выбрано ни одного элемента.")
    return [norm(str(p)) for p in ps][:2000]


def copy(body: dict, ctx) -> Dict[str, Any]:
    dest = norm(need(body, "dest"))
    if not os.path.isdir(dest):
        raise ApiError("Папка назначения не найдена.", 404)
    done = []
    for src in _paths(body):
        if not os.path.lexists(src):
            raise ApiError(f"Не найдено: {src}", 404)
        if os.path.isdir(src) and (dest + os.sep).startswith(os.path.realpath(src) + os.sep):
            raise ApiError("Нельзя копировать папку внутрь себя.")
        dst = _free_name(os.path.join(dest, os.path.basename(src)))
        try:
            if os.path.isdir(src) and not os.path.islink(src):
                shutil.copytree(src, dst, symlinks=True)
            else:
                shutil.copy2(src, dst, follow_symlinks=False)
        except PermissionError:
            raise ApiError(f"Нет прав: {src}", 403)
        except OSError as exc:
            raise ApiError(f"Не удалось скопировать {src}: {exc.strerror or exc}")
        done.append(dst)
    ctx.audit("copy", f"{len(done)} шт. -> {dest}")
    return {"ok": True, "paths": done}


def move(body: dict, ctx) -> Dict[str, Any]:
    dest = norm(need(body, "dest"))
    if not os.path.isdir(dest):
        raise ApiError("Папка назначения не найдена.", 404)
    done = []
    for src in _paths(body):
        _guard(src, "переместить")
        if not os.path.lexists(src):
            raise ApiError(f"Не найдено: {src}", 404)
        if os.path.isdir(src) and (dest + os.sep).startswith(os.path.realpath(src) + os.sep):
            raise ApiError("Нельзя переместить папку внутрь себя.")
        dst = _free_name(os.path.join(dest, os.path.basename(src)))
        try:
            shutil.move(src, dst)
        except PermissionError:
            raise ApiError(f"Нет прав: {src}", 403)
        except OSError as exc:
            raise ApiError(f"Не удалось переместить {src}: {exc.strerror or exc}")
        done.append(dst)
    ctx.audit("move", f"{len(done)} шт. -> {dest}")
    return {"ok": True, "paths": done}


def delete(body: dict, ctx) -> Dict[str, Any]:
    permanent = bool(body.get("permanent"))
    n = 0
    for p in _paths(body):
        _guard(p, "удалить")
        if not os.path.lexists(p):
            continue
        try:
            if permanent:
                if os.path.isdir(p) and not os.path.islink(p):
                    shutil.rmtree(p)
                else:
                    os.unlink(p)
            else:
                tid = f"{int(time.time())}-{os.urandom(3).hex()}"
                d = os.path.join(_trash_dir(), tid)
                os.makedirs(d, mode=0o700)
                shutil.move(p, os.path.join(d, "item"))
                with open(os.path.join(d, "meta.json"), "w", encoding="utf-8") as f:
                    json.dump({"orig": p, "name": os.path.basename(p), "ts": int(time.time())}, f, ensure_ascii=False)
        except PermissionError:
            raise ApiError(f"Нет прав: {p}", 403)
        except OSError as exc:
            raise ApiError(f"Не удалось удалить {p}: {exc.strerror or exc}")
        n += 1
    ctx.audit("delete" if not permanent else "delete-permanent", f"{n} шт.: {', '.join(_paths(body))[:300]}")
    return {"ok": True, "count": n}


def trash_list(q: dict) -> Dict[str, Any]:
    out = []
    try:
        ids = sorted(os.listdir(_trash_dir()), reverse=True)
    except OSError:
        ids = []
    for tid in ids:
        try:
            with open(os.path.join(_trash_dir(), tid, "meta.json"), encoding="utf-8") as f:
                m = json.load(f)
            item = os.path.join(_trash_dir(), tid, "item")
            size = _dir_size(item, 1.0)["size"] if os.path.isdir(item) else os.lstat(item).st_size
            out.append({"id": tid, "name": m.get("name"), "orig": m.get("orig"), "ts": m.get("ts"), "size": size,
                        "dir": os.path.isdir(item)})
        except (OSError, ValueError):
            continue
    return {"items": out}


def trash_restore(body: dict, ctx) -> Dict[str, Any]:
    tid = need(body, "id")
    if "/" in tid or tid.startswith("."):
        raise ApiError("Некорректный идентификатор.")
    d = os.path.join(_trash_dir(), tid)
    try:
        with open(os.path.join(d, "meta.json"), encoding="utf-8") as f:
            m = json.load(f)
    except (OSError, ValueError):
        raise ApiError("Элемент не найден в корзине.", 404)
    dst = _free_name(m["orig"])
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.move(os.path.join(d, "item"), dst)
    shutil.rmtree(d, ignore_errors=True)
    ctx.audit("trash-restore", dst)
    return {"ok": True, "path": dst}


def trash_empty(body: dict, ctx) -> Dict[str, Any]:
    tid = body.get("id")
    if tid:
        if "/" in str(tid) or str(tid).startswith("."):
            raise ApiError("Некорректный идентификатор.")
        shutil.rmtree(os.path.join(_trash_dir(), str(tid)), ignore_errors=True)
    else:
        shutil.rmtree(_trash_dir(), ignore_errors=True)
    ctx.audit("trash-empty", str(tid or "всё"))
    return {"ok": True}


def chmod(body: dict, ctx) -> Dict[str, Any]:
    mode_s = need(body, "mode")
    try:
        mode = int(mode_s, 8)
        if not 0 <= mode <= 0o7777:
            raise ValueError
    except ValueError:
        raise ApiError("Права задаются восьмеричным числом, например 755 или 0644.")
    rec = bool(body.get("recursive"))
    n = 0
    for p in _paths(body):
        if rec:
            _guard(p, "менять рекурсивно")
        try:
            targets = [p]
            if rec and os.path.isdir(p):
                for root, ds, fs in os.walk(p):
                    targets += [os.path.join(root, x) for x in ds + fs]
            for t in targets:
                if os.path.islink(t):
                    continue
                m = mode
                if rec and body.get("dirs_exec") and os.path.isfile(t):   # «только файлам без x» при рекурсии
                    m = mode & ~0o111
                os.chmod(t, m)
                n += 1
        except PermissionError:
            raise ApiError(f"Нет прав: {p}", 403)
    ctx.audit("chmod", f"{mode_s} {n} шт.{' рекурсивно' if rec else ''}: {', '.join(_paths(body))[:200]}")
    return {"ok": True, "count": n}


def chown(body: dict, ctx) -> Dict[str, Any]:
    user, group = body.get("user") or "", body.get("group") or ""
    if not user and not group:
        raise ApiError("Укажите пользователя или группу.")
    try:
        uid = pwd.getpwnam(user).pw_uid if user else -1
        gid = grp.getgrnam(group).gr_gid if group else -1
    except KeyError as exc:
        raise ApiError(f"Нет такого пользователя или группы: {exc.args[0]}")
    rec = bool(body.get("recursive"))
    n = 0
    for p in _paths(body):
        if rec:
            _guard(p, "менять рекурсивно")
        targets = [p]
        if rec and os.path.isdir(p):
            for root, ds, fs in os.walk(p):
                targets += [os.path.join(root, x) for x in ds + fs]
        for t in targets:
            try:
                os.lchown(t, uid, gid)
                n += 1
            except PermissionError:
                raise ApiError(f"Нет прав: {t}", 403)
    ctx.audit("chown", f"{user}:{group} {n} шт.: {', '.join(_paths(body))[:200]}")
    return {"ok": True, "count": n}


def search(q: dict) -> Dict[str, Any]:
    root = norm(opt(q, "path", "/"))
    needle = need(q, "q").lower()
    limit = to_int(opt(q, "limit", "300"), "limit", 1, 2000)
    t0, out, scanned, partial = time.time(), [], 0, False
    for dp, ds, fs in os.walk(root, followlinks=False):
        ds[:] = [d for d in ds if os.path.join(dp, d) not in ("/proc", "/sys", "/dev", "/run")]
        for n in ds + fs:
            scanned += 1
            if needle in n.lower():
                full = os.path.join(dp, n)
                try:
                    s = os.lstat(full)
                    out.append({"path": full, "name": n, "dir": st.S_ISDIR(s.st_mode), "size": s.st_size, "mtime": int(s.st_mtime)})
                except OSError:
                    pass
                if len(out) >= limit:
                    partial = True
                    break
        if partial or time.time() - t0 > 8:
            partial = True
            break
    return {"items": out, "scanned": scanned, "partial": partial, "root": root}


def compress(body: dict, ctx) -> Dict[str, Any]:
    paths = _paths(body)
    kind = opt(body, "format", "zip")
    if kind not in ("zip", "tar.gz"):
        raise ApiError("Формат: zip или tar.gz.")
    dest = norm(need(body, "dest"))
    name = _check_name(opt(body, "name") or (os.path.basename(paths[0]) if len(paths) == 1 else "архив"))
    out = _free_name(os.path.join(dest, name + "." + kind))
    base = os.path.dirname(paths[0])
    try:
        if kind == "zip":
            with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
                for p in paths:
                    if os.path.isdir(p):
                        for root, ds, fs in os.walk(p):
                            z.write(root, os.path.relpath(root, base))
                            for f in fs:
                                fp = os.path.join(root, f)
                                if os.path.isfile(fp):
                                    z.write(fp, os.path.relpath(fp, base))
                    else:
                        z.write(p, os.path.relpath(p, base))
        else:
            with tarfile.open(out, "w:gz") as t:
                for p in paths:
                    t.add(p, arcname=os.path.relpath(p, base))
    except PermissionError:
        if os.path.exists(out):
            os.unlink(out)
        raise ApiError("Нет прав на чтение или запись.", 403)
    ctx.audit("compress", out)
    return {"ok": True, "path": out, "size": os.path.getsize(out)}


def extract(body: dict, ctx) -> Dict[str, Any]:
    src = norm(need(body, "path"))
    dest = norm(need(body, "dest"))
    if not os.path.isfile(src) or not os.path.isdir(dest):
        raise ApiError("Архив или папка назначения не найдены.", 404)
    droot = os.path.realpath(dest)

    def safe(name: str) -> bool:
        t = os.path.realpath(os.path.join(droot, name))
        return t == droot or t.startswith(droot + os.sep)
    n = 0
    try:
        if zipfile.is_zipfile(src):
            with zipfile.ZipFile(src) as z:
                for m in z.infolist():
                    if not safe(m.filename):
                        raise ApiError(f"Архив содержит путь за пределами папки: {m.filename}")
                z.extractall(droot)
                n = len(z.infolist())
        elif tarfile.is_tarfile(src):
            with tarfile.open(src) as t:
                for m in t.getmembers():
                    if not safe(m.name) or m.isdev() or (m.issym() or m.islnk()) and not safe(os.path.join(os.path.dirname(m.name), m.linkname)):
                        raise ApiError(f"Архив содержит небезопасный элемент: {m.name}")
                t.extractall(droot, filter="data") if hasattr(tarfile, "data_filter") else t.extractall(droot)
                n = len(t.getmembers())
        else:
            raise ApiError("Поддерживаются zip, tar, tar.gz, tar.bz2, tar.xz.")
    except PermissionError:
        raise ApiError("Нет прав на запись.", 403)
    except (zipfile.BadZipFile, tarfile.TarError, OSError) as exc:
        raise ApiError(f"Не удалось распаковать: {exc}")
    ctx.audit("extract", f"{src} -> {dest}")
    return {"ok": True, "count": n}


def disk_usage(q: dict) -> Dict[str, Any]:
    """Размеры вложенных элементов папки (для окна «Занятое место»)."""
    path = norm(opt(q, "path", "/"))
    if not os.path.isdir(path):
        raise ApiError("Папка не найдена.", 404)
    rc, out, _ = run(["du", "-x", "-B1", "-d1", path], 25)
    rows = []
    for ln in out.splitlines():
        s, _, p = ln.partition("\t")
        if s.isdigit() and p != path:
            rows.append({"path": p, "name": os.path.basename(p), "size": int(s)})
        elif s.isdigit():
            total = int(s)
    rows.sort(key=lambda r: -r["size"])
    return {"path": path, "items": rows[:200], "total": locals().get("total", 0)}


GET = {"list": list_dir, "stat": stat_path, "read": read_file, "trash": trash_list, "search": search, "du": disk_usage}
POST = {"write": write_file, "mkdir": mkdir, "newfile": newfile, "rename": rename, "copy": copy, "move": move, "delete": delete,
        "trash_restore": trash_restore, "trash_empty": trash_empty, "chmod": chmod, "chown": chown, "compress": compress,
        "extract": extract}
