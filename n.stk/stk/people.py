"""Пользователи и группы — для людей. Создать пользователя, добавить в группу, выдать SSH-ключ.

Аналогия: пользователь — жилец, группа — «семья» с общими ключами от комнат, SSH-ключ — личный ключ от входной двери.
Вся логика (разбор /etc/passwd и /etc/group, проверки, планы команд, установка ключа) не зависит от терминала и покрыта тестами.
Удалять пользователей STK не умеет сознательно: это необратимо, для этого есть `userdel`.
"""
from __future__ import annotations

import base64
import os
import re
import shutil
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
        return None, "Ключ повреждён: скопировался не целиком. Скопируй всю строку из файла .pub."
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
        return None, "Нельзя убрать у себя sudo, пока нет другого администратора: останешься без управления сервером."
    if group == next((n for n, (gid, _m) in read_groups().items() if gid == a.gid), ""):
        return None, f"«{group}» — основная группа пользователя, её убрать нельзя."
    return [["gpasswd", "-d", user, group]], ""


def group_warning(group: str) -> str:
    return POWER.get(group, "")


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
    message(term, "Нужны права администратора", ["Менять пользователей может только root.", "Запусти STK через sudo."], "warn")
    return True


def run_view(term: Term) -> None:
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
        if confirm(term, [f"Дать «{name}» права администратора (sudo)?", "", group_warning("sudo").capitalize() + ".", "Если сомневаешься — отвечай «Нет»."],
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

    cols = [Col("Имя", "name", 16), Col("Вход", "login", 12), Col("sudo", "sudo", 5), Col("Ключей", "keys", 7, "r"), Col("Группы", "groups", 0, color=lambda r: C.dim)]
    acts = [Act("n", "Новый", new_user, needs_row=False), Act("g", "В группу", group_act(True)), Act("u", "Из группы", group_act(False)),
            Act("k", "SSH-ключ", add_key), Act("i", "Ключи", keys), Act("c", "Права .ssh", check_ssh)]

    def card(r):
        a = r["a"]
        return f"{ui.G['dot'] if a.can_login else ui.G['ring']} {a.name}{'  (sudo)' if a.is_sudo else ''}", f"вход: {r['login']} · ключей {a.keys} · {r['groups']}", C.text

    list_view(term, "Пользователи и группы", cols, load, acts, refresh=0, on_enter=add_key, sel_hint="добавить ключ",
              empty="Обычных пользователей нет — только системные.", card=card)


def plain() -> int:
    print(f"{'ИМЯ':<16}{'ВХОД':<12}{'sudo':<6}{'КЛЮЧЕЙ':<8}ГРУППЫ")
    for a in accounts():
        print(f"{a.name:<16}{_login_text(a):<12}{'да' if a.is_sudo else '':<6}{a.keys:<8}{', '.join(a.groups)}")
    return 0
