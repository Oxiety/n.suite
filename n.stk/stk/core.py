"""Ядро: пути, конфигурация, запуск команд, права, аудит, атомарная запись.

Все пути к системным файлам проходят через P(), что позволяет тестировать
программу в изолированном корне (переменная окружения STK_ROOT).
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import __version__

ROOT = os.environ.get("STK_ROOT", "").rstrip("/")


def P(path: str) -> str:
    """Системный путь с учётом тестового корня."""
    if not ROOT:
        return path
    return ROOT + "/" + path.lstrip("/")


CONFIG_PATH = P("/etc/n-vps-stk/config.json")
STATE_DIR = P("/var/lib/n-vps-stk")
LOG_DIR = P("/var/log/n-vps-stk")
SCRIPTS_DIR = os.path.join(STATE_DIR, "scripts")
LEGACY_DIR = P("/opt/vps-toolkit")

DEFAULT_CONFIG: Dict[str, Any] = {
    "services": ["nginx", "docker", "ssh", "mariadb"],
    "projects_dir": "/srv/projects",
    "shared_dir": "/srv/shared",
    "web_root": "/var/www",
    "nginx": {
        "sites_available": "/etc/nginx/sites-available",
        "sites_enabled": "/etc/nginx/sites-enabled",
        "log_dir": "/var/log/nginx",
        "port_range": [8001, 8999],
        "default_port": 80,
        "acme_webroot": "/var/www/letsencrypt",
        "config_backups_keep": 20,
    },
    "backup_profiles": {
        "stk-configs": {
            "title": "Конфиги сервера (nginx + STK)",
            "paths": ["/etc/nginx", "/etc/n-vps-stk", "/var/lib/n-vps-stk"],
            "service": None,
            "dest": "/var/backups/n-vps-stk",
            "keep": 10,
        }
    },
    "app_updaters": {},
    "health_checks": [],
    "disk_warn_percent": 85,
    "ui": {"mode": "auto", "mouse": True},
}


# ───────────────────────── конфигурация ─────────────────────────

def _merge(base: Dict[str, Any], over: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k not in ("backup_profiles", "app_updaters"):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config() -> Dict[str, Any]:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
            user = json.load(fh)
        if isinstance(user, dict):
            cfg = _merge(cfg, user)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        cfg["_error"] = f"config.json: {exc}"
    return cfg


def save_config(cfg: Dict[str, Any]) -> None:
    clean = {k: v for k, v in cfg.items() if not k.startswith("_")}
    atomic_write(CONFIG_PATH, json.dumps(clean, ensure_ascii=False, indent=2) + "\n", 0o644)


# ───────────────────────── запуск команд ─────────────────────────

class Result:
    __slots__ = ("rc", "out", "err")

    def __init__(self, rc: int, out: str, err: str) -> None:
        self.rc, self.out, self.err = rc, out, err

    @property
    def ok(self) -> bool:
        return self.rc == 0

    @property
    def text(self) -> str:
        return (self.out + ("\n" if self.out and self.err else "") + self.err).strip()


def run(cmd: Sequence[str], timeout: float = 30, input: Optional[str] = None,
        env: Optional[Dict[str, str]] = None) -> Result:
    """Запуск команды без shell. Никогда не бросает исключений."""
    try:
        e = dict(os.environ)
        if env:
            e.update(env)
        p = subprocess.run(list(cmd), capture_output=True, text=True, timeout=timeout,
                           input=input, env=e, errors="replace")
        return Result(p.returncode, p.stdout, p.stderr)
    except FileNotFoundError:
        return Result(127, "", f"команда не найдена: {cmd[0]}")
    except subprocess.TimeoutExpired:
        return Result(124, "", f"превышено время ожидания ({timeout:.0f} c): {' '.join(cmd)}")
    except OSError as exc:
        return Result(126, "", str(exc))


def have(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def is_root() -> bool:
    return os.geteuid() == 0


def ensure_root(argv: List[str]) -> None:
    """Если нужны права root — перезапуск через sudo (до входа в TUI)."""
    if is_root() or os.environ.get("STK_NO_SUDO") == "1":
        return
    if not have("sudo"):
        sys.stderr.write("Нужны права root, а sudo не найден. Запустите от root.\n")
        sys.exit(1)
    keep = ["TERM", "COLORTERM", "LANG", "LC_ALL", "LC_CTYPE", "EDITOR", "VISUAL", "NO_COLOR",
            "STK_ASCII", "STK_TRUECOLOR", "STK_ROOT", "STK_MODE"]
    env_args = [f"{k}={os.environ[k]}" for k in keep if k in os.environ]
    pkg_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env_args.append(f"PYTHONPATH={pkg_parent}")
    env_args.append(f"STK_INVOKER={os.environ.get('USER', '')}")
    args = ["sudo", "env", *env_args, sys.executable, "-B", "-m", argv[0], *argv[1:]]
    try:
        os.execvp("sudo", args)
    except OSError as exc:
        sys.stderr.write(f"Не удалось запустить sudo: {exc}\n")
        sys.exit(1)


# ───────────────────────── файлы ─────────────────────────

def atomic_write(path: str, content: str, mode: int = 0o644) -> None:
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    tmp = f"{path}.stk-tmp-{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def read_text(path: str, default: str = "") -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return default


@contextmanager
def file_lock(name: str, wait: float = 10.0):
    """Эксклюзивная блокировка, чтобы два экземпляра не правили конфиги одновременно."""
    os.makedirs(STATE_DIR, exist_ok=True)
    path = os.path.join(STATE_DIR, f"{name}.lock")
    fh = open(path, "w")
    deadline = time.time() + wait
    while True:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            if time.time() > deadline:
                fh.close()
                raise RuntimeError("Другой экземпляр STK сейчас меняет эти настройки. Повторите через минуту.")
            time.sleep(0.2)
    try:
        yield
    finally:
        try:
            fcntl.flock(fh, fcntl.LOCK_UN)
        finally:
            fh.close()


def audit(action: str, detail: str = "") -> None:
    """Журнал изменений: кто, когда, что."""
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        who = os.environ.get("STK_INVOKER") or os.environ.get("SUDO_USER") or os.environ.get("USER") or "root"
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{who}] {action}" + (f" — {detail}" if detail else "")
        path = os.path.join(LOG_DIR, "audit.log")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line.replace("\n", " ") + "\n")
        os.chmod(path, 0o640)
    except OSError:
        pass


# ───────────────────────── форматирование ─────────────────────────

def human_size(n: float) -> str:
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if abs(n) < 1024 or unit == "ТБ":
            return f"{n:.0f} {unit}" if unit == "Б" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} ТБ"


def human_duration(sec: float) -> str:
    sec = int(sec)
    d, rem = divmod(sec, 86400)
    h, rem = divmod(rem, 3600)
    m, _ = divmod(rem, 60)
    parts = []
    if d:
        parts.append(f"{d} д")
    if h or d:
        parts.append(f"{h} ч")
    parts.append(f"{m} мин")
    return " ".join(parts)


def pick_editor() -> List[str]:
    for var in ("VISUAL", "EDITOR"):
        v = os.environ.get(var)
        if v:
            import shlex
            parts = shlex.split(v)
            if parts and have(parts[0]):
                return parts
    for cand in ("nano", "vim", "vi"):
        if have(cand):
            return [cand]
    return ["vi"]


def consume_mode_flags(argv: List[str]) -> List[str]:
    """--mobile / --desktop / --auto: задают режим экрана на этот запуск (через STK_MODE)."""
    out = []
    for a in argv:
        if a in ("--mobile", "--desktop", "--auto"):
            os.environ["STK_MODE"] = a[2:]
        else:
            out.append(a)
    return out


def legacy_installed() -> bool:
    return os.path.isdir(LEGACY_DIR) and os.path.exists(os.path.join(LEGACY_DIR, "bin", "vps"))


def version_string() -> str:
    return f"n. VPS STK {__version__}"


def setup_ui() -> None:
    """Сообщает общему движку n.ui имя программы, версию и откуда читать ui.mode / ui.mouse."""
    from nui import term
    term.configure("VPS STK 2", __version__, "Simple ToolKit", config_loader=load_config)
