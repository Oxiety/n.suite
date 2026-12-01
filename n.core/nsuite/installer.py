"""Установка, обновление и удаление программ набора.

Каждая программа ставится собственным install.sh (релизы в /opt/<имя>/releases, откат при провале
самопроверки). Менеджер лишь выбирает программы, раскрывает зависимости, запускает установщики по
порядку, останавливается на первой ошибке и ведёт реестр /etc/n-suite/installed.json.
"""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

from nui import suite

from . import sources


def repo_root() -> str:
    """Где сейчас лежат исходники (клон рядом или кэш загрузки). Сети не касается."""
    return sources.current_root()


def prepare(selected: List[str], log: Callable[[str], None] = print) -> str:
    """Убеждается, что исходники выбранных программ есть на диске (при необходимости докачивает)."""
    comps = suite.components()
    for c in selected:
        if c not in comps:
            raise PlanError(f"Неизвестная программа: {c} (есть: {', '.join(comps)})")
    try:
        return sources.ensure(needed_dirs(selected), log)
    except sources.SourceError as exc:
        raise PlanError(str(exc)) from exc


@dataclass
class Step:
    id: str
    title: str
    action: str            # install | update | bundled | missing
    src_version: str
    cur_version: str
    args: List[str]

    @property
    def runs(self) -> bool:
        return self.action in ("install", "update")


class PlanError(Exception):
    pass


def _option_args(cid: str, options: List[str]) -> List[str]:
    """options — список «id:имя» (например mail:no-service) → аргументы install.sh этой программы."""
    comps = suite.components()
    out: List[str] = []
    for o in options:
        if ":" not in o:
            raise PlanError(f"Опция «{o}» должна быть вида программа:опция, например mail:no-service")
        who, name = o.split(":", 1)
        if who not in comps:
            raise PlanError(f"Неизвестная программа в опции: {who}")
        if who != cid:
            continue
        opt = comps[cid].get("options", {}).get(name)
        if not opt:
            raise PlanError(f"У {comps[cid]['title']} нет опции «{name}»")
        out += opt["args"]
    return out


def make_plan(selected: List[str], options: Optional[List[str]] = None, repo: Optional[str] = None,
              only_changed: bool = False) -> List[Step]:
    repo = repo or repo_root()
    comps = suite.components()
    for c in selected:
        if c not in comps:
            raise PlanError(f"Неизвестная программа: {c} (есть: {', '.join(comps)})")
    states = suite.detect(with_services=False)
    plan: List[Step] = []
    for cid in suite.resolve(selected):
        c = comps[cid]
        src = suite.source_version(repo, cid)
        src_dir = os.path.join(repo, c["dir"])
        if not os.path.isdir(src_dir):
            plan.append(Step(cid, c["title"], "missing", src, "", []))
            continue
        if c.get("kind") == "lib":
            plan.append(Step(cid, c["title"], "bundled", src, src, []))
            continue
        cur = states[cid].version
        if not os.path.isfile(os.path.join(src_dir, "install.sh")):
            plan.append(Step(cid, c["title"], "missing", src, cur, []))
            continue
        if only_changed and cur and cur == src:
            continue
        plan.append(Step(cid, c["title"], "update" if cur else "install", src, cur, _option_args(cid, options or [])))
    return plan


def needed_dirs(selected: List[str]) -> List[str]:
    """Каталоги репозитория, которые нужны для выбранных программ (для частичной загрузки)."""
    comps = suite.components()
    dirs = ["n.ui", "n.core"]
    for cid in suite.resolve(selected):
        d = comps[cid]["dir"]
        if d not in dirs:
            dirs.append(d)
    return dirs


def run_plan(plan: List[Step], repo: Optional[str] = None, log: Callable[[str], None] = print,
             yes: bool = False) -> bool:
    repo = repo or repo_root()
    for s in plan:
        if s.action == "missing":
            log(f"✗ {s.title}: исходников нет в {repo}")
            return False
    for s in plan:
        if not s.runs:
            continue
        log(f"\n━━ {s.title}: {'обновление' if s.action == 'update' else 'установка'} {s.src_version} ━━")
        script = os.path.join(repo, suite.components()[s.id]["dir"], "install.sh")
        env = dict(os.environ, NSUITE_YES="1") if yes else None
        r = subprocess.run(["bash", script] + s.args, cwd=os.path.dirname(script), env=env)
        if r.returncode != 0:
            log(f"✗ {s.title}: установщик завершился с ошибкой ({r.returncode}). Остальное не трогаю.")
            return False
        suite.register(s.id, s.src_version)
    return True


def remove(ids: List[str], purge: bool = False, repo: Optional[str] = None,
           log: Callable[[str], None] = print) -> bool:
    repo = repo or repo_root()
    comps = suite.components()
    ok = True
    for cid in ids:
        c = comps.get(cid)
        if not c or c.get("kind") == "lib":
            log(f"— {cid}: нечего удалять (библиотека живёт внутри программ)")
            continue
        script = os.path.join(repo, c["dir"], "uninstall.sh")
        if not os.path.isfile(script):
            log(f"✗ {c['title']}: нет uninstall.sh в {repo}")
            ok = False
            continue
        log(f"\n━━ {c['title']}: удаление ━━")
        r = subprocess.run(["bash", script] + (["--purge"] if purge else []), cwd=os.path.dirname(script))
        if r.returncode != 0:
            log(f"✗ {c['title']}: удаление завершилось с ошибкой ({r.returncode})")
            ok = False
            continue
        suite.unregister(cid)
    return ok


def status_rows(repo: Optional[str] = None) -> List[Dict[str, str]]:
    repo = repo or repo_root()
    rows = []
    for cid, st in suite.detect().items():
        src = suite.source_version(repo, cid) if os.path.isdir(os.path.join(repo, suite.components()[cid]["dir"])) else ""
        if st.installed and src and src != st.version:
            note = f"есть {src}"
        elif st.installed:
            note = "актуально" if src else ""
        else:
            note = ""
        svc = "" if st.active is None else ("работает" if st.active else "остановлена")
        rows.append({"id": cid, "title": st.title, "installed": "да" if st.installed else "нет",
                     "version": st.version or "—", "service": svc, "note": note,
                     "desc": suite.components()[cid]["desc"]})
    return rows
