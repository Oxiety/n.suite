"""Права на файлы и папки — для людей: дерево каталогов, понятные слова вместо цифр, предпросмотр и откат.

Аналогия, на которой всё держится: папка — это комната, файл — вещь в ней. У комнаты есть Хозяин, его Семья (группа)
и Гости (все остальные). Каждому можно разрешить три вещи: смотреть, менять, входить / запускать.
Логика (планы, снимки, откат, проверки) не зависит от терминала и покрыта тестами.
"""
from __future__ import annotations

import grp
import json
import os
import pwd
import shlex
import stat
import time
from typing import Any, Dict, List, Optional, Tuple

from . import core
from nui import term as ui
from nui.term import C, G, Term, box, frame, menu, message, confirm, prompt_text, pad, st, spinner

SNAP_DIR = core.P("/var/lib/n-vps-stk/perms-undo")
SNAP_LIMIT = 20000            # больше записей — откат не сохраняем (и честно говорим об этом)
TREE_LIMIT = 400              # детей на папку в дереве
ROLES = (("u", "Хозяин", "тот, кому всё принадлежит"), ("g", "Семья (группа)", "люди из одной группы"),
         ("o", "Гости", "все остальные на сервере"))
BITS = (("r", "смотреть"), ("w", "менять"), ("x", "входить/запускать"))

# Системные места: целиком и рекурсивно трогать нельзя — сломается сервер.
SYSTEM_ROOTS = ("/bin", "/boot", "/dev", "/etc", "/lib", "/lib32", "/lib64", "/libx32", "/proc", "/run", "/sbin", "/sys", "/usr")
TOP_LEVEL = ("/", "/var", "/opt", "/srv", "/home", "/mnt", "/media", "/root", "/snap", "/tmp")

DIR_WORDS = {"r": "смотреть, что лежит внутри", "w": "класть, удалять и переименовывать", "x": "заходить внутрь"}
FILE_WORDS = {"r": "читать", "w": "менять", "x": "запускать как программу"}

# Готовые режимы: (код, название, (права на папки, права на файлы), объяснение, опасно?)
PRESETS = [
    ("private", "Только хозяин", (0o700, 0o600), "Хозяин делает что угодно, семья и гости даже не видят. Для ключей, паролей, личного.", False),
    ("team", "Хозяин и семья — всё", (0o770, 0o660), "Хозяин и группа читают и правят. Гости — ничего. Для общей рабочей папки.", False),
    ("team_read", "Семья смотрит, правит хозяин", (0o750, 0o640), "Группа может смотреть, менять — только хозяин. Гости — ничего.", False),
    ("public_read", "Все смотрят, правит хозяин", (0o755, 0o644), "Классика для сайтов: любой прочитает, поменять может только хозяин.", False),
    ("open", "Все могут всё", (0o777, 0o666), "Любой пользователь сервера может всё удалить и подменить. Почти всегда плохая идея.", True),
]
LEVELS = [("read", "Только смотреть", "rX", "может открывать и читать, но не менять"),
          ("change", "Смотреть и менять", "rwX", "может читать, править, добавлять и удалять"),
          ("full", "Полный доступ", "rwx", "то же самое + запускать программы")]


# ───────────────────────── чтение состояния ─────────────────────────

class Info:
    def __init__(self, path: str) -> None:
        self.path = path
        self.real = os.path.realpath(path)
        st_ = os.lstat(path)
        self.is_link = stat.S_ISLNK(st_.st_mode)
        tgt = os.stat(path) if self.is_link else st_
        self.is_dir = stat.S_ISDIR(tgt.st_mode)
        self.mode = stat.S_IMODE(tgt.st_mode)
        self.uid, self.gid = tgt.st_uid, tgt.st_gid
        self.owner, self.group = uid_name(self.uid), gid_name(self.gid)
        self.acl = read_acl(self.real)


def uid_name(uid: int) -> str:
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def gid_name(gid: int) -> str:
    try:
        return grp.getgrgid(gid).gr_name
    except KeyError:
        return str(gid)


def mode_str(mode: int) -> str:
    return "".join(c if mode & (1 << (8 - i)) else "-" for i, c in enumerate("rwxrwxrwx"))


def read_acl(path: str) -> List[Tuple[str, str, str]]:
    """Дополнительные записи ACL: [(user|group, имя, rwx)]. Пусто, если getfacl нет."""
    if not core.have("getfacl"):
        return []
    r = core.run(["getfacl", "-p", "-c", "--", path], timeout=10)
    out = []
    for ln in r.out.splitlines():
        p = ln.split(":")
        if len(p) == 3 and p[0] in ("user", "group") and p[1] and not ln.startswith("default"):
            out.append((p[0], p[1], p[2].split()[0]))
    return out


def bit_words(bits: str, is_dir: bool) -> str:
    words = DIR_WORDS if is_dir else FILE_WORDS
    got = [words[b] for b in "rwx" if b in bits]
    if is_dir and "r" in bits and "x" not in bits:
        return "видит имена, но зайти не может"
    if is_dir and "w" in bits and "x" not in bits:
        return "ничего: чтобы менять, надо ещё и «входить»"
    return ", ".join(got) if got else "ничего"


def level_name(bits: str) -> str:
    if "w" in bits:
        return "полный доступ" if "x" in bits else "смотреть и менять"
    return "только смотреть" if "r" in bits else "ничего"


def explain(info: Info) -> List[str]:
    """Права словами, по аналогии с домом."""
    kind = "Папка (комната)" if info.is_dir else "Файл (вещь)"
    lines = [f"{kind}: {info.real}", f"Хозяин: {info.owner} · Семья (группа): {info.group}", f"Сейчас: {mode_str(info.mode)}  ({info.mode:03o})", ""]
    for i, (key, title, _hint) in enumerate(ROLES):
        bits = "".join(c for j, c in enumerate("rwx") if info.mode & (1 << (8 - (i * 3 + j))))
        who = {"u": info.owner, "g": info.group, "o": "все остальные"}[key]
        lines.append(f"{title} ({who}): {bits_label(bits)} — {bit_words(bits, info.is_dir)}")
    for kind_, name, bits in info.acl:
        lines.append(f"{'' if kind_ == 'user' else ''} Отдельно для {name}: {bits_label(bits)} — {bit_words(bits, info.is_dir)}")
    if info.mode & 0o002 and not info.mode & 0o1000:
        lines += ["", "[!] Гости могут менять — это опасно."]
    if "/.ssh" in info.real and info.mode & 0o077:
        lines += ["", "[!] Для .ssh нужны строгие права (700 на папку, 600 на ключи) — иначе вход по ключу откажет."]
    return lines


def bits_label(bits: str) -> str:
    return "".join(c if c in bits else "–" for c in "rwx")


def local_users() -> List[str]:
    out = []
    for p in pwd.getpwall():
        if (p.pw_uid == 0 or p.pw_uid >= 1000) and p.pw_shell not in ("/usr/sbin/nologin", "/sbin/nologin", "/bin/false") and p.pw_uid < 65534:
            out.append(p.pw_name)
    return sorted(out, key=lambda n: (n != "root", n))


def local_groups() -> List[str]:
    return sorted(g.gr_name for g in grp.getgrall() if g.gr_gid == 0 or 1000 <= g.gr_gid < 65534)


def invoker() -> str:
    return os.environ.get("STK_INVOKER") or os.environ.get("SUDO_USER") or ""


# ───────────────────────── безопасность ─────────────────────────

def under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def guard(path: str, recursive: bool) -> Tuple[str, str]:
    """('ok'|'danger'|'block', причина). block — не делаем вовсе; danger — только с особым подтверждением."""
    real = os.path.realpath(path)
    if real in TOP_LEVEL and real != "/tmp":
        return "block", "Это корневая системная папка целиком. Выберите папку внутри неё."
    if any(real == r for r in SYSTEM_ROOTS):
        return "block", "Это системная папка. Менять её права целиком — верный способ сломать сервер."
    if recursive and any(under(real, r) for r in SYSTEM_ROOTS):
        return "block", "Рекурсивно менять права внутри системных каталогов нельзя: сервер перестанет загружаться."
    if any(under(real, r) for r in SYSTEM_ROOTS):
        return "danger", "Это системный каталог: меняй, только если точно знаете, что делаете."
    return "ok", ""


# ───────────────────────── план действий ─────────────────────────

class Plan:
    """Что будет сделано: человеческим языком и командами (чтобы заодно учиться)."""

    def __init__(self, path: str, recursive: bool) -> None:
        self.path, self.recursive = os.path.realpath(path), recursive
        self.words: List[str] = []
        self.cmds: List[str] = []
        self.ops: List[Tuple[Any, ...]] = []
        self.warn: List[str] = []

    def sym(self, bits9: int) -> str:
        parts = []
        for i, k in enumerate("ugo"):
            b = "".join(c for j, c in enumerate("rwx") if bits9 & (1 << (8 - (i * 3 + j))))
            parts.append(f"{k}={b}")
        return ",".join(parts)


def plan_mode(path: str, dir_mode: int, file_mode: int, recursive: bool, title: str) -> Plan:
    p = Plan(path, recursive)
    q = shlex.quote(p.path)
    isdir = os.path.isdir(p.path)
    if recursive and isdir:
        p.words.append(f"{title}: для папок и всего внутри. Файлы не станут запускаемыми, если уже не были.")
        sym = p.sym(dir_mode).replace("x", "X")
        p.cmds.append(f"chmod -R {sym} {q}")
    else:
        p.words.append(f"{title}: только для «{os.path.basename(p.path) or '/'}».")
        p.cmds.append(f"chmod {dir_mode if isdir else file_mode:03o} {q}")
    p.ops.append(("mode", dir_mode, file_mode, recursive and isdir))
    if dir_mode & 0o002 or (not isdir and file_mode & 0o002):
        p.warn.append("Гости смогут менять и удалять. Любой пользователь сервера (и взломанная программа) сможет подменить содержимое.")
    return p


def plan_owner(path: str, user: Optional[str], group: Optional[str], recursive: bool) -> Plan:
    p = Plan(path, recursive)
    spec = (user or "") + (":" + group if group else "")
    isdir = os.path.isdir(p.path)
    p.words.append(f"Хозяином станет {user}" if user else "Хозяин не меняется")
    if group:
        p.words[-1] += f", группой — {group}"
    p.words[-1] += " (для всего внутри)." if recursive and isdir else "."
    p.cmds.append(f"chown {'-R ' if recursive and isdir else ''}{spec} {shlex.quote(p.path)}")
    p.ops.append(("owner", user, group, recursive and isdir))
    p.warn.append("Прежний хозяин может потерять доступ, если у него не останется прав через группу или гостей.")
    return p


def plan_acl(path: str, name: str, kind: str, bits: str, recursive: bool) -> Plan:
    p = Plan(path, recursive)
    isdir = os.path.isdir(p.path)
    tag = "u" if kind == "user" else "g"
    rec = recursive and isdir
    shown = bits.replace("X", "")                       # X = «входить только в папки», на словах это не «запускать»
    p.words.append(f"{'Пользователь' if tag == 'u' else 'Группа'} {name} получит доступ: {level_name(shown)} "
                   f"({bit_words(shown + ('x' if isdir and 'X' in bits else ''), isdir)}). Хозяин и остальные права не меняются.")
    q = shlex.quote(p.path)
    p.cmds.append(f"setfacl {'-R ' if rec else ''}-m {tag}:{name}:{bits} {q}")
    if isdir:
        p.cmds.append(f"setfacl {'-R ' if rec else ''}-d -m {tag}:{name}:{bits} {q}     # и для будущих файлов")
        p.words.append("Новые файлы в папке тоже будут доступны.")
    p.ops.append(("acl", tag, name, bits, rec, isdir))
    return p


def plan_revoke(path: str, name: str, kind: str, recursive: bool) -> Plan:
    p = Plan(path, recursive)
    tag = "u" if kind == "user" else "g"
    isdir = os.path.isdir(p.path)
    rec = recursive and isdir
    p.words.append(f"У {name} отберём отдельный доступ (останется только то, что даёт хозяин/группа/гости).")
    q = shlex.quote(p.path)
    p.cmds.append(f"setfacl {'-R ' if rec else ''}-x {tag}:{name} {q}")
    if isdir:
        p.cmds.append(f"setfacl {'-R ' if rec else ''}-d -x {tag}:{name} {q}")
    p.ops.append(("revoke", tag, name, rec, isdir))
    return p


# ───────────────────────── снимки и откат ─────────────────────────

def walk(path: str, recursive: bool):
    yield path
    if recursive and os.path.isdir(path) and not os.path.islink(path):
        for base, dirs, files in os.walk(path, followlinks=False):
            for n in dirs + files:
                yield os.path.join(base, n)


def snapshot(plan: Plan) -> Optional[str]:
    """Сохраняет режимы и владельцев всего, что затронет план. None — слишком много, откат не сделать."""
    entries = []
    for i, p in enumerate(walk(plan.path, plan.recursive)):
        if i >= SNAP_LIMIT:
            return None
        try:
            s = os.lstat(p)
        except OSError:
            continue
        entries.append([p, stat.S_IMODE(s.st_mode), s.st_uid, s.st_gid, stat.S_ISLNK(s.st_mode)])
    acl_txt = ""
    if core.have("getfacl") and any(o[0] in ("acl", "revoke") for o in plan.ops):
        r = core.run(["getfacl", "-pR" if plan.recursive else "-p", "--", plan.path], timeout=60)
        acl_txt = r.out[:4_000_000]
    os.makedirs(SNAP_DIR, exist_ok=True)
    name = time.strftime("%Y%m%d-%H%M%S") + f"-{os.getpid()}.json"
    core.atomic_write(os.path.join(SNAP_DIR, name), json.dumps({"path": plan.path, "ts": int(time.time()), "what": plan.words[:1],
                                                                 "entries": entries, "acl": acl_txt}, ensure_ascii=False), 0o600)
    for old in sorted(os.listdir(SNAP_DIR))[:-20]:                   # храним 20 последних
        try:
            os.unlink(os.path.join(SNAP_DIR, old))
        except OSError:
            pass
    return name


def snapshots() -> List[Dict[str, Any]]:
    out = []
    try:
        names = sorted(os.listdir(SNAP_DIR), reverse=True)
    except OSError:
        return out
    for n in names[:10]:
        try:
            with open(os.path.join(SNAP_DIR, n), encoding="utf-8") as fh:
                d = json.load(fh)
            out.append({"id": n, "path": d["path"], "ts": d["ts"], "what": (d.get("what") or [""])[0], "count": len(d["entries"])})
        except (OSError, ValueError, KeyError):
            continue
    return out


def undo(snap_id: str) -> Tuple[bool, str]:
    if "/" in snap_id or not snap_id.endswith(".json"):
        return False, "странное имя снимка"
    try:
        with open(os.path.join(SNAP_DIR, snap_id), encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return False, "снимок не найден"
    bad = 0
    for path, mode, uid, gid, link in d["entries"]:
        try:
            os.lchown(path, uid, gid)
            if not link:
                os.chmod(path, mode)
        except OSError:
            bad += 1
    if d.get("acl") and core.have("setfacl"):
        core.run(["setfacl", "--restore=-"], input=d["acl"], timeout=120)
    core.audit("perms undo", f"{d['path']} ({len(d['entries'])} объектов, не удалось: {bad})")
    return True, f"Вернул как было: {len(d['entries']) - bad} из {len(d['entries'])}" + (f" (не удалось: {bad})" if bad else "")


# ───────────────────────── выполнение ─────────────────────────

def execute(plan: Plan) -> Tuple[bool, List[str], Optional[str]]:
    """Применяет план. Возвращает (успех, сообщения, id снимка для отката)."""
    verdict, why = guard(plan.path, plan.recursive)
    if verdict == "block":
        return False, [why], None
    snap = snapshot(plan)
    msgs: List[str] = []
    ok = True
    for op in plan.ops:
        if op[0] == "mode":
            _, dmode, fmode, rec = op
            n = apply_mode(plan.path, dmode, fmode, rec)
            msgs.append(f"Права обновлены: {n} объектов")
        elif op[0] == "owner":
            _, user, group, rec = op
            try:
                uid = pwd.getpwnam(user).pw_uid if user else -1
                gid = grp.getgrnam(group).gr_gid if group else -1
            except KeyError as exc:
                return False, [f"Нет такого пользователя/группы: {exc.args[0]}"], snap
            bad = 0
            n = 0
            for p in walk(plan.path, rec):
                try:
                    os.lchown(p, uid, gid)
                    n += 1
                except OSError:
                    bad += 1
            msgs.append(f"Хозяин/группа изменены: {n} объектов" + (f", не удалось: {bad}" if bad else ""))
            ok = ok and bad == 0
        elif op[0] in ("acl", "revoke"):
            if not core.have("setfacl"):
                return False, ["Нет программы setfacl. Поставьте: sudo apt install acl"], snap
            for cmd in [c for c in plan.cmds if c.startswith("setfacl")]:
                parts = shlex.split(cmd.split("     #")[0])
                r = core.run(parts, timeout=120)
                if not r.ok:
                    return False, [r.text[-300:] or "setfacl завершился с ошибкой"], snap
            msgs.append("Доступ настроен")
    core.audit("perms", f"{plan.path} · " + " | ".join(plan.cmds))
    return ok, msgs, snap


def apply_mode(path: str, dir_mode: int, file_mode: int, recursive: bool) -> int:
    n = 0
    for p in walk(path, recursive):
        try:
            if os.path.islink(p) and p != path:
                continue
            s = os.stat(p)
            special = stat.S_IMODE(s.st_mode) & 0o7000                  # setuid/setgid/sticky сохраняем как были
            if stat.S_ISDIR(s.st_mode):
                new = dir_mode
            else:
                new = file_mode
                if recursive and not (stat.S_IMODE(s.st_mode) & 0o111):
                    new &= ~0o111                                         # как X в chmod: файлы сами запускаемыми не становятся
                elif recursive:
                    new |= (new & 0o444) >> 2                             # уже запускаемые остаются запускаемыми там, где есть чтение
            os.chmod(p, new | special)
            n += 1
        except OSError:
            continue
    return n


# ───────────────────────── проверка «кто что может» ─────────────────────────

def access_check(user: str, path: str) -> Dict[str, Any]:
    """Настоящая проверка от имени пользователя (учитывает группы и ACL) + поиск родителя, который не пускает."""
    res: Dict[str, Any] = {"read": None, "write": None, "enter": None, "blocker": None}
    if os.geteuid() != 0 or not core.have("runuser"):
        return res
    def can(flag: str, p: str) -> bool:
        return core.run(["runuser", "-u", user, "--", "test", flag, p], timeout=10).ok
    isdir = os.path.isdir(path)
    res["read"], res["write"] = can("-r", path), can("-w", path)
    res["enter"] = can("-x", path) if isdir else can("-x", path)
    cur = os.path.dirname(os.path.realpath(path))
    chain = []
    while cur and cur != "/":
        chain.append(cur)
        cur = os.path.dirname(cur)
    for d in reversed(chain):                                            # от корня к цели — первый непроходимый
        if not can("-x", d):
            res["blocker"] = d
            break
    return res


def plan_open_parents(path: str, user: str, blocker: str) -> Plan:
    """Открыть проход (только «входить») на родителях, которые не пускают пользователя."""
    p = Plan(blocker, False)
    p.words.append(f"{user} сможет проходить через «{blocker}» к нужной папке (право «входить») — без права смотреть или менять в ней.")
    p.cmds.append(f"setfacl -m u:{user}:x {shlex.quote(blocker)}")
    p.ops.append(("acl", "u", user, "x", False, True))
    return p


# ───────────────────────── текстовый вывод ─────────────────────────

def plain(path: str) -> int:
    try:
        info = Info(path)
    except OSError as exc:
        print(f"Не могу прочитать {path}: {exc.strerror}")
        return 1
    print("\n".join(explain(info)))
    return 0


# ───────────────────────── интерфейс: дерево ─────────────────────────

class Node:
    __slots__ = ("path", "name", "is_dir", "depth", "open", "kids", "err", "more", "last", "owner", "mode")

    def __init__(self, path: str, depth: int) -> None:
        self.path, self.depth = path, depth
        self.name = os.path.basename(path) or "/"
        try:
            s = os.lstat(path)
            self.is_dir = stat.S_ISDIR(os.stat(path).st_mode) if stat.S_ISLNK(s.st_mode) else stat.S_ISDIR(s.st_mode)
            self.owner, self.mode = uid_name(s.st_uid), stat.S_IMODE(s.st_mode)
        except OSError:
            self.is_dir, self.owner, self.mode = False, "?", 0
        self.open, self.kids, self.err, self.more, self.last = False, [], "", 0, False


def load_kids(node: Node, hidden: bool) -> None:
    node.kids, node.err, node.more = [], "", 0
    try:
        names = sorted(os.listdir(node.path), key=lambda n: (not os.path.isdir(os.path.join(node.path, n)), n.lower()))
    except PermissionError:
        node.err = "нет доступа посмотреть, что внутри"
        return
    except OSError as exc:
        node.err = exc.strerror or "ошибка"
        return
    if not hidden:
        names = [n for n in names if not n.startswith(".")]
    if len(names) > TREE_LIMIT:
        node.more = len(names) - TREE_LIMIT
        names = names[:TREE_LIMIT]
    node.kids = [Node(os.path.join(node.path, n) if node.path != "/" else "/" + n, node.depth + 1) for n in names]
    if node.kids:
        node.kids[-1].last = True


def flatten(root: Node) -> List[Node]:
    out: List[Node] = []

    def rec(n: Node) -> None:
        out.append(n)
        if n.open:
            for k in n.kids:
                rec(k)
    rec(root)
    return out


def ancestors_open(root: Node, target: str, hidden: bool) -> None:
    """Раскрывает дерево до target."""
    node = root
    if not node.open:
        node.open = True
        load_kids(node, hidden)
    parts = [p for p in os.path.relpath(target, root.path).split(os.sep) if p and p != "."]
    for part in parts:
        nxt = next((k for k in node.kids if k.name == part), None)
        if not nxt or not nxt.is_dir:
            return
        nxt.open = True
        load_kids(nxt, hidden)
        node = nxt


def tree_lines(rows: List[Node], idx: int, top: int, h: int, w: int, compact: bool) -> List[str]:
    uni = G["h"] != "-"
    out = []
    # линии-«веточки»: для каждого узла по цепочке родителей
    for i in range(top, min(len(rows), top + h)):
        n = rows[i]
        guides = ""
        # собираем префикс по предкам
        anc = []
        cur_depth = n.depth
        j = i - 1
        need = cur_depth - 1
        while need > 0 and j >= 0:
            if rows[j].depth == need:
                anc.append(rows[j])
                need -= 1
            j -= 1
        for a in reversed(anc):
            guides += ("   " if a.last else ("│  " if uni else "|  "))
        if n.depth:
            guides += ("└─ " if n.last else "├─ ") if uni else ("`- " if n.last else "|- ")
        icon = (("\U0001F4C2 " if n.open else "\U0001F4C1 ") if uni else ("[-] " if n.open else "[+] ")) if n.is_dir else ("\U0001F4C4 " if uni else "    ")
        warn = n.mode & 0o002 and not n.mode & 0o1000 and n.is_dir or (not n.is_dir and n.mode & 0o002)
        label = guides + icon + n.name + ("/" if n.is_dir and n.name != "/" else "")
        right = "" if compact else f"{n.owner:<10.10} {mode_str(n.mode)}"
        room = w - 6 - (0 if compact else 22)
        base = ui.clip(label, max(room, 8))
        if i == idx:
            ln = st(f" {G['sel']} ", C.acc, C.selbg) + st(pad(base, max(room, 8)), C.white, C.selbg, bold=True) + (st(" " + right, C.text, C.selbg) if right else "")
            ln = ln + st(" " * max(w - 4 - ui.vlen(ln), 0), C.white, C.selbg)
        else:
            ln = "   " + st(pad(base, max(room, 8)), C.acc if n.is_dir else C.text) + (" " + st(right, C.bad if warn else C.dim) if right else "")
        out.append(ln)
        if n.open and n.err:
            pass
    return out


def run_tree(term: Term, start: str = "") -> None:
    start = os.path.realpath(start or invoker_home() or "/")
    hidden = False
    root = Node("/", 0)
    ancestors_open(root, start if os.path.isdir(start) else os.path.dirname(start), hidden)
    rows = flatten(root)
    idx = next((i for i, n in enumerate(rows) if n.path == start), 0)
    top = max(idx - 8, 0)                                  # цель по центру, чтобы видеть и родителей, и вложенное
    status: Optional[Tuple[str, str]] = None
    while True:
        w, h = term.size()
        avail = max(h - 8, 3)
        idx = max(0, min(idx, len(rows) - 1))
        if idx < top:
            top = idx
        if idx >= top + avail:
            top = idx - avail + 1
        cur = rows[idx]
        compact = ui.is_compact(w)
        body = [st(" Куда нужен доступ? Найдите папку или файл. ", C.dim), ""]
        info_line = f"{cur.path}"
        if cur.err:
            info_line += "  — " + cur.err
        info_lines = ui.wrap(info_line, max(w - 3, 10))[:4]
        body += tree_lines(rows, idx, top, max(avail - (len(info_lines) - 1), 3), w, compact)
        body += [""] + [" " + st(x, C.dim) for x in info_lines]
        term.render(frame(term, body, [("→", "раскрыть"), ("←", "свернуть"), ("Enter", "права"), ("/", "путь"), ("H", "скрытые"), ("Esc", "назад")], status, crumbs=["Права"]))
        status = None
        k = term.key(timeout=1.0)
        if k is None or k == "resize":
            continue
        if k == "up":
            idx -= 1
        elif k == "down":
            idx += 1
        elif k == "pgup":
            idx -= avail - 1
        elif k == "pgdn":
            idx += avail - 1
        elif k == "home":
            idx = 0
        elif k == "end":
            idx = len(rows) - 1
        elif k == "right" and cur.is_dir:
            if not cur.open:
                cur.open = True
                load_kids(cur, hidden)
                rows = flatten(root)
            elif cur.kids:
                idx += 1
        elif k == "left":
            if cur.open:
                cur.open = False
                rows = flatten(root)
            else:
                par = os.path.dirname(cur.path)
                idx = next((i for i, n in enumerate(rows) if n.path == par), idx)
        elif k in ("enter", " "):
            edit(term, cur.path)
            for n in rows:
                if n.path == cur.path:
                    n.mode = Node(n.path, 0).mode
                    n.owner = Node(n.path, 0).owner
        elif k == "/":
            v = prompt_text(term, "Перейти", "Полный путь", default=cur.path, validator=lambda s: None if os.path.exists(s.strip()) else "Такого пути нет")
            if v:
                tgt = os.path.realpath(v.strip())
                ancestors_open(root, tgt if os.path.isdir(tgt) else os.path.dirname(tgt), hidden)
                rows = flatten(root)
                idx = next((i for i, n in enumerate(rows) if n.path == tgt), idx)
        elif ui.hk(k) == "h":
            hidden = not hidden
            keep = cur.path
            for n in rows:
                if n.open:
                    load_kids(n, hidden)
            ancestors_open(root, keep if os.path.isdir(keep) else os.path.dirname(keep), hidden)
            rows = flatten(root)
            idx = next((i for i, n in enumerate(rows) if n.path == keep), 0)
            status = ("info", "Скрытые файлы показаны" if hidden else "Скрытые файлы спрятаны")
        elif ui.hk(k) == "r":
            for n in rows:
                if n.open:
                    load_kids(n, hidden)
            rows = flatten(root)
        elif k == "esc" or ui.hk(k) == "q":
            return


def invoker_home() -> str:
    u = invoker()
    try:
        return pwd.getpwnam(u).pw_dir if u else ""
    except KeyError:
        return ""


# ───────────────────────── интерфейс: редактор прав ─────────────────────────

def pick_user(term: Term, title: str, default: str = "") -> Optional[str]:
    users = local_users()
    me = invoker()
    items = [(u, f"{u}{'  ← это вы' if u == me else ''}", "") for u in users]
    items.append(("__other", "Ввести имя вручную", ""))
    sel = users.index(me) if me in users else 0
    v = menu(term, title, items, selected=sel, subtitle=["Выберите пользователя:"])
    if v == "__other":
        return prompt_text(term, title, "Имя пользователя", validator=lambda s: None if s.strip() in [p.pw_name for p in pwd.getpwall()] else "Такого пользователя нет") or None
    return v


def matrix_edit(term: Term, start: int, is_dir: bool) -> Optional[int]:
    """Таблица 3×3: кто (строки) × что (столбцы). Пробел — переключить, Enter — готово."""
    bits = start & 0o777
    r = c = 0
    words = DIR_WORDS if is_dir else FILE_WORDS
    while True:
        w, h = term.size()
        lines = ["Кто может что? Стрелки — выбор, пробел — вкл/выкл, Enter — готово.", ""]
        head = " " * 22 + "".join(pad(b[1], 22, "c") for b in BITS) if w >= 110 else " " * 18 + "".join(pad(k.upper(), 6, "c") for k, _ in BITS)
        lines.append(st(head, C.dim))
        for i, (key, title, _hint) in enumerate(ROLES):
            row = pad(title, 22 if w >= 110 else 18)
            for j, (bk, blabel) in enumerate(BITS):
                on = bits & (1 << (8 - (i * 3 + j)))
                cell = "[x]" if on else "[ ]"
                cell = st(cell, C.ok if on else C.dim, C.selbg if (i, j) == (r, c) else None, bold=(i, j) == (r, c))
                row += pad(cell, 22 if w >= 110 else 6, "c")
            lines.append(row)
        lines += ["", st(f"Получится: {mode_str(bits)}  ({bits:03o})", C.acc, bold=True), ""]
        for i, (key, title, _h) in enumerate(ROLES):
            b = "".join(ch for j, ch in enumerate("rwx") if bits & (1 << (8 - (i * 3 + j))))
            lines.append(f"{title}: {bit_words(b, is_dir)}")
        lines += ["", st("R = " + words["r"] + " · W = " + words["w"] + " · X = " + words["x"], C.dim)]
        term.render(frame(term, [""] + [seg for x in lines for seg in (ui.wrap_ansi(x, w - 2))], [("←↑↓→", "выбор"), ("Space", "вкл/выкл"), ("Enter", "готово"), ("Esc", "отмена")], crumbs=["Права", "Тонко"]))
        k = term.key(timeout=1.0)
        if k is None or k == "resize":
            continue
        if k == "up":
            r = (r - 1) % 3
        elif k == "down":
            r = (r + 1) % 3
        elif k == "left":
            c = (c - 1) % 3
        elif k == "right":
            c = (c + 1) % 3
        elif k == " ":
            bits ^= 1 << (8 - (r * 3 + c))
        elif k == "enter":
            return bits
        elif k == "esc":
            return None


def show_plan(term: Term, plan: Plan) -> bool:
    verdict, why = guard(plan.path, plan.recursive)
    if verdict == "block":
        message(term, "Так нельзя", [why, "", "Выберите папку поглубже — например, конкретный проект или каталог сайта."], "err")
        return False
    lines = [*plan.words, ""]
    if plan.warn:
        lines += ["[!] " + x for x in plan.warn] + [""]
    if verdict == "danger":
        lines += ["[!] " + why, ""]
    lines += ["Что будет выполнено (для общего развития):", *("  " + c for c in plan.cmds), "", "Откат: пункт «← Откатить» в этом разделе."]
    if plan.recursive:
        n = sum(1 for i, _ in enumerate(walk(plan.path, True)) if i < SNAP_LIMIT + 1)
        if n > SNAP_LIMIT:
            lines += ["", f"[!] Объектов больше {SNAP_LIMIT} — откат сохранить не получится."]
    danger = verdict == "danger" or bool(plan.warn)
    if not confirm(term, lines, "Применить?", danger=danger, yes="Применить", no="Отмена"):
        return False
    if verdict == "danger":
        v = prompt_text(term, "Системный каталог", "Напишите «понимаю», чтобы продолжить", validator=lambda s: None if s.strip().lower() == "понимаю" else "Нужно слово «понимаю»")
        return bool(v)
    return True


def run_plan(term: Term, plan: Plan) -> Optional[str]:
    if not show_plan(term, plan):
        return None
    ok, msgs, snap = spinner(term, "Применяю…", lambda: execute(plan))
    message(term, "Готово" if ok else "Не получилось", msgs + (["", "Можно откатить (пункт «Откатить»)."] if ok and snap else []), "ok" if ok else "err")
    return snap if ok else None


def edit(term: Term, path: str) -> None:
    if not core.is_root():
        message(term, "Нужны права администратора", ["Менять права может только root. Запустите STK через sudo."], "warn")
        return
    status: Optional[Tuple[str, str]] = None
    idx = 0
    while True:
        try:
            info = Info(path)
        except OSError as exc:
            message(term, "Не могу прочитать", [str(exc.strerror)], "err")
            return
        sub = explain(info)
        items = [("a", "Дать доступ человеку", "самый простой путь: «хочу, чтобы Вася мог сюда»"),
                 ("p", "Готовый режим", "пара кликов: «только я», «все смотрят» и т. п."),
                 ("m", "Тонко: галочки", "своя таблица: кто и что может"),
                 ("o", "Сменить хозяина", "передать папку другому пользователю/группе"),
                 ("r", "[x] Забрать доступ у человека", "убрать отдельный доступ, выданный раньше"),
                 ("c", "Проверить доступ", "кто на самом деле что может (учитывая родителей)"),
                 ("u", "← Откатить", "вернуть как было до последнего изменения")]
        v = menu(term, "Права: " + (os.path.basename(info.real) or "/"), items, subtitle=sub, selected=idx, width=100, status=status,
                 hints=[("↑↓", "выбор"), ("Enter", "выбрать"), ("Esc", "назад")])
        status = None
        if v is None:
            return
        idx = [i[0] for i in items].index(v)
        try:
            status = handle(term, info, v)
        except (OSError, ValueError) as exc:
            status = ("err", f"Ошибка: {exc}")


def ask_recursive(term: Term, info: Info) -> Optional[bool]:
    if not info.is_dir:
        return False
    r = menu(term, "Куда применить?", [("one", "Только эту папку", "содержимое внутри не трогаем"),
                                        ("all", "Папку и всё внутри", "рекурсивно (если внутри много файлов — это надолго)")],
             subtitle=["Применить к самой папке или ко всему, что в ней лежит?"])
    return None if r is None else r == "all"


def handle(term: Term, info: Info, action: str) -> Optional[Tuple[str, str]]:
    path = info.real
    if action == "a":
        user = pick_user(term, "Кому дать доступ?")
        if not user:
            return None
        lv = menu(term, f"Что можно {user}?", [(k, lab, desc) for k, lab, _b, desc in LEVELS])
        if not lv:
            return None
        bits = next(b for k, _l, b, _d in LEVELS if k == lv)
        rec = ask_recursive(term, info)
        if rec is None:
            return None
        snap = run_plan(term, plan_acl(path, user, "user", bits, rec))
        if snap is None:
            return None
        chk = access_check(user, path)
        if chk["blocker"]:
            if confirm(term, [f"Доступ выдан, но {user} всё равно не доберётся: родительская папка", f"  {chk['blocker']}", "не пускает внутрь.", "",
                              "Открыть проход (только «входить» — без права смотреть и менять там)?"], "Родитель не пускает", yes="Открыть", no="Не надо"):
                run_plan(term, plan_open_parents(path, user, chk["blocker"]))
            return ("warn", "Проверьте доступ ещё раз (пункт «Проверить доступ»)")
        return ("ok", f"{user} получил доступ" + (f": читать {'✓' if chk['read'] else '✗'}, менять {'✓' if chk['write'] else '✗'}" if chk["read"] is not None else ""))
    if action == "p":
        v = menu(term, "Готовый режим", [(k, lab, desc) for k, lab, _m, desc, _d in PRESETS], subtitle=["Выберите, кто что может:"], width=100)
        if not v:
            return None
        _k, lab, (dm, fm), desc, danger = next(x for x in PRESETS if x[0] == v)
        rec = ask_recursive(term, info)
        if rec is None:
            return None
        plan = plan_mode(path, dm, fm, rec, lab)
        plan.words.append(desc)
        return ("ok", "Режим применён") if run_plan(term, plan) else None
    if action == "m":
        bits = matrix_edit(term, info.mode, info.is_dir)
        if bits is None:
            return None
        rec = ask_recursive(term, info)
        if rec is None:
            return None
        fbits = bits & ~0o111 if rec else bits
        return ("ok", "Права применены") if run_plan(term, plan_mode(path, bits, fbits, rec, "Свои права")) else None
    if action == "o":
        u = pick_user(term, "Новый хозяин")
        if not u:
            return None
        g = menu(term, "Группа", [("keep", "Оставить как есть", ""), ("same", f"Как у пользователя {u}", ""), ("pick", "Выбрать группу…", "")])
        group = None
        if g == "same":
            group = gid_name(pwd.getpwnam(u).pw_gid)
        elif g == "pick":
            gs = local_groups()
            group = menu(term, "Группа", [(x, x, "") for x in gs]) if gs else None
        elif g is None:
            return None
        rec = ask_recursive(term, info)
        if rec is None:
            return None
        return ("ok", "Хозяин изменён") if run_plan(term, plan_owner(path, u, group, rec)) else None
    if action == "r":
        entries = [(f"{k}:{n}", f"{'' if k == 'user' else ''} {n} — {level_name(b)}", "") for k, n, b in info.acl]
        if not entries:
            message(term, "Нечего забирать", ["Отдельных доступов для людей тут нет — права задаются только хозяином, группой и гостями."], "info")
            return None
        v = menu(term, "У кого забрать?", entries)
        if not v:
            return None
        kind, name = v.split(":", 1)
        rec = ask_recursive(term, info)
        if rec is None:
            return None
        return ("ok", "Доступ отобран") if run_plan(term, plan_revoke(path, name, kind, rec)) else None
    if action == "c":
        user = pick_user(term, "Для кого проверить?")
        if not user:
            return None
        r = spinner(term, "Проверяю…", lambda: access_check(user, path))
        if r["read"] is None:
            message(term, "Проверка недоступна", ["Нужен root и программа runuser."], "warn")
            return None
        yn = lambda b: "✓ да" if b else "✗ нет"       # noqa: E731
        lines = [f"Как видит {path} пользователь {user}:", "", f"смотреть/читать: {yn(r['read'])}", f"менять: {yn(r['write'])}",
                 f"входить/запускать: {yn(r['enter'])}"]
        if r["blocker"]:
            lines += ["", f"[!] Родительская папка {r['blocker']} не пускает {user}. Пока её не открыть, до цели не добраться."]
        message(term, "Результат проверки", lines, "info")
        return None
    if action == "u":
        snaps = snapshots()
        if not snaps:
            message(term, "Откатывать нечего", ["Сохранённых изменений пока нет."], "info")
            return None
        v = menu(term, "Что откатить?", [(s["id"], f"{time.strftime('%d.%m %H:%M', time.localtime(s['ts']))}  {s['path']}", f"{s['count']} объектов") for s in snaps], width=100)
        if not v:
            return None
        if confirm(term, ["Вернуть владельцев и права к состоянию до этого изменения?"], "Откат", yes="Откатить", no="Отмена"):
            ok, msg = undo(v)
            return ("ok" if ok else "err", msg)
    return None


def run_view(term: Term) -> None:
    run_tree(term)
