"""Свои скрипты: создать, править, запускать из STK. Хранятся в /var/lib/n-vps-stk/scripts (только root)."""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import time
from typing import Any, Dict, List

from . import core
from nui import term as ui
from nui.term import Act, C, Col, Term, confirm, list_view, message, pager, prompt_text, st

TEMPLATE = """#!/usr/bin/env bash
# desc: {desc}
set -Eeuo pipefail

echo "Привет из скрипта {name}!"
# Пишите свои команды ниже. Скрипт запускается от root.
"""


def _dir() -> str:
    os.makedirs(core.SCRIPTS_DIR, mode=0o700, exist_ok=True)
    return core.SCRIPTS_DIR


def listing() -> List[Dict[str, Any]]:
    rows = []
    for fn in sorted(os.listdir(_dir())):
        p = os.path.join(_dir(), fn)
        if not os.path.isfile(p) or not fn.endswith(".sh"):
            continue
        m = re.search(r"^#\s*desc:\s*(.+)$", core.read_text(p), re.M)
        rows.append({"id": fn, "name": fn[:-3], "desc": m.group(1).strip() if m else "", "path": p,
                     "mtime": os.path.getmtime(p)})
    return rows


def valid_name(v: str):
    return None if re.match(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,40}$", v) else "Латиница, цифры, - и _ (до 40 символов)."


def edit_file(term: Term, path: str) -> None:
    with term.suspended(wait=False):
        subprocess.call(core.pick_editor() + [path])


def run_script(name: str) -> int:
    p = os.path.join(_dir(), name + ".sh")
    if not os.path.isfile(p):
        raise SystemExit(f"Скрипт «{name}» не найден. Список: stk scripts")
    core.audit("run script", name)
    return subprocess.call(["bash", p])


def run_view(term: Term) -> None:
    def new(term: Term, row):
        name = prompt_text(term, "Новый скрипт", "Имя скрипта (латиницей)", "", valid_name,
                           hint="Например: cleanup-logs, restart-all")
        if not name:
            return None
        p = os.path.join(_dir(), name + ".sh")
        if os.path.exists(p):
            return ("err", "Скрипт с таким именем уже есть.")
        desc = prompt_text(term, "Новый скрипт", "Короткое описание (что делает)", "", allow_empty=True) or "мой скрипт"
        core.atomic_write(p, TEMPLATE.format(name=name, desc=desc), 0o700)
        edit_file(term, p)
        core.audit("script created", name)
        return ("ok", f"Скрипт «{name}» сохранён. Запуск: R.")

    def edit(term: Term, row):
        edit_file(term, row["path"])
        os.chmod(row["path"], 0o700)
        core.audit("script edited", row["name"])
        return ("ok", "Сохранено.")

    def run_it(term: Term, row):
        if not confirm(term, [f"Запустить скрипт «{row['name']}» от root?", st(row["desc"], C.dim)], "Запуск", yes="Запустить", no="Отмена", default_yes=True):
            return ("info", "Отменено.")
        with term.suspended(wait=True):
            print(st(f"▸ {row['name']}\n", C.acc, bold=True))
            t0 = time.time()
            try:
                rc = subprocess.call(["bash", row["path"]])
            except KeyboardInterrupt:
                rc = 130
            core.audit("run script", f"{row['name']} rc={rc}")
            print("\n" + st(f"■ завершён с кодом {rc} за {time.time() - t0:.1f} с", C.ok if rc == 0 else C.bad, bold=True))

    def view(term: Term, row):
        pager(term, row["name"], core.read_text(row["path"]).splitlines())

    def delete(term: Term, row):
        if confirm(term, [f"Удалить скрипт «{row['name']}»?"], "Удаление", danger=True, yes="Удалить", no="Отмена"):
            os.unlink(row["path"])
            core.audit("script deleted", row["name"])
            return ("ok", "Удалено.")

    cols = [Col("Скрипт", "name", 24, color=lambda r: C.acc),
            Col("Описание", "desc", 0),
            Col("Изменён", lambda r: time.strftime("%d.%m.%Y %H:%M", time.localtime(r["mtime"])), 17, color=lambda r: C.dim)]
    acts = [Act("n", "Новый", new, needs_row=False), Act("r", "Запустить", run_it), Act("e", "Править", edit),
            Act("v", "Смотреть", view, hint=False), Act("d", "Удалить", delete)]
    list_view(term, "Мои скрипты", cols, listing, acts, on_enter=run_it, sel_hint="запустить",
              empty="Скриптов пока нет. Нажмите N — создам заготовку и открою редактор.",
              card=lambda r: (r["name"], r["desc"] or "—", C.acc))
