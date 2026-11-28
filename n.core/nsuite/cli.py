"""Командная строка и интерактивный выбор n.suite."""
from __future__ import annotations

import argparse
import os
import sys
from typing import List, Optional

from nui import suite

from . import PRODUCT, __version__, installer

HELP = f"""{PRODUCT} {__version__} — менеджер набора программ

  nsuite                      интерактивный выбор программ (в терминале)
  nsuite status               что установлено и какие версии
  nsuite list                 что входит в набор
  nsuite install mail bots    поставить выбранные (зависимости подтянутся сами)
  nsuite install --all        поставить всё
  nsuite update [программы]   обновить установленные, у которых версия в репозитории новее
  nsuite remove mail [--purge]

Опции install/update:  -o mail:no-service   только терминальный клиент без веб-службы
                       -y   не спрашивать подтверждение     --dry-run   только показать план
"""


def _is_root() -> bool:
    return os.geteuid() == 0 or bool(os.environ.get("NSUITE_ROOT"))


def _print_plan(plan: List[installer.Step]) -> None:
    for s in plan:
        if s.action == "bundled":
            print(f"  · {s.title:<12} встраивается в каждую программу")
        elif s.action == "missing":
            print(f"  ✗ {s.title:<12} нет исходников")
        else:
            was = f"{s.cur_version} → " if s.cur_version else ""
            print(f"  {'↻' if s.action == 'update' else '+'} {s.title:<12} {was}{s.src_version}"
                  f"{'   ' + ' '.join(s.args) if s.args else ''}")


def _ask(question: str) -> bool:
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes", "д", "да")
    except EOFError:
        return False


def cmd_status() -> int:
    rows = installer.status_rows()
    w = max(len(r["title"]) for r in rows)
    for r in rows:
        mark = "●" if r["installed"] == "да" else "○"
        extra = "  ".join(x for x in (r["service"], r["note"]) if x)
        print(f" {mark} {r['title']:<{w}}  {r['version']:<8} {extra}")
    cfg = suite.config()
    if cfg:
        print(f"\n общий конфиг: {suite.config_path()}  (domain={cfg.get('domain', '—')})")
    return 0


def cmd_list() -> int:
    for cid, c in suite.components().items():
        deps = ", ".join(c.get("requires", [])) or "—"
        print(f" {cid:<5} {c['title']:<12} {c['desc']}\n       нужно: {deps}")
    return 0


def _do_install(ids: List[str], options: List[str], yes: bool, dry: bool, only_changed: bool = False) -> int:
    try:
        repo = installer.prepare(ids)
        plan = installer.make_plan(ids, options, repo=repo, only_changed=only_changed)
    except installer.PlanError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2
    if not any(s.runs for s in plan):
        print("Делать нечего:" + (" всё уже актуально." if plan else " ничего не выбрано."))
        return 0
    print("План:")
    _print_plan(plan)
    if dry:
        return 0
    if not _is_root():
        print("\nУстановка требует root:  sudo nsuite install ... (или sudo ./install.sh ...)", file=sys.stderr)
        return 1
    if not yes and not _ask("\nПродолжить?"):
        print("Отменено.")
        return 1
    ok = installer.run_plan(plan, repo=repo)
    print("\nГотово." if ok else "\nНе всё удалось — см. сообщения выше.")
    return 0 if ok else 1


def pick_interactive() -> Optional[List[str]]:
    """Список с галочками (n.ui). Возвращает выбранные id или None, если вышли."""
    from nui import term as ui
    comps = {k: v for k, v in suite.components().items() if v.get("kind") != "lib"}
    order = list(comps)
    states = suite.detect(with_services=False)
    sel: set = set()
    idx = 0
    ui.configure("suite", __version__, "установка набора")
    try:
        term = ui.Term()
    except ui.NotInteractive:
        return None
    with term:
        while True:
            items = []
            for i, cid in enumerate(order, 1):
                st = states[cid]
                tag = f"  (стоит {st.version})" if st.installed else ""
                items.append((str(i), f"[{'x' if cid in sel else ' '}] {comps[cid]['title']}{tag}", comps[cid]["desc"]))
            items += [("a", "Выбрать всё / снять", ""), ("i", "Установить выбранное", ""), ("q", "Выход", "")]
            sub = ["Цифрами отмечай программы, потом I — установка.",
                   "Библиотека n.ui ставится вместе с любой программой."]
            k = ui.menu(term, "Установка n.suite", items, subtitle=sub, selected=idx, width=96)
            if k in (None, "q"):
                return None
            if k == "a":
                sel = set() if len(sel) == len(order) else set(order)
            elif k == "i":
                if sel:
                    return [c for c in order if c in sel]
            elif k.isdigit() and 1 <= int(k) <= len(order):
                cid = order[int(k) - 1]
                sel.symmetric_difference_update({cid})
                idx = int(k) - 1


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("-h", "--help", "help"):
        print(HELP)
        return 0
    if argv and argv[0] in ("-V", "--version", "version"):
        print(f"{PRODUCT} {__version__}  (n.ui {suite.detect(False)['ui'].version})")
        return 0
    if argv and argv[0] == "--selftest":
        try:
            comps = suite.components()
            order = suite.resolve(list(comps))
            assert order and all(c in comps for c in order)
        except Exception as exc:  # noqa: BLE001
            print(f"  манифест набора не читается: {exc}")
            print(f"{PRODUCT}: самопроверка не пройдена")
            return 1
        print(f"{PRODUCT}: самопроверка пройдена (программ в наборе: {len(comps) - 1})")
        return 0
    if not argv:
        if sys.stdin.isatty() and sys.stdout.isatty():
            ids = pick_interactive()
            if not ids:
                return 0
            return _do_install(ids, [], yes=False, dry=False)
        print(HELP)
        return 0

    cmd, rest = argv[0], argv[1:]
    ap = argparse.ArgumentParser(prog=f"nsuite {cmd}", add_help=False)
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("-o", "--option", action="append", default=[])
    ap.add_argument("-y", "--yes", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--purge", action="store_true")
    try:
        a = ap.parse_args(rest)
    except SystemExit:
        return 2
    apps = [k for k, v in suite.components().items() if v.get("kind") != "lib"]

    if cmd == "status":
        return cmd_status()
    if cmd == "list":
        return cmd_list()
    if cmd == "dirs":      # для частичной загрузки репозитория (get.sh)
        try:
            print(" ".join(installer.needed_dirs(apps if a.all else a.ids)))
        except KeyError as exc:
            print(f"Неизвестная программа: {exc.args[0]}", file=sys.stderr)
            return 2
        return 0
    if cmd == "install":
        ids = apps if a.all else a.ids
        if not ids:
            print("Что ставить? Например: nsuite install mail bots  или  nsuite install --all", file=sys.stderr)
            return 2
        return _do_install(ids, a.option, a.yes, a.dry_run)
    if cmd == "update":
        installed = [k for k, s in suite.detect(False).items() if s.installed and k in apps]
        ids = a.ids or installed
        return _do_install(ids, a.option, a.yes, a.dry_run, only_changed=True)
    if cmd == "remove":
        if not a.ids:
            print("Что удалять? Например: nsuite remove mail", file=sys.stderr)
            return 2
        if not _is_root():
            print("Удаление требует root:  sudo nsuite remove ...", file=sys.stderr)
            return 1
        if not a.yes and not _ask(f"Удалить: {', '.join(a.ids)}{' вместе с конфигами' if a.purge else ''}?"):
            print("Отменено.")
            return 1
        try:
            repo = installer.prepare(a.ids)
        except installer.PlanError as exc:
            print(f"Ошибка: {exc}", file=sys.stderr)
            return 2
        return 0 if installer.remove(a.ids, a.purge, repo=repo) else 1
    print(f"Неизвестная команда: {cmd}\n\n{HELP}", file=sys.stderr)
    return 2
