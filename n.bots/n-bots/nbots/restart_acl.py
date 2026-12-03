"""Какие службы Сторож имеет право перезапускать. Решение принимает только root: `sudo nbots sentinel allow nginx docker`.

Две части: список для бота (/etc/n-bots/sentinel-restart.json — какие кнопки показывать) и правило polkit
(/etc/polkit-1/rules.d/49-n-bots-sentinel.rules — настоящая защита: пользователю nbots разрешён ТОЛЬКО restart ТОЛЬКО этих юнитов).
Сам бот не может ни изменить список, ни расширить права.
"""
from __future__ import annotations

import json
import os
import re
import sys
from typing import List, Tuple

from . import core, deps

LIST_PATH = os.path.join(core.CONFIG_DIR, "sentinel-restart.json")
RULE_PATH = core.P("/etc/polkit-1/rules.d/49-n-bots-sentinel.rules")
UNIT_RE = re.compile(r"^[A-Za-z0-9@:._-]{1,60}\.service$")
# Перезапуск этих служб может отрезать вас от сервера или сломать систему — не разрешаем даже по просьбе.
FORBIDDEN = re.compile(r"^(systemd-.*|dbus.*|polkit.*|ssh\.service|sshd\.service|ssh@.*|getty@.*|user@.*|init\.scope|n-bot@sentinel\.service)$")


def norm(name: str) -> str:
    name = name.strip()
    return name if "." in name else name + ".service"


def check(unit: str) -> Tuple[bool, str]:
    if not UNIT_RE.match(unit):
        return False, "странное имя службы"
    if FORBIDDEN.match(unit):
        return False, "эту службу перезапускать из бота нельзя: можно отрезать себя от сервера или сломать систему"
    return True, ""


def load() -> List[str]:
    try:
        with open(LIST_PATH, encoding="utf-8") as fh:
            d = json.load(fh)
        return [u for u in d.get("units", []) if isinstance(u, str) and UNIT_RE.match(u) and not FORBIDDEN.match(u)]
    except (OSError, ValueError, AttributeError):
        return []


def rule_text(units: List[str]) -> str:
    arr = ", ".join(json.dumps(u) for u in units)
    return f"""// n.bots: Сторож (пользователь {core.SERVICE_USER}) может ТОЛЬКО перезапускать перечисленные службы.
// Файл создаётся командой `sudo nbots sentinel allow …`, не правьте его вручную.
polkit.addRule(function(action, subject) {{
    if (action.id == "org.freedesktop.systemd1.manage-units" && subject.user == "{core.SERVICE_USER}") {{
        var unit = action.lookup("unit");
        var verb = action.lookup("verb");
        if (verb == "restart" && [{arr}].indexOf(unit) >= 0) {{
            return polkit.Result.YES;
        }}
    }}
}});
"""


def apply(units: List[str]) -> List[str]:
    """Записывает список и правило. Пустой список — убирает правило."""
    units = sorted(set(units))
    core.atomic_write(LIST_PATH, json.dumps({"units": units}, ensure_ascii=False, indent=2) + "\n", 0o640, core.SERVICE_USER)
    if units:
        core.atomic_write(RULE_PATH, rule_text(units), 0o644)
    else:
        try:
            os.unlink(RULE_PATH)
        except OSError:
            pass
    return units


def cli(args: List[str]) -> int:
    cur = load()
    if not args or args[0] == "--list":
        print("Сторож может перезапускать: " + (", ".join(cur) if cur else "ничего (кнопок «Перезапустить» нет)"))
        print("Изменить: sudo nbots sentinel allow nginx docker | allow --add имя | allow --clear")
        return 0
    if args[0] != "allow":
        print("Использование: nbots sentinel [--list | allow [--add] службы | allow --clear]")
        return 2
    if os.geteuid() != 0 and not core.ROOT:
        print("Нужны права root: sudo nbots sentinel allow имя_службы", file=sys.stderr)
        return 1
    rest = args[1:]
    if rest == ["--clear"]:
        apply([])
        print("Готово: Сторож больше ничего не перезапускает.")
        return 0
    add = bool(rest) and rest[0] == "--add"
    names = [norm(x) for x in (rest[1:] if add else rest)]
    if not names:
        print("Укажите службы, например: sudo nbots sentinel allow nginx docker")
        return 2
    bad = False
    for u in names:
        ok, why = check(u)
        if not ok:
            print(f"✖ {u}: {why}", file=sys.stderr)
            bad = True
    if bad:
        return 1
    if core.have("systemctl"):
        have = {ln.split()[0] for ln in core.run(["systemctl", "list-unit-files", "--type=service", "--no-legend", "--plain", "--no-pager"]).out.splitlines() if ln.split()}
        missing = [u for u in names if u not in have and not u.endswith("@.service") and "@" not in u]
        if missing:
            print("✖ Таких служб нет в системе: " + ", ".join(missing), file=sys.stderr)
            return 1
    final = apply((cur if add else []) + names)
    print("Готово. Сторож может перезапускать: " + ", ".join(final))
    print("Это работает через polkit; новые кнопки появятся в Сторже сразу, перезапускать бота не нужно.")
    if not deps.has_polkit():
        print("Предупреждение: " + deps.need("polkit"))
    return 0
