"""Откуда брать исходники программ.

1. Рядом лежит клон репозитория (запуск из ./install.sh) — берём его.
2. Иначе — частичная загрузка с GitHub: клонируется только нужное (git sparse-checkout),
   кэш лежит в /var/cache/n-suite/src и дополняется по мере надобности.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from typing import Callable, List, Optional

from nui import suite

DEFAULT_URL = "https://github.com/Oxiety/n.suite"


class SourceError(Exception):
    pass


def url() -> str:
    return os.environ.get("NSUITE_URL", DEFAULT_URL)


def cache_dir() -> str:
    return suite.R("/var/cache/n-suite/src")


def local_checkout() -> Optional[str]:
    """Клон репозитория, из которого запущен менеджер (или NSUITE_REPO)."""
    env = os.environ.get("NSUITE_REPO")
    if env:
        return os.path.abspath(env)
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.abspath(os.path.join(here, "..", ".."))
    if os.path.isdir(os.path.join(root, "n.ui", "nui")) and os.path.isdir(os.path.join(root, "n.core")):
        return root
    return None


def current_root() -> str:
    """Где искать исходники прямо сейчас (без сети)."""
    return local_checkout() or cache_dir()


def _git(args: List[str], cwd: Optional[str] = None) -> None:
    if not shutil.which("git"):
        raise SourceError("Не найден git (sudo apt install git) — без него нельзя докачать программы.")
    # кэш может принадлежать другому пользователю (sudo и обычный вход): без этого git отвечает «dubious ownership»
    r = subprocess.run(["git", "-c", "safe.directory=*"] + args, cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise SourceError((r.stderr or r.stdout).strip().splitlines()[-1] if (r.stderr or r.stdout).strip()
                          else f"git {' '.join(args[:2])}: код {r.returncode}")


def ensure(dirs: List[str], log: Callable[[str], None] = print) -> str:
    """Гарантирует, что каталоги dirs есть на диске; возвращает корень исходников."""
    local = local_checkout()
    if local:
        missing = [d for d in dirs if not os.path.isdir(os.path.join(local, d))]
        if missing:
            raise SourceError(f"В {local} нет каталогов: {', '.join(missing)}")
        return local
    cache = cache_dir()
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    if not os.path.isdir(os.path.join(cache, ".git")):
        log(f"Загружаю только нужное из {url()} …")
        if os.path.exists(cache):
            shutil.rmtree(cache)
        _git(["clone", "--depth", "1", "--filter=blob:none", "--sparse", url(), cache])
    else:
        log("Обновляю кэш исходников …")
        _git(["fetch", "--depth", "1", "origin"], cwd=cache)
        _git(["reset", "--hard", "FETCH_HEAD"], cwd=cache)
    _git(["sparse-checkout", "add"] + list(dirs), cwd=cache)
    missing = [d for d in dirs if not os.path.isdir(os.path.join(cache, d))]
    if missing:
        raise SourceError(f"В репозитории нет каталогов: {', '.join(missing)}")
    return cache
