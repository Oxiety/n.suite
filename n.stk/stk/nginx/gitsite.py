"""Сайты из GitHub: привязать репозиторий к статическому сайту dummy-nginx и обновлять его кнопкой.

Как это устроено (без магии):
  • Репозиторий клонируется в служебную папку STK (НЕ в папку сайта), в папку сайта копируются только файлы, без .git — так наружу
    не утечёт история и служебные файлы.
  • «Обновить» — подтянуть новое: изменённые файлы перезаписываются, удалённые в репозитории — удаляются; всё, чего в репозитории
    никогда не было (например, загрузки, сделанные прямо на сервере), НЕ трогается.
  • «Принудительно» — сайт становится точной копией репозитория: лишнее на сервере удаляется, локальные правки затираются.
  • «Отменить» — вернуть сайт к состоянию до последнего обновления (одно последнее).
  • Символические ссылки из репозитория не копируются (ссылка на /etc/passwd не должна оказаться на сайте).
Секретов здесь нет: приватные репозитории не поддерживаются, токены нигде не хранятся.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .. import core
from ..core import audit, file_lock, read_text, run
from . import engine as E

# Готовые репозитории: подставляются в мастер и в `dummy-nginx git add <имя>`.
PRESETS: Dict[str, Dict[str, Any]] = {
    "northling": {"repo": "Oxiety/northling", "branch": "main", "domains": ["northling.space"]},
}
SKIP_DIRS = (".git", ".github")
SKIP_FILES = {".gitignore", ".gitattributes"}
REPO_SHORT = re.compile(r"^[A-Za-z0-9_.-]{1,39}/[A-Za-z0-9_.-]{1,100}$")
REPO_URL = re.compile(r"^https://[A-Za-z0-9.-]+(:\d+)?/[A-Za-z0-9_.~/-]+$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,60}$")
BAD_ROOT_PREFIX = ("/etc", "/usr", "/bin", "/sbin", "/lib", "/boot", "/dev", "/proc", "/sys", "/run")
UNDO_LIMIT_FREE = 0.5          # бэкап для отката не должен занимать больше половины свободного места


# ───────────────────────── проверки ─────────────────────────

def normalize_repo(text: str) -> Tuple[Optional[str], str]:
    t = (text or "").strip()
    if t.startswith("-") or " " in t:
        return None, "Адрес репозитория выглядит странно."
    if os.environ.get("STK_ALLOW_LOCAL_REPO") and t.startswith("/"):
        return t, ""                                   # только для тестов
    if REPO_SHORT.match(t) and ".." not in t:
        return f"https://github.com/{t}.git", ""
    if REPO_URL.match(t) and ".." not in t:
        return t if t.endswith(".git") or "github.com" not in t else t + ".git", ""
    return None, "Нужен адрес вида «Oxiety/northling» или https://github.com/владелец/репо. Приватные репозитории не поддерживаются."


def check_branch(b: str) -> Optional[str]:
    return None if BRANCH_RE.match(b or "") and ".." not in b and not b.endswith(("/", ".lock")) else "Странное имя ветки (обычно main)."


def short_repo(url: str) -> str:
    return re.sub(r"^https://github\.com/|\.git$", "", url)


def root_error(site: Optional[E.Site]) -> Optional[str]:
    if not site:
        return "Такого сайта нет."
    if not site.managed or site.type != E.TYPE_STATIC:
        return "Из GitHub можно обновлять только статические сайты, созданные мастером."
    root = os.path.realpath(core.P(site.root)) if site.root else ""
    plain = site.root.rstrip("/")
    if not site.root or plain in E.FORBIDDEN_ROOTS or plain == E.web_root().rstrip("/") or plain.count("/") < 2 or any(plain == p or plain.startswith(p + "/") for p in BAD_ROOT_PREFIX):
        return f"Папка «{site.root}» слишком важная для автоматического обновления."
    state = os.path.realpath(core.STATE_DIR)
    if root == state or root.startswith(state + os.sep) or state.startswith(root + os.sep):
        return "Папка сайта пересекается со служебной папкой STK."
    return None


# ───────────────────────── состояние ─────────────────────────

def _state_path() -> str:
    return os.path.join(core.STATE_DIR, "gitsites.json")


def load() -> Dict[str, Any]:
    try:
        return json.loads(read_text(_state_path()) or "{}")
    except ValueError:
        return {}


def _save(d: Dict[str, Any]) -> None:
    core.atomic_write(_state_path(), json.dumps(d, ensure_ascii=False, indent=1) + "\n", 0o600)


def get(name: str) -> Optional[Dict[str, Any]]:
    return load().get(name)


def _src(name: str) -> str:
    return os.path.join(core.STATE_DIR, "git-src", name)


def _undo_dir(name: str) -> str:
    return os.path.join(core.STATE_DIR, "git-undo", name)


def _history(d: Dict[str, Any], name: str, entry: Dict[str, Any]) -> None:
    h = d[name].setdefault("history", [])
    h.append(dict(entry, ts=time.strftime("%Y-%m-%d %H:%M")))
    del h[:-15]


# ───────────────────────── git ─────────────────────────

def git(src: str, *args: str, timeout: float = 180) -> core.Result:
    base = ["git", "-c", "protocol.ext.allow=never", "-c", "core.hooksPath=/dev/null", "-c", "advice.detachedHead=false"]
    if not os.environ.get("STK_ALLOW_LOCAL_REPO"):
        base += ["-c", "protocol.file.allow=never"]
    else:
        base += ["-c", "protocol.file.allow=always"]
    return run(base + (["-C", src] if src else []) + list(args), timeout=timeout,
               env={"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "/bin/true", "LC_ALL": "C"})


def _friendly(r: core.Result) -> str:
    t = (r.err or r.out).lower()
    if "couldn't find remote ref" in t or "remote branch" in t:
        return "В репозитории нет такой ветки."
    if "could not read username" in t or "authentication" in t or "not found" in t or "repository" in t and "exist" in t:
        return "Репозиторий не найден или приватный (приватные пока не поддерживаются). Проверь адрес."
    if "could not resolve" in t or "unable to access" in t or "timed out" in t or "превышено" in t:
        return "Не достучался до GitHub: нет связи с сервером или он недоступен."
    return (r.err or r.out or "git вернул ошибку").strip().splitlines()[-1][:200]


def refresh(name: str) -> Tuple[bool, str, str]:
    """Клонирует или обновляет служебную копию. → (ok, сообщение, sha удалённой ветки)."""
    cfg = get(name)
    if not cfg:
        return False, "Сайт не привязан к репозиторию.", ""
    src, b = _src(name), cfg["branch"]
    if not os.path.isdir(os.path.join(src, ".git")):
        shutil.rmtree(src, ignore_errors=True)
        os.makedirs(os.path.dirname(src), exist_ok=True)
        r = git("", "clone", "--quiet", "--no-tags", "--single-branch", "--branch", b, cfg["url"], src)
    else:
        git(src, "remote", "set-url", "origin", cfg["url"])
        r = git(src, "fetch", "--quiet", "--no-tags", "--force", "origin", f"+refs/heads/{b}:refs/remotes/origin/{b}")
    if not r.ok:
        return False, _friendly(r), ""
    sha = git(src, "rev-parse", f"origin/{b}").out.strip()
    return (True, "", sha) if sha else (False, "В репозитории нет такой ветки.", "")


# ───────────────────────── план ─────────────────────────

@dataclass
class Plan:
    name: str
    force: bool
    old: str = ""
    target: str = ""
    new: List[str] = field(default_factory=list)
    changed: List[str] = field(default_factory=list)
    removed: List[str] = field(default_factory=list)
    links_skipped: int = 0
    commits: List[str] = field(default_factory=list)
    modes: Dict[str, str] = field(default_factory=dict)

    @property
    def empty(self) -> bool:
        return not (self.new or self.changed or self.removed)

    @property
    def total(self) -> int:
        return len(self.new) + len(self.changed) + len(self.removed)


def _skip(path: str) -> bool:
    parts = path.split("/")
    return parts[0] in SKIP_DIRS or path in SKIP_FILES or ".." in parts or path.startswith("/") or any(ord(c) < 32 for c in path)


def _tree(src: str, rev: str) -> Dict[str, Tuple[str, str]]:
    """путь → (git-режим, sha блоба)."""
    out: Dict[str, Tuple[str, str]] = {}
    if not rev:
        return out
    r = git(src, "ls-tree", "-r", "-z", rev)
    for ent in r.out.split("\0"):
        if "\t" not in ent:
            continue
        meta, path = ent.split("\t", 1)
        parts = meta.split()
        if len(parts) == 3:
            out[path] = (parts[0], parts[2])
    return out


def _blob_hash(path: str) -> str:
    h = hashlib.sha1()
    h.update(b"blob %d\0" % os.path.getsize(path))
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _walk(root: str) -> List[str]:
    out = []
    for dp, dn, fn in os.walk(root):
        for f in fn:
            out.append(os.path.relpath(os.path.join(dp, f), root).replace(os.sep, "/"))
    return out


def make_plan(name: str, force: bool = False) -> Tuple[Optional[Plan], str]:
    site = E.get_site(name)
    err = root_error(site)
    cfg = get(name)
    if err or not cfg:
        return None, err or "Сайт не привязан к репозиторию."
    ok, msg, sha = refresh(name)
    if not ok:
        return None, msg
    src, root = _src(name), core.P(site.root)
    p = Plan(name, force, old=cfg.get("deployed", ""), target=sha)
    tgt = _tree(src, sha)
    old_tree = _tree(src, p.old) if p.old and git(src, "cat-file", "-e", p.old + "^{commit}").ok else {}
    keep = set()
    for path, (mode, blob) in tgt.items():
        if _skip(path):
            continue
        if mode in ("120000", "160000"):
            p.links_skipped += 1
            continue
        keep.add(path)
        p.modes[path] = "755" if mode == "100755" else "644"
        dst = os.path.join(root, path)
        if os.path.islink(dst) or (os.path.exists(dst) and not os.path.isfile(dst)):
            p.changed.append(path)
        elif not os.path.exists(dst):
            p.new.append(path)
        elif _blob_hash(dst) != blob:
            p.changed.append(path)
    if os.path.isdir(root):
        have = _walk(root)
        if force:
            p.removed = sorted(f for f in have if f not in keep)
        else:
            gone = {f for f in old_tree if f not in tgt and not _skip(f)}
            p.removed = sorted(f for f in have if f in gone)
    if p.old and p.old != sha:
        p.commits = git(src, "log", "--oneline", "--no-decorate", "-n", "12", f"{p.old}..{sha}").out.splitlines()
    elif not p.old:
        p.commits = git(src, "log", "--oneline", "--no-decorate", "-n", "5", sha).out.splitlines()
    return p, ""


# ───────────────────────── применение и откат ─────────────────────────

def _chown(path: str) -> None:
    if core.is_root():
        try:
            shutil.chown(path, "www-data", "www-data")
        except (LookupError, OSError):
            pass


def _makedirs(path: str, stop: str) -> None:
    """Создаёт каталоги, как нужно сайту (0755, www-data)."""
    todo = []
    d = path
    while d and d != stop and not os.path.isdir(d):
        todo.append(d)
        d = os.path.dirname(d)
    for d in reversed(todo):
        os.mkdir(d, 0o755)
        _chown(d)


def _prune(root: str, path: str) -> None:
    d = os.path.dirname(path)
    while d and d != root and d.startswith(root + os.sep):
        try:
            os.rmdir(d)
        except OSError:
            break
        d = os.path.dirname(d)


def _write_file(srcfile: str, dst: str, mode: str, root: str) -> None:
    _makedirs(os.path.dirname(dst), root)
    if os.path.islink(dst) or os.path.isdir(dst) and not os.path.islink(dst):
        if os.path.isdir(dst) and not os.path.islink(dst):
            shutil.rmtree(dst)
        else:
            os.unlink(dst)
    tmp = f"{dst}.stk-tmp-{os.getpid()}"
    try:
        shutil.copyfile(srcfile, tmp, follow_symlinks=False)
        os.chmod(tmp, 0o755 if mode == "755" else 0o644)
        _chown(tmp)
        os.replace(tmp, dst)
    finally:
        if os.path.lexists(tmp):
            os.unlink(tmp)


def _size(paths: List[str], root: str) -> int:
    n = 0
    for p in paths:
        try:
            n += os.path.getsize(os.path.join(root, p))
        except OSError:
            pass
    return n


def _restore(name: str, root: str) -> Tuple[bool, str]:
    u = _undo_dir(name)
    try:
        meta = json.loads(read_text(os.path.join(u, "meta.json")))
    except ValueError:
        return False, "Нет данных для отката."
    saved = os.path.join(u, "files")
    for rel in meta["saved"]:
        _write_file(os.path.join(saved, rel), os.path.join(root, rel), meta["modes"].get(rel, "644"), root)
    for rel in meta["added"]:
        f = os.path.join(root, rel)
        if os.path.isfile(f) or os.path.islink(f):
            os.unlink(f)
            _prune(root, f)
    return True, meta.get("before", "")


def apply(plan: Plan) -> Tuple[bool, str]:
    name = plan.name
    site = E.get_site(name)
    err = root_error(site)
    if err:
        return False, err
    root, src = core.P(site.root), _src(name)
    with file_lock("gitsites"):
        d = load()
        if name not in d:
            return False, "Сайт не привязан к репозиторию."
        os.makedirs(root, exist_ok=True)
        touched = plan.changed + plan.removed
        need = _size(touched, root)
        free = shutil.disk_usage(core.STATE_DIR if os.path.isdir(core.STATE_DIR) else os.path.dirname(core.STATE_DIR)).free
        if need > free * UNDO_LIMIT_FREE:
            return False, "Не хватит места, чтобы сохранить копию для отмены. Освободи место и повтори."
        u = _undo_dir(name)
        shutil.rmtree(u, ignore_errors=True)
        os.makedirs(os.path.join(u, "files"), mode=0o700)
        for rel in touched:
            f = os.path.join(root, rel)
            if os.path.isfile(f) and not os.path.islink(f):
                dst = os.path.join(u, "files", rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(f, dst)
        saved = [r for r in touched if os.path.isfile(os.path.join(u, "files", r))]
        modes = {r: ("755" if os.stat(os.path.join(u, "files", r)).st_mode & 0o111 else "644") for r in saved}
        core.atomic_write(os.path.join(u, "meta.json"), json.dumps(
            {"saved": saved, "added": plan.new, "modes": modes, "before": plan.old, "ts": time.time(), "mode": "force" if plan.force else "update"}), 0o600)
        r = git(src, "checkout", "--quiet", "--force", "--detach", plan.target)
        if not r.ok:
            shutil.rmtree(u, ignore_errors=True)
            return False, "Не удалось выставить версию: " + _friendly(r)
        if plan.force:
            git(src, "clean", "-fdxq")
        try:
            for rel in plan.new + plan.changed:
                _write_file(os.path.join(src, rel), os.path.join(root, rel), plan.modes.get(rel, "644"), root)
            for rel in plan.removed:
                f = os.path.join(root, rel)
                if os.path.lexists(f):
                    os.unlink(f)
                    _prune(root, f)
        except OSError as exc:
            _restore(name, root)
            audit(f"сайт из GitHub: ошибка, откатил {name}", str(exc))
            return False, f"Ошибка при копировании ({exc}). Сайт возвращён как был."
        d[name]["deployed"] = plan.target
        _history(d, name, {"from": plan.old[:7], "to": plan.target[:7], "mode": "force" if plan.force else "update", "files": plan.total})
        d[name]["can_undo"] = True
        _save(d)
    audit(f"сайт из GitHub: {'принудительно ' if plan.force else ''}обновлён {name}", f"{plan.old[:7] or '—'} → {plan.target[:7]}, файлов: {plan.total}")
    return True, f"Готово: {plan.target[:7]}, файлов затронуто: {plan.total}."


def undo(name: str) -> Tuple[bool, str]:
    site = E.get_site(name)
    err = root_error(site)
    if err:
        return False, err
    with file_lock("gitsites"):
        d = load()
        if name not in d or not d[name].get("can_undo"):
            return False, "Откатывать нечего: после последнего обновления копии нет."
        ok, before = _restore(name, core.P(site.root))
        if not ok:
            return False, before
        shutil.rmtree(_undo_dir(name), ignore_errors=True)
        d[name]["deployed"] = before
        d[name]["can_undo"] = False
        _history(d, name, {"from": "", "to": before[:7], "mode": "undo", "files": 0})
        _save(d)
    audit(f"сайт из GitHub: отменено обновление {name}", before[:7])
    return True, "Сайт возвращён к состоянию до последнего обновления."


# ───────────────────────── привязка ─────────────────────────

def link(name: str, repo: str, branch: str = "main") -> Tuple[bool, str]:
    err = root_error(E.get_site(name))
    if err:
        return False, err
    url, e1 = normalize_repo(repo)
    if not url:
        return False, e1
    e2 = check_branch(branch)
    if e2:
        return False, e2
    with file_lock("gitsites"):
        d = load()
        old = d.get(name, {})
        keep = old if old.get("url") == url and old.get("branch") == branch else {}
        d[name] = {"url": url, "branch": branch, "deployed": keep.get("deployed", ""), "history": old.get("history", []), "can_undo": keep.get("can_undo", False)}
        if not keep:
            shutil.rmtree(_src(name), ignore_errors=True)
        _save(d)
    audit(f"сайт привязан к GitHub: {name}", f"{short_repo(url)}@{branch}")
    return True, ""


def unlink(name: str) -> None:
    with file_lock("gitsites"):
        d = load()
        d.pop(name, None)
        _save(d)
    shutil.rmtree(_src(name), ignore_errors=True)
    shutil.rmtree(_undo_dir(name), ignore_errors=True)
    audit(f"сайт отвязан от GitHub: {name}")


def create_site(name: str, repo: str, branch: str, domains: List[str]) -> Tuple[bool, str]:
    """Новый статический сайт + привязка + первая выкладка (папка станет копией репозитория)."""
    url, err = normalize_repo(repo)
    if not url:
        return False, err
    e2 = check_branch(branch)
    if e2:
        return False, e2
    err = E.validate_name(name, [s.name for s in E.list_sites()])
    if err:
        return False, err
    site = E.Site(name=name, file="", managed=True, type=E.TYPE_STATIC, domains=domains, port=80, root=E.web_root().rstrip("/") + "/" + name)
    out = E.save_site(site, start=True, creating=True)
    if not out.ok:
        return False, out.message if hasattr(out, "message") else str(out)
    ok, msg = link(name, repo, branch)
    if not ok:
        return False, msg
    plan, msg = make_plan(name, force=True)
    if not plan:
        return False, f"Сайт создан, но репозиторий не скачался: {msg}"
    return apply(plan)


def describe(name: str) -> Optional[Dict[str, Any]]:
    cfg = get(name)
    if not cfg:
        return None
    dep = cfg.get("deployed", "")
    subj = git(_src(name), "log", "-1", "--format=%s", dep).out.strip() if dep and os.path.isdir(_src(name)) else ""
    return {"repo": short_repo(cfg["url"]), "branch": cfg["branch"], "deployed": dep[:7], "subject": subj[:60],
            "can_undo": bool(cfg.get("can_undo")), "history": cfg.get("history", [])}
