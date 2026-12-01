"""Зависимости программ набора: проверка, отчёт и доустановка через apt-get.

Описание лежит в манифесте (suite.json, поле deps): id, title, bin или py (что искать),
apt (пакет), need (required | recommended), default (ставить по умолчанию), why (зачем).
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
from dataclasses import dataclass
from typing import Callable, Dict, List

from nui import suite


@dataclass
class Dep:
    owner: str
    id: str
    title: str
    apt: str
    need: str
    default: bool
    why: str
    present: bool

    @property
    def required(self) -> bool:
        return self.need == "required"


def _present(d: Dict) -> bool:
    if d.get("bin"):
        return shutil.which(d["bin"]) is not None or any(
            os.access(os.path.join(p, d["bin"]), os.X_OK) for p in ("/usr/sbin", "/sbin", "/usr/local/sbin"))
    if d.get("py"):
        try:
            return importlib.util.find_spec(d["py"]) is not None
        except (ImportError, ValueError):
            return False
    return True


def check(ids: List[str]) -> List[Dep]:
    comps = suite.components()
    out: List[Dep] = []
    for cid in ids:
        for d in comps.get(cid, {}).get("deps", []):
            out.append(Dep(cid, d["id"], d.get("title", d["id"]), d.get("apt", d["id"]), d.get("need", "recommended"),
                           bool(d.get("default")), d.get("why", ""), _present(d)))
    return out


def missing(ids: List[str]) -> List[Dep]:
    return [d for d in check(ids) if not d.present]


def to_install(deps: List[Dep]) -> List[Dep]:
    """Что ставить без лишних вопросов: обязательное и отмеченное «по умолчанию»."""
    return [d for d in deps if not d.present and (d.required or d.default)]


def apt_install(packages: List[str], log: Callable[[str], None] = print) -> bool:
    """Ставит пакеты через apt-get. Без сети или apt возвращает False и сообщает, что делать вручную."""
    pk = sorted(set(packages))
    if not pk:
        return True
    if not shutil.which("apt-get"):
        log(f"! apt-get не найден. Установите вручную пакеты: {' '.join(pk)}")
        return False
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
    cmd = ["apt-get", "install", "-y", "--no-install-recommends"] + pk
    log(f"▸ Устанавливаю: {' '.join(pk)}")
    if subprocess.run(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
        return True
    subprocess.run(["apt-get", "update"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if subprocess.run(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
        return True
    log(f"! Не удалось установить ({'нет сети?'}). Выполните вручную: sudo apt-get install {' '.join(pk)}")
    return False


def report(ids: List[str]) -> List[str]:
    """Строки отчёта по зависимостям, сгруппированные по программам."""
    comps = suite.components()
    lines: List[str] = []
    for owner in ids:
        deps = check([owner])
        if not deps:
            continue
        lines.append(comps[owner]["title"])
        for d in deps:
            mark = "[ok]" if d.present else ("[!] " if d.required else "[ ] ")
            kind = "обязательно" if d.required else "по желанию"
            lines.append(f"  {mark} {d.title:<14} {kind}: {d.why}")
    return lines
