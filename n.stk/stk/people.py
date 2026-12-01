"""Пользователи и группы: создать и удалить пользователя, заблокировать вход, задать пароль, управлять группами, SSH-ключи.

Аналогия: пользователь — жилец, группа — «семья» с общими ключами от комнат, SSH-ключ — личный ключ от входной двери.
Вся логика (разбор /etc/passwd и /etc/group, проверки, планы команд, установка ключа) не зависит от терминала и покрыта тестами.
Удаление пользователя защищено: нельзя удалить себя, системные учётные записи и последнего администратора;
домашняя папка перед удалением архивируется в /var/lib/n-vps-stk/removed-users/.
"""
from __future__ import annotations

import base64
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import core
from .core import run
from nui import term as ui
from nui.term import Act, C, Col, Term, confirm, list_view, menu, message, prompt_text, spinner, st

NAME_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
NOLOGIN = ("nologin", "false", "sync", "halt", "shutdown")
# Группы с особой силой: объясняем человеку, что он выдаёт.
POWER = {
    "sudo": "может выполнять любые команды от имени администратора — это почти полный контроль над сервером",
    "docker": "может запускать контейнеры, а это де-факто права root на сервере",
    "adm": "может читать системные журналы (там бывают чувствительные данные)",
    "root": "группа главного администратора — выдавать её нельзя",
    "shadow": "может читать хэши паролей — выдавать нельзя",
    "disk": "может читать диски напрямую в обход прав — это почти root",
}
FORBIDDEN_GROUPS = ("root", "shadow", "disk")
USEFUL_GROUPS = ("sudo", "docker", "adm", "www-data", "systemd-journal")
KEY_TYPES = ("ssh-ed25519", "ssh-rsa", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521",
             "sk-ssh-ed25519@openssh.com", "sk-ecdsa-sha2-nistp256@openssh.com")


def invoker() -> str:
    return os.environ.get("STK_INVOKER") or os.environ.get("SUDO_USER") or "root"


# ───────────────────────── чтение ─────────────────────────

@dataclass
class Account:
    name: str
    uid: int
    gid: int
    home: str
    shell: str
    groups: List[str] = field(default_factory=list)
    pw_state: str = "none"          # none (пароля нет), set, locked
    keys: int = 0

    @property
    def can_login(self) -> bool:
        return os.path.basename(self.shell) not in NOLOGIN and bool(self.shell)

    @property
    def is_sudo(self) -> bool:
        return "sudo" in self.groups or self.uid == 0


def _lines(path: str) -> List[List[str]]:
    return [ln.split(":") for ln in core.read_text(core.P(path)).splitlines() if ln and not ln.startswith("#")]


def read_groups() -> Dict[str, Tuple[int, List[str]]]:
    out: Dict[str, Tuple[int, List[str]]] = {}
    for p in _lines("/etc/group"):
        if len(p) >= 4 and p[2].isdigit():
            out[p[0]] = (int(p[2]), [m for m in p[3].split(",") if m])
    return out


def count_keys(home: str) -> int:
    n = 0
    for ln in core.read_text(core.P(os.path.join(home, ".ssh", "authorized_keys"))).splitlines():
        ln = ln.strip()
        if ln and not ln.startswith("#"):
            n += 1
    return n


def accounts(include_system: bool = False) -> List[Account]:
    groups = read_groups()
    gname = {gid: n for n, (gid, _m) in groups.items()}
    shadow = {p[0]: p[1] for p in _lines("/etc/shadow") if len(p) >= 2}
    out: List[Account] = []
    for p in _lines("/etc/passwd"):
        if len(p) < 7 or not p[2].isdigit() or not p[3].isdigit():
            continue
        name, uid, gid = p[0], int(p[2]), int(p[3])
        if not include_system and not (uid == 0 or (uid >= 1000 and name != "nobody")):
            continue
        a = Account(name, uid, gid, p[5], p[6])
        a.groups = ([gname[gid]] if gid in gname else []) + sorted(g for g, (_i, m) in groups.items() if name in m and gname.get(gid) != g)
        h = shadow.get(name, "")
        a.pw_state = "none" if h in ("", "*") else "locked" if h.startswith(("!", "*")) else "set"
        a.keys = count_keys(a.home)
        out.append(a)
    return sorted(out, key=lambda a: (a.uid != 0, a.name))


def find(name: str) -> Optional[Account]:
    return next((a for a in accounts(True) if a.name == name), None)


def group_list() -> List[str]:
    g = read_groups()
    return sorted(n for n, (gid, _m) in g.items() if (gid >= 1000 and n != "nogroup") or n in USEFUL_GROUPS)


# ───────────────────────── проверки ─────────────────────────

def check_name(name: str, existing: Optional[List[str]] = None) -> Optional[str]:
    if not NAME_RE.match(name or ""):
        return "Имя: латинские строчные буквы, цифры, «-» и «_», не длиннее 32 знаков, не с цифры."
    if existing is not None and name in existing:
        return "Такой пользователь уже есть."
    return None


def parse_pubkey(text: str) -> Tuple[Optional[Tuple[str, str, str]], str]:
    """(type, base64, comment) либо (None, понятная ошибка)."""
    t = (text or "").strip()
    if "PRIVATE KEY" in t:
        return None, "Это ПРИВАТНЫЙ ключ — его нельзя никому отдавать и вставлять сюда. Нужен публичный: файл с расширением .pub."
    if "\n" in t or "\r" in t:
        return None, "Нужна одна строка — публичный ключ целиком (одна строка из файла .pub)."
    parts = t.split(None, 2)
    if len(parts) < 2:
        return None, "Не похоже на ключ. Он начинается с «ssh-ed25519» или «ssh-rsa» и состоит из одной длинной строки."
    typ, blob = parts[0], parts[1]
    comment = parts[2] if len(parts) > 2 else ""
    if typ not in KEY_TYPES:
        return None, f"Неизвестный тип «{typ[:30]}». Ожидаю строку, которая начинается с ssh-ed25519 или ssh-rsa."
    try:
        raw = base64.b64decode(blob, validate=True)
        n = int.from_bytes(raw[:4], "big")
        if raw[4:4 + n].decode("ascii") != typ:
            raise ValueError
    except (ValueError, UnicodeDecodeError):
        return None, "Ключ повреждён: скопировался не целиком. Скопируйте всю строку из файла .pub."
    return (typ, blob, comment.replace("\n", " ")[:80]), ""


# ───────────────────────── планы команд ─────────────────────────

Plan = List[List[str]]


def plan_create(name: str, groups: List[str], existing: Optional[List[str]] = None) -> Tuple[Optional[Plan], str]:
    err = check_name(name, existing)
    if err:
        return None, err
    bad = [g for g in groups if g in FORBIDDEN_GROUPS]
    if bad:
        return None, f"Группу «{bad[0]}» выдавать нельзя: {POWER[bad[0]]}."
    cmd = ["useradd", "-m", "-s", "/bin/bash"]
    if groups:
        cmd += ["-G", ",".join(groups)]
    return [cmd + [name]], ""


def plan_group(user: str, group: str, add: bool) -> Tuple[Optional[Plan], str]:
    a = find(user)
    if not a:
        return None, f"Пользователя «{user}» нет."
    if add:
        if group in FORBIDDEN_GROUPS:
            return None, f"Группу «{group}» выдавать нельзя: {POWER[group]}."
        if group in a.groups:
            return None, f"«{user}» уже в группе «{group}»."
        return [["usermod", "-aG", group, user]], ""
    if group not in a.groups:
        return None, f"«{user}» и так не в группе «{group}»."
    if group == "sudo" and user == invoker() and not any("sudo" in x.groups and x.name != user and x.can_login for x in accounts()):
        return None, "Нельзя убрать у себя sudo, пока нет другого администратора: останетесь без управления сервером."
    if group == next((n for n, (gid, _m) in read_groups().items() if gid == a.gid), ""):
        return None, f"«{group}» — основная группа пользователя, её убрать нельзя."
    return [["gpasswd", "-d", user, group]], ""


def group_warning(group: str) -> str:
    return POWER.get(group, "")


REMOVED_DIR = "/var/lib/n-vps-stk/removed-users"


def user_processes(name: str) -> int:
    """Сколько процессов запущено от имени пользователя (0, если узнать нельзя)."""
    r = run(["pgrep", "-c", "-u", name], timeout=10)
    return int(r.out.strip()) if r.ok and r.out.strip().isdigit() else 0


def other_admins(user: str) -> bool:
    return any(x.is_sudo and x.name != user and x.can_login and x.uid != 0 for x in accounts())


def plan_delete(user: str, remove_home: bool) -> Tuple[Optional[Plan], str]:
    a = find(user)
    if not a:
        return None, f"Пользователя «{user}» нет."
    if a.uid < 1000:
        return None, "Это системная учётная запись, её удалять нельзя: сломаются службы сервера."
    if user == invoker():
        return None, "Нельзя удалить себя: вы потеряете доступ к серверу."
    if a.is_sudo and not other_admins(user):
        return None, "Это последний администратор (sudo). Сначала сделайте администратором другого пользователя."
    n = user_processes(user)
    if n:
        return None, f"У «{user}» запущено процессов: {n}. Завершите их или дождитесь выхода пользователя, затем повторите."
    if not remove_home:
        return [["userdel", user]], ""
    home = a.home.rstrip("/")
    if not home.startswith("/home/") or home.count("/") < 2:
        return None, f"Домашняя папка «{a.home}» вне /home: автоматически удалять её небезопасно. Удалите пользователя без папки."
    dest = f"{REMOVED_DIR}/{user}-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"
    return [["mkdir", "-p", "-m", "700", REMOVED_DIR],
            ["tar", "-czf", dest, "-C", os.path.dirname(home), os.path.basename(home)],
            ["chmod", "600", dest],
            ["userdel", "-r", user]], ""


def plan_lock(user: str, lock: bool) -> Tuple[Optional[Plan], str]:
    a = find(user)
    if not a:
        return None, f"Пользователя «{user}» нет."
    if a.uid == 0:
        return None, "Блокировать root нельзя."
    if lock and user == invoker():
        return None, "Нельзя заблокировать себя."
    if lock and a.pw_state == "locked":
        return None, "Вход по паролю уже заблокирован."
    if not lock and a.pw_state != "locked":
        return None, "Блокировки нет."
    return [["usermod", "-L" if lock else "-U", user]], ""


@dataclass
class GroupInfo:
    name: str
    gid: int
    members: List[str]
    primary_of: List[str]

    @property
    def system(self) -> bool:
        return self.gid < 1000 or self.name in FORBIDDEN_GROUPS or self.name == "nogroup"


def groups_info(include_system: bool = False) -> List[GroupInfo]:
    prim: Dict[int, List[str]] = {}
    for a in accounts(True):
        prim.setdefault(a.gid, []).append(a.name)
    out = [GroupInfo(n, gid, m, prim.get(gid, [])) for n, (gid, m) in read_groups().items()]
    if not include_system:
        out = [g for g in out if not g.system or g.name in USEFUL_GROUPS]
    return sorted(out, key=lambda g: (g.system, g.name))


def plan_group_create(name: str) -> Tuple[Optional[Plan], str]:
    if not NAME_RE.match(name or ""):
        return None, "Имя группы: латинские строчные буквы, цифры, «-» и «_», не длиннее 32 знаков, не с цифры."
    if name in read_groups():
        return None, "Такая группа уже есть."
    return [["groupadd", name]], ""


def plan_group_delete(name: str) -> Tuple[Optional[Plan], str]:
    g = read_groups().get(name)
    if g is None:
        return None, f"Группы «{name}» нет."
    gi = next(x for x in groups_info(True) if x.name == name)
    if gi.system:
        return None, "Это системная группа, её удалять нельзя."
    if gi.primary_of:
        return None, "Это основная группа пользователя (" + ", ".join(gi.primary_of) + "): удалите сначала его."
    return [["groupdel", name]], ""


def execute(plan: Plan, label: str) -> Tuple[bool, str]:
    for cmd in plan:
        r = run(cmd, timeout=30)
        if not r.ok:
            core.audit(label, "ОШИБКА: " + r.text[:200])
            return False, (r.text or "команда вернула ошибку").strip()[:300]
    core.audit(label, "; ".join(" ".join(c) for c in plan))
    return True, ""


# ───────────────────────── SSH-ключи ─────────────────────────

def _chown(path: str, a: Account) -> None:
    if core.is_root():
        try:
            os.chown(path, a.uid, a.gid)
        except OSError:
            pass


def install_key(user: str, pubkey: str) -> Tuple[bool, str]:
    """Кладёт публичный ключ в ~/.ssh/authorized_keys с правильными правами. Дубликаты не добавляет."""
    a = find(user)
    if not a:
        return False, f"Пользователя «{user}» нет."
    if not a.can_login:
        return False, f"У «{user}» нет оболочки для входа (shell {a.shell}) — по ключу он не зайдёт."
    parsed, err = parse_pubkey(pubkey)
    if not parsed:
        return False, err
    typ, blob, comment = parsed
    ssh = core.P(os.path.join(a.home, ".ssh"))
    ak = os.path.join(ssh, "authorized_keys")
    os.makedirs(ssh, exist_ok=True)
    os.chmod(ssh, 0o700)
    _chown(ssh, a)
    cur = core.read_text(ak)
    if any(len(l.split()) >= 2 and l.split()[1] == blob for l in cur.splitlines() if not l.startswith("#")):
        return True, "Такой ключ уже был добавлен."
    line = f"{typ} {blob} {comment}".rstrip()
    core.atomic_write(ak, cur + ("" if not cur or cur.endswith("\n") else "\n") + line + "\n", 0o600)
    _chown(ak, a)
    core.audit("ssh-ключ добавлен", f"{user}: {typ} …{blob[-8:]} {comment}")
    return True, "Ключ добавлен."


def remove_key(user: str, index: int) -> Tuple[bool, str]:
    a = find(user)
    if not a:
        return False, "Нет такого пользователя."
    ak = core.P(os.path.join(a.home, ".ssh", "authorized_keys"))
    ls = core.read_text(ak).splitlines()
    keys = [i for i, l in enumerate(ls) if l.strip() and not l.startswith("#")]
    if not 0 <= index < len(keys):
        return False, "Нет такого ключа."
    shutil.copy2(ak, ak + ".stk-bak")
    del ls[keys[index]]
    core.atomic_write(ak, "\n".join(ls) + ("\n" if ls else ""), 0o600)
    _chown(ak, a)
    core.audit("ssh-ключ удалён", f"{user}: №{index + 1}")
    return True, "Ключ удалён (копия — authorized_keys.stk-bak)."


def key_lines(user: str) -> List[str]:
    a = find(user)
    if not a:
        return []
    out = []
    for l in core.read_text(core.P(os.path.join(a.home, ".ssh", "authorized_keys"))).splitlines():
        if l.strip() and not l.startswith("#"):
            p = l.split(None, 2)
            out.append(f"{p[0]} …{p[1][-8:]} {p[2] if len(p) > 2 else ''}".strip() if len(p) >= 2 else l[:40])
    return out


# ───────────────────────── экран ─────────────────────────

def _login_text(a: Account) -> str:
    if not a.can_login:
        return "не входит"
    how = []
    if a.keys:
        how.append("ключ")
    if a.pw_state == "set":
        how.append("пароль")
    return "+".join(how) or "нечем"


def _need_root(term: Term) -> bool:
    if core.is_root():
        return False
    message(term, "Нужны права администратора", ["Менять пользователей может только root.", "Запустите STK через sudo."], "warn")
    return True


def users_view(term: Term) -> None:
    def load() -> List[Dict[str, Any]]:
        return [{"id": a.name, "a": a, "name": a.name, "login": _login_text(a),
                 "groups": ", ".join(g for g in a.groups[:5]) + ("…" if len(a.groups) > 5 else ""),
                 "keys": str(a.keys), "sudo": "да" if a.is_sudo else ""} for a in accounts()]

    def pick_groups(term: Term, user: str, add: bool) -> Optional[str]:
        a = find(user)
        names = (group_list() if add else (a.groups if a else []))
        if add and a:
            names = [g for g in names if g not in a.groups]
        items = [(g, g, group_warning(g) or "обычная группа") for g in names]
        if not items:
            message(term, "Нечего выбирать", ["Подходящих групп нет."], "info")
            return None
        return menu(term, "Какую группу " + ("добавить" if add else "убрать"), items, width=90)

    def new_user(term: Term, row) -> Any:
        if _need_root(term):
            return None
        existing = [a.name for a in accounts(True)]
        name = prompt_text(term, "Новый пользователь", "Имя (латиницей)", validator=lambda v: check_name(v, existing),
                           hint="Например: anna. Пароль не задаётся — вход будет по SSH-ключу.")
        if not name:
            return ("info", "Отменено.")
        groups: List[str] = []
        if confirm(term, [f"Дать «{name}» права администратора (sudo)?", "", group_warning("sudo").capitalize() + ".", "Если сомневаетесь — отвечайте «Нет»."],
                   "Права администратора", danger=True, yes="Да, sudo", no="Нет"):
            groups.append("sudo")
        plan, err = plan_create(name, groups, existing)
        if not plan:
            message(term, "Нельзя", [err], "err")
            return ("err", err)
        if not confirm(term, ["Будет выполнено:", "", "  " + " ".join(plan[0]), "", "Создастся домашняя папка. Пароля нет — зайти можно только по ключу."], "Создать пользователя", yes="Создать"):
            return ("info", "Отменено.")
        ok, e = spinner(term, "Создаю…", lambda: execute(plan, f"пользователь создан: {name}"))
        if not ok:
            message(term, "Не получилось", [e], "err")
            return ("err", "Не удалось создать пользователя.")
        return ("ok", f"«{name}» создан. Следующий шаг: клавиша K — добавить ему SSH-ключ.")

    def group_act(add: bool):
        def fn(term: Term, row) -> Any:
            if _need_root(term):
                return None
            user = row["name"]
            g = pick_groups(term, user, add)
            if not g:
                return ("info", "Отменено.")
            plan, err = plan_group(user, g, add)
            if not plan:
                message(term, "Нельзя", [err], "warn")
                return ("warn", err)
            lines = ["Будет выполнено:", "", "  " + " ".join(plan[0])]
            if add and group_warning(g):
                lines += ["", f"[!] Группа «{g}»: пользователь {group_warning(g)}."]
            if not confirm(term, lines, "Группа", danger=bool(add and group_warning(g)), yes="Выполнить"):
                return ("info", "Отменено.")
            ok, e = execute(plan, f"{'добавлен в' if add else 'убран из'} группу {g}: {user}")
            if not ok:
                message(term, "Не получилось", [e], "err")
                return ("err", "Не удалось.")
            return ("ok", f"{user}: группа «{g}» {'добавлена' if add else 'убрана'}. Начнёт действовать при следующем входе.")
        return fn

    def add_key(term: Term, row) -> Any:
        if _need_root(term):
            return None
        from . import sshwiz
        return sshwiz.add_key_flow(term, row["name"])

    def check_ssh(term: Term, row) -> Any:
        from . import sshwiz
        return sshwiz.check_flow(term, row["name"])

    def keys(term: Term, row) -> Any:
        ls = key_lines(row["name"]) or ["(ключей нет)"]
        message(term, f"SSH-ключи · {row['name']}", ls, "info")

    def delete_user(term: Term, row) -> Any:
        if _need_root(term):
            return None
        user = row["name"]
        plan, err = plan_delete(user, False)
        if not plan:
            message(term, "Удалить нельзя", [err], "warn")
            return ("warn", err)
        a = find(user)
        choice = menu(term, f"Удалить «{user}»", [
            ("keep", "Удалить, а папку оставить", f"учётная запись исчезнет, файлы в {a.home} останутся на диске"),
            ("home", "Удалить вместе с домашней папкой", "папка перед удалением будет заархивирована в " + REMOVED_DIR),
        ], width=90)
        if choice is None:
            return ("info", "Отменено.")
        plan, err = plan_delete(user, choice == "home")
        if not plan:
            message(term, "Удалить нельзя", [err], "warn")
            return ("warn", err)
        lines = ["Будет выполнено:", ""] + ["  " + " ".join(c) for c in plan] + ["", "Это необратимо. Введите имя пользователя для подтверждения."]
        if not confirm(term, lines, "Удаление пользователя", danger=True, yes="Продолжить"):
            return ("info", "Отменено.")
        typed = prompt_text(term, "Подтверждение", f"Введите «{user}» ещё раз")
        if typed != user:
            return ("info", "Имя не совпало, ничего не удалено.")
        ok, e = spinner(term, "Удаляю…", lambda: execute(plan, f"пользователь удалён: {user}"))
        if not ok:
            message(term, "Не получилось", [e], "err")
            return ("err", "Не удалось удалить пользователя.")
        return ("ok", f"«{user}» удалён." + (" Архив папки: " + REMOVED_DIR if choice == "home" else ""))

    def lock_user(term: Term, row) -> Any:
        if _need_root(term):
            return None
        a = row["a"]
        lock = a.pw_state != "locked"
        plan, err = plan_lock(a.name, lock)
        if not plan:
            message(term, "Нельзя", [err], "warn")
            return ("warn", err)
        txt = ("Заблокировать вход по паролю? Вход по SSH-ключу при этом может остаться." if lock else "Снять блокировку пароля?")
        if not confirm(term, [txt, "", "  " + " ".join(plan[0])], "Блокировка", yes="Выполнить"):
            return ("info", "Отменено.")
        ok, e = execute(plan, f"{'заблокирован' if lock else 'разблокирован'} пароль: {a.name}")
        if not ok:
            message(term, "Не получилось", [e], "err")
            return ("err", "Не удалось.")
        return ("ok", f"{a.name}: вход по паролю {'заблокирован' if lock else 'разблокирован'}.")

    def set_password(term: Term, row) -> Any:
        if _need_root(term):
            return None
        user = row["name"]
        if not core.have("passwd"):
            return ("err", "Команда passwd не найдена.")
        with term.suspended():
            print(f"Новый пароль для «{user}» (при вводе символы не отображаются):")
            rc = subprocess.call(["passwd", user])
        core.audit("пароль изменён" if rc == 0 else "смена пароля не удалась", user)
        return ("ok", f"Пароль «{user}» изменён.") if rc == 0 else ("err", "Пароль не изменён.")

    cols = [Col("Имя", "name", 16), Col("Вход", "login", 12), Col("sudo", "sudo", 5), Col("Ключей", "keys", 7, "r"), Col("Группы", "groups", 0, color=lambda r: C.dim)]
    acts = [Act("n", "Новый", new_user, needs_row=False), Act("g", "В группу", group_act(True)), Act("u", "Из группы", group_act(False)),
            Act("k", "SSH-ключ", add_key), Act("i", "Ключи", keys), Act("c", "Права .ssh", check_ssh),
            Act("p", "Пароль", set_password), Act("l", "Блок/разблок", lock_user), Act("d", "Удалить", delete_user)]

    def card(r):
        a = r["a"]
        return f"{ui.G['dot'] if a.can_login else ui.G['ring']} {a.name}{'  (sudo)' if a.is_sudo else ''}", f"вход: {r['login']} · ключей {a.keys} · {r['groups']}", C.text

    list_view(term, "Пользователи", cols, load, acts, refresh=0, on_enter=add_key, sel_hint="добавить ключ",
              empty="Обычных пользователей нет — только системные.", card=card)


def groups_view(term: Term) -> None:
    def load() -> List[Dict[str, Any]]:
        return [{"id": g.name, "g": g, "name": g.name, "gid": str(g.gid),
                 "members": ", ".join(g.members + [f"{u} (основная)" for u in g.primary_of]) or "нет участников",
                 "kind": "системная" if g.system else ""} for g in groups_info(getattr(groups_view, "_all", False))]

    def new_group(term: Term, row) -> Any:
        if _need_root(term):
            return None
        name = prompt_text(term, "Новая группа", "Имя группы (латиницей)", validator=lambda v: plan_group_create(v)[1] or None,
                           hint="Например: team. Участников можно добавить сразу после создания.")
        if not name:
            return ("info", "Отменено.")
        plan, err = plan_group_create(name)
        if not plan:
            message(term, "Нельзя", [err], "err")
            return ("err", err)
        ok, e = execute(plan, f"группа создана: {name}")
        if not ok:
            message(term, "Не получилось", [e], "err")
            return ("err", "Не удалось создать группу.")
        return ("ok", f"Группа «{name}» создана.")

    def delete_group(term: Term, row) -> Any:
        if _need_root(term):
            return None
        name = row["name"]
        plan, err = plan_group_delete(name)
        if not plan:
            message(term, "Удалить нельзя", [err], "warn")
            return ("warn", err)
        if not confirm(term, ["Будет выполнено:", "", "  " + " ".join(plan[0]), "", "Файлы с этой группой останутся, но потеряют имя группы (останется только номер)."],
                       "Удаление группы", danger=True, yes="Удалить"):
            return ("info", "Отменено.")
        ok, e = execute(plan, f"группа удалена: {name}")
        if not ok:
            message(term, "Не получилось", [e], "err")
            return ("err", "Не удалось удалить группу.")
        return ("ok", f"Группа «{name}» удалена.")

    def member(add: bool):
        def fn(term: Term, row) -> Any:
            if _need_root(term):
                return None
            g = row["name"]
            if g in FORBIDDEN_GROUPS and add:
                message(term, "Нельзя", [f"Группу «{g}» выдавать нельзя: {POWER[g]}."], "warn")
                return ("warn", "Группа защищена.")
            users = [a for a in accounts() if (g not in a.groups) == add]
            items = [(a.name, a.name, "") for a in users]
            if not items:
                message(term, "Нечего выбирать", ["Подходящих пользователей нет."], "info")
                return ("info", "Отменено.")
            user = menu(term, f"Группа «{g}»: " + ("кого добавить" if add else "кого убрать"), items, width=70)
            if not user:
                return ("info", "Отменено.")
            plan, err = plan_group(user, g, add)
            if not plan:
                message(term, "Нельзя", [err], "warn")
                return ("warn", err)
            lines = ["Будет выполнено:", "", "  " + " ".join(plan[0])]
            if add and group_warning(g):
                lines += ["", f"[!] Группа «{g}»: пользователь {group_warning(g)}."]
            if not confirm(term, lines, "Участник группы", danger=bool(add and group_warning(g)), yes="Выполнить"):
                return ("info", "Отменено.")
            ok, e = execute(plan, f"{'добавлен в' if add else 'убран из'} группу {g}: {user}")
            if not ok:
                message(term, "Не получилось", [e], "err")
                return ("err", "Не удалось.")
            return ("ok", f"{user}: группа «{g}» {'добавлена' if add else 'убрана'}. Начнёт действовать при следующем входе.")
        return fn

    def toggle_system(term: Term, row) -> Any:
        groups_view._all = not getattr(groups_view, "_all", False)  # type: ignore[attr-defined]
        return ("info", "Показаны все группы." if groups_view._all else "Показаны только пользовательские группы.")  # type: ignore[attr-defined]

    cols = [Col("Группа", "name", 18), Col("GID", "gid", 6, "r"), Col("Участники", "members", 0, color=lambda r: C.dim)]
    acts = [Act("n", "Новая", new_group, needs_row=False), Act("a", "Добавить в группу", member(True)),
            Act("r", "Убрать из группы", member(False)), Act("d", "Удалить", delete_group),
            Act("s", "Системные", toggle_system, needs_row=False)]

    def card(r):
        g = r["g"]
        return f"{ui.G['ring'] if g.system else ui.G['dot']} {g.name}  (gid {g.gid})", r["members"], C.text

    groups_view._all = False  # type: ignore[attr-defined]
    list_view(term, "Группы", cols, load, acts, refresh=0, empty="Пользовательских групп пока нет. Нажмите N, чтобы создать.", card=card)


def run_view(term: Term) -> None:
    while True:
        v = menu(term, "Пользователи и группы", [
            ("u", "Пользователи", "добавить, удалить, заблокировать вход, пароль, SSH-ключи, группы пользователя"),
            ("g", "Группы", "создать и удалить группу, добавить или убрать участников"),
        ], width=90)
        if v is None:
            return
        (users_view if v == "u" else groups_view)(term)


def plain() -> int:
    print(f"{'ИМЯ':<16}{'ВХОД':<12}{'sudo':<6}{'КЛЮЧЕЙ':<8}ГРУППЫ")
    for a in accounts():
        print(f"{a.name:<16}{_login_text(a):<12}{'да' if a.is_sudo else '':<6}{a.keys:<8}{', '.join(a.groups)}")
    return 0
