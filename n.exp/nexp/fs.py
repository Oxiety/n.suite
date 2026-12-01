"""Файловые операции n.exp: без интерфейса, чтобы всё можно было проверить тестами.

Правила безопасности: корень и системные каталоги целиком не удаляются и не переносятся,
удаление по умолчанию уходит в корзину (можно вернуть), распаковка архивов не выходит за целевую папку.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import tarfile
import time
import zipfile
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple

PROTECTED = {"/", "/bin", "/boot", "/dev", "/etc", "/home", "/lib", "/lib32", "/lib64", "/opt", "/proc", "/root",
             "/run", "/sbin", "/srv", "/sys", "/usr", "/var", "/usr/bin", "/usr/lib", "/usr/local", "/var/lib",
             "/var/log", "/etc/ssh", "/etc/nginx"}

# Значки: папки и файлы (в режиме ASCII подставляются текстовые метки).
ICONS = {"dir": "\U0001F4C1", "dir_open": "\U0001F4C2", "file": "\U0001F4C4", "link": "\U0001F517", "image": "\U0001F5BC",
         "audio": "\U0001F3B5", "video": "\U0001F3AC", "archive": "\U0001F4E6", "text": "\U0001F4DD", "disk": "\U0001F4BE",
         "code": "\U0001F9E9"}
ASCII_ICONS = {"dir": "[D]", "dir_open": "[D]", "file": "   ", "link": "[L]", "image": "[i]", "audio": "[a]",
               "video": "[v]", "archive": "[z]", "text": "   ", "disk": "[d]", "code": "   "}
_EXT = {
    "image": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico", ".avif"},
    "audio": {".mp3", ".flac", ".ogg", ".wav", ".m4a", ".opus", ".aac"},
    "video": {".mp4", ".mkv", ".webm", ".mov", ".avi"},
    "archive": {".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".zst"},
    "text": {".txt", ".md", ".log", ".conf", ".cfg", ".ini", ".json", ".yml", ".yaml", ".toml", ".csv", ".env"},
    "code": {".py", ".sh", ".js", ".ts", ".html", ".css", ".c", ".h", ".go", ".rs", ".php", ".sql", ".service"},
    "disk": {".iso", ".img", ".qcow2", ".db", ".sqlite"},
}


class FsError(Exception):
    """Ошибка с понятным пользователю текстом."""


@dataclass
class Entry:
    name: str
    path: str
    is_dir: bool
    is_link: bool
    size: int
    mtime: float
    mode: int
    uid: int
    gid: int
    target: str = ""
    broken: bool = False

    @property
    def kind(self) -> str:
        if self.is_link:
            return "link"
        if self.is_dir:
            return "dir"
        ext = os.path.splitext(self.name)[1].lower()
        for k, exts in _EXT.items():
            if ext in exts:
                return k
        return "file"


def human_size(n: int) -> str:
    v = float(n)
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if v < 1024 or unit == "ТБ":
            return f"{int(v)} {unit}" if unit == "Б" else f"{v:.1f} {unit}".replace(".0 ", " ")
        v /= 1024
    return f"{n} Б"


def fmt_mode(mode: int) -> str:
    return stat.filemode(mode)


def fmt_time(ts: float) -> str:
    t = time.localtime(ts)
    return time.strftime("%d.%m.%Y %H:%M" if abs(time.time() - ts) > 180 * 86400 else "%d.%m %H:%M", t)


def norm(path: str) -> str:
    return os.path.normpath(os.path.abspath(os.path.expanduser(path)))


def describe_oserror(exc: OSError, path: str = "") -> str:
    p = f" «{path}»" if path else ""
    if isinstance(exc, PermissionError):
        return f"Нет доступа{p}. Нужны права: запустите nexp от имени администратора (sudo nexp) или измените права на папку."
    if isinstance(exc, FileNotFoundError):
        return f"Не найдено{p}."
    if isinstance(exc, FileExistsError):
        return f"Уже существует{p}."
    if isinstance(exc, NotADirectoryError):
        return f"Это не папка{p}."
    if isinstance(exc, IsADirectoryError):
        return f"Это папка{p}."
    if exc.errno == 28:
        return "Не хватает места на диске."
    if exc.errno == 30:
        return f"Файловая система только для чтения{p}."
    return f"Ошибка{p}: {exc.strerror or exc}"


def entry_of(path: str) -> Entry:
    st_l = os.lstat(path)
    is_link = stat.S_ISLNK(st_l.st_mode)
    target, broken, st = "", False, st_l
    if is_link:
        target = os.readlink(path)
        try:
            st = os.stat(path)
        except OSError:
            broken = True
    return Entry(os.path.basename(path) or path, path, stat.S_ISDIR(st.st_mode), is_link, st.st_size, st_l.st_mtime,
                 st_l.st_mode, st_l.st_uid, st_l.st_gid, target, broken)


SORTS = {"name": "по имени", "size": "по размеру", "time": "по дате", "ext": "по типу"}


def list_dir(path: str, hidden: bool = False, sort: str = "name", reverse: bool = False) -> List[Entry]:
    try:
        names = os.listdir(path)
    except OSError as exc:
        raise FsError(describe_oserror(exc, path)) from exc
    out: List[Entry] = []
    for n in names:
        if not hidden and n.startswith("."):
            continue
        try:
            out.append(entry_of(os.path.join(path, n)))
        except OSError:
            continue                         # исчез между listdir и stat

    def key(e: Entry):
        if sort == "size":
            return (e.size, e.name.lower())
        if sort == "time":
            return (e.mtime, e.name.lower())
        if sort == "ext":
            return (os.path.splitext(e.name)[1].lower(), e.name.lower())
        return (e.name.lower(),)
    dirs = sorted([e for e in out if e.is_dir], key=key, reverse=reverse)
    files = sorted([e for e in out if not e.is_dir], key=key, reverse=reverse)
    return dirs + files


def validate_name(name: str) -> str:
    n = name.strip()
    if not n:
        raise FsError("Имя не может быть пустым.")
    if n in (".", "..") or "/" in n or "\0" in n:
        raise FsError("В имени нельзя использовать «/», а также имена «.» и «..».")
    if len(n.encode()) > 255:
        raise FsError("Имя длиннее 255 байт.")
    return n


def unique_path(dest_dir: str, name: str) -> str:
    """Путь в dest_dir без перезаписи: если имя занято, добавляется « (копия)», « (копия 2)»."""
    p = os.path.join(dest_dir, name)
    if not os.path.lexists(p):
        return p
    stem, ext = os.path.splitext(name)
    if name.startswith(".") and not ext:
        stem, ext = name, ""
    i = 1
    while True:
        cand = os.path.join(dest_dir, f"{stem} (копия{'' if i == 1 else ' ' + str(i)}){ext}")
        if not os.path.lexists(cand):
            return cand
        i += 1


def check_not_protected(path: str, what: str = "изменять") -> None:
    p = norm(path)
    if p in PROTECTED or p == norm("~"):
        raise FsError(f"Папку «{p}» целиком нельзя {what}: это сломает систему или потеряет данные.")


def mkdir(parent: str, name: str) -> str:
    p = os.path.join(parent, validate_name(name))
    try:
        os.mkdir(p)
    except OSError as exc:
        raise FsError(describe_oserror(exc, p)) from exc
    return p


def touch(parent: str, name: str) -> str:
    p = os.path.join(parent, validate_name(name))
    try:
        with open(p, "x"):
            pass
    except OSError as exc:
        raise FsError(describe_oserror(exc, p)) from exc
    return p


def rename(path: str, new_name: str) -> str:
    check_not_protected(path, "переименовывать")
    dst = os.path.join(os.path.dirname(path), validate_name(new_name))
    if os.path.lexists(dst):
        raise FsError(f"«{os.path.basename(dst)}» уже существует.")
    try:
        os.rename(path, dst)
    except OSError as exc:
        raise FsError(describe_oserror(exc, path)) from exc
    return dst


def _inside(child: str, parent: str) -> bool:
    c, p = norm(child), norm(parent)
    return c == p or c.startswith(p.rstrip("/") + "/")


def copy(src: str, dest_dir: str) -> str:
    if _inside(dest_dir, src) and os.path.isdir(src) and not os.path.islink(src):
        raise FsError("Нельзя скопировать папку внутрь самой себя.")
    dst = unique_path(dest_dir, os.path.basename(src.rstrip("/")))
    try:
        if os.path.isdir(src) and not os.path.islink(src):
            shutil.copytree(src, dst, symlinks=True)
        else:
            shutil.copy2(src, dst, follow_symlinks=False)
    except shutil.Error as exc:
        raise FsError("Часть файлов не скопирована: " + "; ".join(str(a[2]) for a in exc.args[0][:3])) from exc
    except OSError as exc:
        raise FsError(describe_oserror(exc, src)) from exc
    return dst


def move(src: str, dest_dir: str) -> str:
    check_not_protected(src, "переносить")
    if _inside(dest_dir, src):
        raise FsError("Нельзя перенести папку внутрь самой себя.")
    dst = unique_path(dest_dir, os.path.basename(src.rstrip("/")))
    try:
        shutil.move(src, dst)
    except OSError as exc:
        raise FsError(describe_oserror(exc, src)) from exc
    return dst


# ───────────────────────── корзина ─────────────────────────

def trash_dir() -> str:
    base = os.environ.get("NEXP_TRASH") or os.path.join(os.path.expanduser("~"), ".local", "share", "n-exp", "trash")
    return base


def _trash_index() -> str:
    return os.path.join(trash_dir(), "index.json")


def trash_list() -> List[Dict[str, object]]:
    try:
        with open(_trash_index(), encoding="utf-8") as f:
            data = json.load(f)
        return [d for d in data if isinstance(d, dict) and os.path.lexists(str(d.get("stored", "")))]
    except (OSError, ValueError):
        return []


def _trash_save(items: List[Dict[str, object]]) -> None:
    os.makedirs(trash_dir(), mode=0o700, exist_ok=True)
    tmp = _trash_index() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=1)
    os.replace(tmp, _trash_index())


def to_trash(path: str) -> str:
    check_not_protected(path, "удалять")
    os.makedirs(trash_dir(), mode=0o700, exist_ok=True)
    stored = unique_path(trash_dir(), f"{int(time.time())}-{os.path.basename(path.rstrip('/'))}")
    try:
        shutil.move(path, stored)
    except OSError as exc:
        raise FsError(describe_oserror(exc, path)) from exc
    items = trash_list()
    items.append({"orig": norm(path), "stored": stored, "ts": int(time.time())})
    _trash_save(items)
    return stored


def restore(item: Dict[str, object]) -> str:
    orig = str(item["orig"])
    dest_dir = os.path.dirname(orig)
    if not os.path.isdir(dest_dir):
        raise FsError(f"Папки «{dest_dir}» больше нет: вернуть файл некуда.")
    dst = unique_path(dest_dir, os.path.basename(orig))
    try:
        shutil.move(str(item["stored"]), dst)
    except OSError as exc:
        raise FsError(describe_oserror(exc, orig)) from exc
    _trash_save([d for d in trash_list() if d.get("stored") != item["stored"]])
    return dst


def empty_trash() -> int:
    n = 0
    for d in trash_list():
        delete_forever(str(d["stored"]), skip_check=True)
        n += 1
    _trash_save([])
    return n


def delete_forever(path: str, skip_check: bool = False) -> None:
    if not skip_check:
        check_not_protected(path, "удалять")
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.remove(path)
    except OSError as exc:
        raise FsError(describe_oserror(exc, path)) from exc


# ───────────────────────── размер и информация ─────────────────────────

def tree_size(path: str, limit_s: float = 3.0) -> Tuple[int, int, bool]:
    """(байт, файлов, полностью ли посчитано): считает не дольше limit_s секунд."""
    total, files, t0 = 0, 0, time.time()
    stack = [path]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for e in it:
                    try:
                        if e.is_symlink():
                            continue
                        if e.is_dir():
                            stack.append(e.path)
                        else:
                            total += e.stat().st_size
                            files += 1
                    except OSError:
                        continue
        except OSError:
            continue
        if time.time() - t0 > limit_s:
            return total, files, False
    return total, files, True


def owner_names(uid: int, gid: int) -> Tuple[str, str]:
    try:
        import pwd
        u = pwd.getpwuid(uid).pw_name
    except (ImportError, KeyError):
        u = str(uid)
    try:
        import grp
        g = grp.getgrgid(gid).gr_name
    except (ImportError, KeyError):
        g = str(gid)
    return u, g


def info_lines(e: Entry) -> List[str]:
    u, g = owner_names(e.uid, e.gid)
    out = [f"Имя: {e.name}", f"Путь: {e.path}",
           "Тип: " + ("ссылка" + (f" на {e.target}" + (" (цель не найдена)" if e.broken else "") if e.target else "") if e.is_link
                      else "папка" if e.is_dir else "файл"),
           f"Владелец: {u}:{g}", f"Права: {fmt_mode(e.mode)} ({e.mode & 0o7777:04o})", f"Изменён: {fmt_time(e.mtime)}"]
    if e.is_dir:
        size, files, full = tree_size(e.path)
        out.append(f"Размер содержимого: {human_size(size)}, файлов: {files}" + ("" if full else " (подсчёт прерван, цифры неполные)"))
    else:
        out.append(f"Размер: {human_size(e.size)} ({e.size} байт)")
    return out


# ───────────────────────── права (простые пресеты) ─────────────────────────

PRESETS = [
    ("private", "Только вы", "владелец читает и пишет, остальным закрыто (папки 700, файлы 600)", 0o700, 0o600),
    ("shared", "Все читают, пишет только владелец", "обычный режим для сайтов и общих файлов (папки 755, файлы 644)", 0o755, 0o644),
    ("group", "Группа пишет, остальные читают", "для совместной работы (папки 775, файлы 664)", 0o775, 0o664),
]


def apply_preset(path: str, preset: str, recursive: bool) -> int:
    pr = next((p for p in PRESETS if p[0] == preset), None)
    if not pr:
        raise FsError("Неизвестный режим.")
    check_not_protected(path, "менять права у")
    changed = 0

    def one(p: str) -> None:
        nonlocal changed
        if os.path.islink(p):
            return
        mode = pr[3] if os.path.isdir(p) else pr[4]
        os.chmod(p, mode)
        changed += 1
    try:
        one(path)
        if recursive and os.path.isdir(path):
            for d, ds, fs in os.walk(path):
                for n in ds + fs:
                    one(os.path.join(d, n))
    except OSError as exc:
        raise FsError(describe_oserror(exc, path)) from exc
    return changed


# ───────────────────────── архивы ─────────────────────────

ARCHIVE_EXT = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz")


def is_archive(name: str) -> bool:
    return name.lower().endswith(ARCHIVE_EXT)


def make_archive(paths: Sequence[str], dest_dir: str, name: str, fmt: str = "zip") -> str:
    if fmt not in ("zip", "tgz"):
        raise FsError("Формат архива: zip или tar.gz.")
    ext = ".zip" if fmt == "zip" else ".tar.gz"
    base = validate_name(name)
    if not base.lower().endswith(ext):
        base += ext
    dst = unique_path(dest_dir, base)
    try:
        if fmt == "zip":
            with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
                for p in paths:
                    top = os.path.dirname(p.rstrip("/"))
                    if os.path.isdir(p) and not os.path.islink(p):
                        for d, ds, fs in os.walk(p):
                            if not ds and not fs:
                                z.write(d, os.path.relpath(d, top) + "/")
                            for f in fs:
                                fp = os.path.join(d, f)
                                if not os.path.islink(fp):
                                    z.write(fp, os.path.relpath(fp, top))
                    else:
                        z.write(p, os.path.basename(p))
        else:
            with tarfile.open(dst, "w:gz") as t:
                for p in paths:
                    t.add(p, arcname=os.path.basename(p.rstrip("/")))
    except OSError as exc:
        if os.path.exists(dst):
            os.remove(dst)
        raise FsError(describe_oserror(exc, dst)) from exc
    return dst


def extract(archive: str, dest_dir: str) -> str:
    """Распаковывает в новую подпапку; пути вне неё (../ и абсолютные) отвергаются."""
    stem = os.path.basename(archive)
    for e in sorted(ARCHIVE_EXT, key=len, reverse=True):
        if stem.lower().endswith(e):
            stem = stem[: -len(e)]
            break
    target = unique_path(dest_dir, stem or "архив")
    os.makedirs(target)
    root = norm(target)

    def safe(member: str) -> None:
        full = norm(os.path.join(root, member))
        if not (full == root or full.startswith(root + "/")):
            raise FsError(f"Архив содержит небезопасный путь «{member}»: распаковка отменена.")
    try:
        if archive.lower().endswith(".zip"):
            with zipfile.ZipFile(archive) as z:
                for m in z.namelist():
                    safe(m)
                z.extractall(root)
        else:
            with tarfile.open(archive) as t:
                for m in t.getmembers():
                    safe(m.name)
                    if m.issym() or m.islnk():
                        safe(os.path.join(os.path.dirname(m.name), m.linkname))
                    if m.isdev():
                        raise FsError("В архиве есть файлы устройств: распаковка отменена.")
                try:
                    t.extractall(root, filter="data")  # type: ignore[call-arg]
                except TypeError:
                    t.extractall(root)
    except FsError:
        shutil.rmtree(target, ignore_errors=True)
        raise
    except (OSError, zipfile.BadZipFile, tarfile.TarError, EOFError) as exc:
        shutil.rmtree(target, ignore_errors=True)
        raise FsError(f"Не удалось распаковать «{os.path.basename(archive)}»: {exc}") from exc
    return target


# ───────────────────────── чтение файла ─────────────────────────

def read_text(path: str, limit: int = 1_000_000) -> Optional[List[str]]:
    """Строки текстового файла (до limit байт) или None, если файл двоичный."""
    try:
        with open(path, "rb") as f:
            raw = f.read(limit + 1)
    except OSError as exc:
        raise FsError(describe_oserror(exc, path)) from exc
    if b"\0" in raw[:8192]:
        return None
    try:
        txt = raw[:limit].decode("utf-8")
    except UnicodeDecodeError:
        txt = raw[:limit].decode("utf-8", "replace")
    lines = txt.splitlines()
    if len(raw) > limit:
        lines.append(f"[показано {human_size(limit)}: файл больше, откройте его в редакторе]")
    return lines
