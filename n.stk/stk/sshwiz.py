"""SSH-доступ без боли: ключ вместо пароля, правильные права на .ssh, отключение входа по паролю (с защитой от самоблокировки).

Аналогия: пароль — это замок, который можно подобрать; SSH-ключ — личная карточка-пропуск. Публичная половина («замок»)
лежит на сервере, приватная («карточка») — только у вас. Логика (разбор sshd_config, проверки, откат) покрыта тестами.
"""
from __future__ import annotations

import glob
import os
import shutil
import stat
import tempfile
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from . import core, people
from .core import run
from nui import term as ui
from nui.term import C, Term, confirm, menu, message, pager, prompt_text, spinner, st

SSHD_CONFIG = "/etc/ssh/sshd_config"
DROPIN = "/etc/ssh/sshd_config.d/00-stk-no-password.conf"
DEFAULTS = {"passwordauthentication": "yes", "pubkeyauthentication": "yes", "permitrootlogin": "prohibit-password", "port": "22",
            "kbdinteractiveauthentication": "yes"}


# ───────────────────────── настройки sshd ─────────────────────────

def _parse(path: str, out: Dict[str, str], depth: int = 0) -> None:
    for raw in core.read_text(path).splitlines():
        ln = raw.strip()
        if not ln or ln.startswith("#"):
            continue
        parts = ln.split(None, 1)
        if len(parts) < 2:
            continue
        key, val = parts[0].lower(), parts[1].split("#")[0].strip().strip('"')
        if key == "match":
            return                                   # дальше — условные блоки, глобальные настройки кончились
        if key == "include" and depth < 4:
            for pat in val.split():
                pat = pat if pat.startswith("/") else "/etc/ssh/" + pat
                for f in sorted(glob.glob(core.P(pat))):
                    _parse(f, out, depth + 1)
        elif key not in out:                         # у sshd действует ПЕРВОЕ значение
            out[key] = val


def effective() -> Dict[str, str]:
    out: Dict[str, str] = {}
    _parse(core.P(SSHD_CONFIG), out)
    res = dict(DEFAULTS)
    res.update(out)
    return res


def password_login_on() -> bool:
    return effective()["passwordauthentication"].lower() != "no"


def describe(eff: Optional[Dict[str, str]] = None) -> List[str]:
    e = eff or effective()
    root = {"yes": "разрешён (опасно)", "no": "запрещён", "prohibit-password": "только по ключу", "without-password": "только по ключу"}.get(e["permitrootlogin"].lower(), e["permitrootlogin"])
    return [f"Порт SSH: {e['port']}",
            "Вход по паролю: " + ("ВКЛЮЧЁН — пароль можно подобрать" if password_login_on() else "выключен — только по ключам ✓"),
            f"Вход под root: {root}",
            "Вход по ключу: " + ("работает" if e["pubkeyauthentication"].lower() != "no" else "ВЫКЛЮЧЕН")]


# ───────────────────────── проверка и починка прав .ssh ─────────────────────────

class Problem(NamedTuple):
    path: str
    text: str
    fix: str      # "chmod:0700" | "chown"


def check_ssh(user: str) -> List[Problem]:
    a = people.find(user)
    if not a:
        return []
    out: List[Problem] = []
    home = core.P(a.home)
    ssh = os.path.join(home, ".ssh")
    ak = os.path.join(ssh, "authorized_keys")
    try:
        m = os.stat(home)
        if m.st_mode & 0o022:
            out.append(Problem(home, "домашняя папка доступна на запись другим — sshd откажется принимать ключи", "chmod:%o" % (stat.S_IMODE(m.st_mode) & ~0o022)))
    except OSError:
        out.append(Problem(home, "домашней папки нет", ""))
        return out
    for path, want, what in ((ssh, 0o700, "папка .ssh должна быть только ваша (700)"), (ak, 0o600, "файл authorized_keys должен быть только ваш (600)")):
        try:
            s = os.stat(path)
        except OSError:
            continue
        if stat.S_IMODE(s.st_mode) & 0o077:
            out.append(Problem(path, f"права {stat.S_IMODE(s.st_mode):o}: {what}", "chmod:%o" % want))
        if s.st_uid != a.uid and (core.is_root() or not core.ROOT):
            out.append(Problem(path, "принадлежит не этому пользователю — sshd проигнорирует ключи", "chown"))
    return out


def fix_ssh(user: str) -> List[str]:
    a = people.find(user)
    done = []
    for p in check_ssh(user):
        try:
            if p.fix.startswith("chmod:"):
                os.chmod(p.path, int(p.fix[6:], 8))
            elif p.fix == "chown" and a and core.is_root():
                os.chown(p.path, a.uid, a.gid)
            else:
                continue
            done.append(p.path)
        except OSError:
            pass
    if done:
        core.audit("права .ssh исправлены", f"{user}: {', '.join(done)}")
    return done


# ───────────────────────── вход по паролю: выключить / включить ─────────────────────────

def lockout_risks(user: Optional[str] = None) -> List[str]:
    """Причины, по которым отключать пароль НЕЛЬЗЯ: после этого вы бы не смог войти."""
    user = user or people.invoker()
    a = people.find(user)
    risks: List[str] = []
    if effective()["pubkeyauthentication"].lower() == "no":
        risks.append("Вход по ключам в настройках sshd выключен.")
    if not a:
        risks.append(f"Не нашёл пользователя «{user}», под которым вы зашёл.")
    elif not a.keys:
        risks.append(f"У «{user}» (это вы) нет ни одного SSH-ключа. Без него после отключения пароля вы не войдёте.")
    else:
        bad = [p for p in check_ssh(user) if p.fix]
        if bad:
            risks.append("Права на .ssh сломаны — sshd не примет ключ. Сначала «Проверить и починить права».")
    return risks


def _reload_ssh() -> Tuple[bool, str]:
    for unit in ("ssh", "sshd"):
        r = run(["systemctl", "reload", unit], timeout=20)
        if r.ok:
            return True, ""
    return False, r.text


def _sshd_test() -> Tuple[bool, str]:
    if not core.have("sshd"):
        return True, ""
    r = run(["sshd", "-t"], timeout=15)
    return r.ok, r.text


def disable_password(user: Optional[str] = None) -> Tuple[bool, str]:
    risks = lockout_risks(user)
    if risks:
        return False, " ".join(risks)
    path = core.P(DROPIN)
    if not os.path.isdir(os.path.dirname(core.P(SSHD_CONFIG))):
        return False, "Не нашёл /etc/ssh."
    core.atomic_write(path, "# Создано n. VPS STK: вход по паролю выключен. Вернуть: stk → SSH-доступ → включить пароль.\n"
                            "PasswordAuthentication no\nKbdInteractiveAuthentication no\n", 0o644)
    ok, why = _sshd_test()
    if not ok or password_login_on():
        os.unlink(path)
        return False, ("Конфиг SSH не прошёл проверку, всё откатил: " + why[:200]) if not ok else \
            "Настройка не подействовала (в sshd_config нет подключения папки sshd_config.d). Ничего не менял."
    rl, why = _reload_ssh()
    if not rl:
        os.unlink(path)
        return False, "SSH не принял перезагрузку конфига, откатил: " + why[:200]
    core.audit("вход по паролю в SSH выключен", user or people.invoker())
    return True, "Готово: вход по паролю выключен."


def enable_password() -> Tuple[bool, str]:
    path = core.P(DROPIN)
    if not os.path.exists(path):
        return True, "Вход по паролю включён настройками системы — STK его не отключал." if not password_login_on() else "Вход по паролю уже включён."
    os.unlink(path)
    ok, why = _sshd_test()
    if not ok:
        return False, why[:200]
    _reload_ssh()
    core.audit("вход по паролю в SSH включён обратно")
    return True, "Вход по паролю включён обратно."


# ───────────────────────── генерация ключа ─────────────────────────

def generate_key(comment: str) -> Tuple[Optional[Tuple[str, str]], str]:
    """(приватный, публичный) — приватный нигде не сохраняется, временная папка стирается."""
    if not core.have("ssh-keygen"):
        return None, "Нет ssh-keygen (пакет openssh-client)."
    d = tempfile.mkdtemp(prefix="stk-key-")
    try:
        os.chmod(d, 0o700)
        f = os.path.join(d, "k")
        r = run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", comment[:60] or "stk", "-f", f], timeout=30)
        if not r.ok:
            return None, r.text[:200]
        return (core.read_text(f), core.read_text(f + ".pub").strip()), ""
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ───────────────────────── экраны ─────────────────────────

HOWTO = [
    "Ключ делается ОДИН раз на твоём компьютере (не на сервере):",
    "",
    "  Windows / Mac / Linux, в терминале:",
    "      ssh-keygen -t ed25519",
    "  (на все вопросы жмите Enter — или задайте пароль на ключ, это надёжнее)",
    "",
    "  Публичный ключ — это файл с .pub:",
    "      Windows:  type %USERPROFILE%\\.ssh\\id_ed25519.pub",
    "      Mac/Linux: cat ~/.ssh/id_ed25519.pub",
    "",
    "  Скопируйте ОДНУ строку, которая начинается с ssh-ed25519 — и вставьте на следующем шаге.",
    "  Файл БЕЗ .pub — приватный, он никому не нужен и никуда не вставляется.",
    "",
    "  На телефоне (Termius, JuiceSSH): в приложении есть «Создать ключ» — оттуда копируй публичную часть.",
]


def _pick_user(term: Term, default: str = "") -> Optional[str]:
    items = [(a.name, a.name, f"ключей: {a.keys}" + ("" if a.can_login else " · без входа")) for a in people.accounts() if a.can_login]
    if not items:
        message(term, "Нет пользователей", ["Подходящих пользователей нет. Создайте в разделе «Пользователи»."], "warn")
        return None
    idx = max(0, next((i for i, it in enumerate(items) if it[0] == default), 0))
    return menu(term, "Для кого ключ", items, selected=idx, width=70)


def add_key_flow(term: Term, user: str) -> Any:
    if not core.is_root():
        message(term, "Нужны права администратора", ["Запустите STK через sudo."], "warn")
        return None
    c = menu(term, f"SSH-ключ для «{user}»", [
        ("p", "Вставить ключ с моего компьютера", "я уже сделал ключ, у меня есть строка .pub"),
        ("g", "Создать ключ прямо здесь", "проще всего, но приватный ключ один раз появится на экране"),
        ("h", "Как сделать ключ (инструкция)", "если не знаете, что это")], width=90)
    if c == "h":
        pager(term, "Как сделать SSH-ключ", HOWTO)
        return ("info", "Сделаете ключ — возвращайся и выберите «Вставить».")
    if c == "p":
        pub = prompt_text(term, "Публичный ключ", "Вставьте строку из файла .pub", validator=lambda v: people.parse_pubkey(v)[1] or None,
                          hint="Начинается с ssh-ed25519 или ssh-rsa. Одна строка.")
        if not pub:
            return ("info", "Отменено.")
    elif c == "g":
        if not confirm(term, ["Ключ создастся на сервере, и ПРИВАТНАЯ часть один раз покажется на экране.",
                              "Её нужно сразу скопировать к себе: потом увидеть её будет нельзя, на сервере она не хранится.",
                              "Не делай этого в общем экране или при записи терминала."], "Создать ключ здесь", yes="Понятно, создать", no="Отмена"):
            return ("info", "Отменено.")
        res, err = spinner(term, "Создаю ключ…", lambda: generate_key(user))
        if not res:
            message(term, "Не получилось", [err], "err")
            return ("err", "Ключ не создан.")
        priv, pub = res
        ok, msg = people.install_key(user, pub)
        if not ok:
            message(term, "Не получилось", [msg], "err")
            return ("err", msg)
        pager(term, "ПРИВАТНЫЙ ключ — скопируйте сейчас", ["Сохраните всё ниже (включая строки BEGIN/END) в файл на своём компьютере,", "например id_ed25519, и подключайся этим ключом. Сервер его не хранит.", ""] + priv.splitlines())
        fix_ssh(user)
        return ("ok", f"Ключ создан и добавлен для «{user}». Проверьте вход новым окном.")
    else:
        return ("info", "Отменено.")
    ok, msg = people.install_key(user, pub)
    fixed = fix_ssh(user) if ok else []
    if not ok:
        message(term, "Не получилось", [msg], "err")
        return ("err", msg)
    return ("ok", msg + (" Права .ssh поправил." if fixed else "") + " Проверьте вход новым окном, не закрывая это.")


def check_flow(term: Term, user: str) -> Any:
    probs = check_ssh(user)
    if not probs:
        message(term, f"Права .ssh · {user}", ["Всё в порядке: sshd примет ключи этого пользователя."], "ok")
        return ("ok", "Права в порядке.")
    lines = ["Нашёл проблемы:", ""] + [f"• {p.path}\n    {p.text}" for p in probs]
    if not confirm(term, lines + ["", "Исправить?"], "Права .ssh", yes="Исправить"):
        return ("info", "Ничего не менял.")
    done = fix_ssh(user)
    return ("ok", f"Исправлено: {len(done)}.") if done else ("warn", "Исправить автоматически не вышло.")


def run_wizard(term: Term) -> None:
    status = None
    idx = 0
    while True:
        eff = effective()
        pw = password_login_on()
        items = [("k", "Добавить SSH-ключ", "войти без пароля: вставить свой ключ или создать здесь"),
                 ("c", "Проверить и починить права .ssh", "если ключ добавлен, но сервер его не принимает"),
                 ("p", "Выключить вход по паролю" if pw else "Включить вход по паролю обратно", "защита от подбора пароля" if pw else "вернуть вход по паролю"),
                 ("h", "Как сделать ключ (инструкция)", "для тех, кто делает впервые"),
                 ("u", "Пользователи и группы", "создать пользователя, выдать доступ")]
        r = menu(term, "SSH-доступ", items, subtitle=describe(eff), selected=idx, width=90, status=status,
                 hints=[("↑↓", "выбор"), ("Enter", "открыть"), ("Esc", "назад")])
        status = None
        if r is None:
            return
        idx = [i[0] for i in items].index(r)
        if r == "h":
            pager(term, "Как сделать SSH-ключ", HOWTO)
        elif r == "u":
            people.run_view(term)
        elif r in ("k", "c"):
            u = _pick_user(term, people.invoker())
            if u:
                status = (add_key_flow if r == "k" else check_flow)(term, u)
        elif r == "p":
            if not core.is_root():
                message(term, "Нужны права администратора", ["Запустите STK через sudo."], "warn")
                continue
            if pw:
                risks = lockout_risks()
                if risks:
                    message(term, "Пока нельзя: можно остаться без доступа", risks + ["", "Добавьте себе ключ, проверьте вход по нему новым окном — и возвращайся."], "warn")
                    continue
                if not confirm(term, ["Сначала убедитесь, что вы уже зашёл по ключу в ДРУГОМ окне/приложении.", "",
                                      "Выключу вход по паролю. Ключи продолжат работать.", "Открытое сейчас подключение не оборвётся.", "Вернуть можно в этом же меню."],
                               "Выключить вход по паролю", danger=True, yes="Выключить", no="Отмена"):
                    continue
                ok, msg = spinner(term, "Применяю…", disable_password)
            else:
                ok, msg = enable_password()
            status = ("ok" if ok else "err", msg)
