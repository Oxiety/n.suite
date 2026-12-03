"""Общие помощники API: ошибки, запуск команд."""
from __future__ import annotations

import os
import shutil
import subprocess
from typing import List, Optional, Tuple


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400, pkg: str = ""):
        super().__init__(message)
        self.message = message
        self.status = status
        self.pkg = pkg  # пакет apt, которого не хватает (для кнопки «Установить»)


def run(cmd: List[str], timeout: int = 30, inp: Optional[str] = None) -> Tuple[int, str, str]:
    """Запускает команду без оболочки. Возвращает (код, stdout, stderr); нет программы -> код 127."""
    exe = shutil.which(cmd[0]) or (cmd[0] if os.path.isabs(cmd[0]) and os.access(cmd[0], os.X_OK) else None)
    if not exe:
        for d in ("/usr/sbin", "/sbin", "/usr/local/sbin"):
            if os.access(os.path.join(d, cmd[0]), os.X_OK):
                exe = os.path.join(d, cmd[0])
                break
    if not exe:
        return 127, "", f"Не найдена программа: {cmd[0]}"
    env = dict(os.environ, LC_ALL="C.UTF-8", LANG="C.UTF-8", SYSTEMD_COLORS="0", SYSTEMD_PAGER="", DEBIAN_FRONTEND="noninteractive")
    try:
        r = subprocess.run([exe] + cmd[1:], capture_output=True, text=True, timeout=timeout, input=inp, env=env,
                           errors="replace")
    except subprocess.TimeoutExpired:
        return 124, "", f"Команда не уложилась в {timeout} с"
    except OSError as exc:
        return 126, "", str(exc)
    return r.returncode, r.stdout, r.stderr


def need(q: dict, key: str) -> str:
    v = q.get(key)
    if isinstance(v, list):
        v = v[0] if v else None
    if v is None or v == "":
        raise ApiError(f"Не указан параметр: {key}")
    return str(v)


def opt(q: dict, key: str, default: str = "") -> str:
    v = q.get(key, default)
    if isinstance(v, list):
        v = v[0] if v else default
    return default if v is None else str(v)


def to_int(v, name: str, lo: int = 0, hi: int = 10 ** 9) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ApiError(f"Параметр {name} должен быть числом")
    if not lo <= n <= hi:
        raise ApiError(f"Параметр {name} вне допустимых пределов")
    return n
