"""Пути, конфигурация ботов, запуск команд. Всё через P() — удобно тестировать в изолированном корне."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
from typing import Any, Dict, List, Optional, Sequence

ROOT = os.environ.get("NBOTS_ROOT", "").rstrip("/")


def P(path: str) -> str:
    return ROOT + "/" + path.lstrip("/") if ROOT else path


CONFIG_DIR = P("/etc/n-bots")
BOTS_DIR = os.path.join(CONFIG_DIR, "bots")
GLOBAL_CONFIG = os.path.join(CONFIG_DIR, "config.json")
STATE_DIR = P("/var/lib/n-bots")
SERVICE_USER = "nbots"
UNIT = "n-bot@{}.service"


def load_global() -> Dict[str, Any]:
    try:
        with open(GLOBAL_CONFIG, encoding="utf-8") as fh:
            d = json.load(fh)
            return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_global(cfg: Dict[str, Any]) -> None:
    atomic_write(GLOBAL_CONFIG, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", 0o644)


def atomic_write(path: str, content: str, mode: int = 0o644, group: Optional[str] = None) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}-{threading.get_ident()}"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        if group:
            try:
                shutil.chown(tmp, user="root", group=group)
            except (LookupError, PermissionError, OSError) as exc:
                if os.geteuid() == 0:                 # от root это не должно срываться: служба не сможет прочитать файл
                    sys.stderr.write(f"Предупреждение: не удалось выдать группу {group} файлу {path} ({exc}). "
                                     f"Служба {SERVICE_USER} не сможет его прочитать; повторите установку n.bots.\n")
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


class BotConfig:
    """Конфиг одного бота: токен, белый список ID, параметры. Файл 640 root:nbots."""

    def __init__(self, bot_id: str, data: Optional[Dict[str, Any]] = None) -> None:
        self.id = bot_id
        self.data: Dict[str, Any] = data if data is not None else {}

    @property
    def path(self) -> str:
        return os.path.join(BOTS_DIR, f"{self.id}.json")

    @property
    def token(self) -> str:
        return str(self.data.get("token", ""))

    @property
    def allowed_ids(self) -> List[int]:
        return [int(x) for x in self.data.get("allowed_ids", []) if str(x).lstrip("-").isdigit()]

    def opt(self, name: str, default: Any = None) -> Any:
        opts = self.data.get("options")
        v = opts.get(name, default) if isinstance(opts, dict) else default
        return default if v in (None, "") else v

    @property
    def configured(self) -> bool:
        return bool(self.token)

    @classmethod
    def load(cls, bot_id: str) -> "BotConfig":
        c = cls(bot_id)
        try:
            with open(c.path, encoding="utf-8") as fh:
                d = json.load(fh)
            c.data = d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            c.data = {}
        return c

    def save(self) -> None:
        os.makedirs(BOTS_DIR, exist_ok=True)
        atomic_write(self.path, json.dumps(self.data, ensure_ascii=False, indent=2) + "\n", 0o640, SERVICE_USER)

    def delete(self) -> None:
        try:
            os.unlink(self.path)
        except OSError:
            pass

    def redacted(self) -> Dict[str, Any]:
        d = json.loads(json.dumps(self.data))
        for k in ("token",):
            if d.get(k):
                d[k] = mask(d[k])
        o = d.get("options", {})
        for k, v in list(o.items()):
            if any(w in k for w in ("token", "key", "secret")) and v:
                o[k] = mask(str(v))
        return d


def mask(s: str) -> str:
    return (s[:4] + "…" + s[-3:]) if len(s) > 10 else "•••"


class Prefs:
    """Настройки, которые бот меняет сам из чата (хранятся в состоянии, а не в /etc: у службы нет права писать в /etc)."""

    def __init__(self, bot_id: str, defaults: Optional[Dict[str, Any]] = None) -> None:
        self.path = os.path.join(state_dir(bot_id), "prefs.json")
        self.defaults = dict(defaults or {})
        self.data: Dict[str, Any] = {}
        self._lock = threading.Lock()
        try:
            with open(self.path, encoding="utf-8") as fh:
                d = json.load(fh)
                self.data = d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            pass

    def get(self, key: str, default: Any = None) -> Any:
        if key in self.data:
            return self.data[key]
        return self.defaults.get(key, default)

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self.data[key] = value
            self.save()

    def save(self) -> None:
        atomic_write(self.path, json.dumps(self.data, ensure_ascii=False, indent=2) + "\n", 0o600)


def state_dir(bot_id: str) -> str:
    d = os.path.join(STATE_DIR, bot_id)
    os.makedirs(d, exist_ok=True)
    return d


def run(cmd: Sequence[str], timeout: float = 30) -> "Result":
    try:
        p = subprocess.run(list(cmd), capture_output=True, text=True, timeout=timeout, errors="replace")
        return Result(p.returncode, p.stdout, p.stderr)
    except FileNotFoundError:
        return Result(127, "", f"команда не найдена: {cmd[0]}")
    except subprocess.TimeoutExpired:
        return Result(124, "", "превышено время ожидания")
    except OSError as exc:
        return Result(126, "", str(exc))


class Result:
    def __init__(self, rc: int, out: str, err: str) -> None:
        self.rc, self.out, self.err = rc, out, err

    @property
    def ok(self) -> bool:
        return self.rc == 0

    @property
    def text(self) -> str:
        return (self.out + ("\n" if self.out and self.err else "") + self.err).strip()


def system_tz_name() -> str:
    """Часовой пояс системы (TZ, /etc/timezone, /etc/localtime). Не определился или неизвестен — UTC."""
    from zoneinfo import ZoneInfo
    cands: List[str] = []
    env = os.environ.get("TZ", "").lstrip(":").strip()
    if env:
        cands.append(env)
    try:
        with open(P("/etc/timezone"), encoding="utf-8") as fh:
            cands.append(fh.read().strip())
    except OSError:
        pass
    try:
        real = os.path.realpath(P("/etc/localtime"))
        if "zoneinfo/" in real:
            cands.append(real.split("zoneinfo/", 1)[1])
    except OSError:
        pass
    for name in cands:
        if name and name.upper() != "LOCAL":
            try:
                ZoneInfo(name)
                return name
            except Exception:  # noqa: BLE001
                continue
    return "UTC"


def have(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def is_root() -> bool:
    return os.geteuid() == 0


def ensure_root(argv: List[str]) -> None:
    if is_root() or os.environ.get("NBOTS_NO_SUDO") == "1":
        return
    if not have("sudo"):
        sys.stderr.write("Нужны права root, а sudo не найден. Установите его: apt install sudo (от имени root) "
                         "или запустите команду из-под root.\n")
        sys.exit(1)
    keep = ["TERM", "COLORTERM", "LANG", "LC_ALL", "LC_CTYPE", "EDITOR", "VISUAL", "NO_COLOR", "STK_ASCII",
            "STK_TRUECOLOR", "STK_MODE", "NBOTS_ROOT"]
    env_args = [f"{k}={os.environ[k]}" for k in keep if k in os.environ]
    env_args.append("PYTHONPATH=" + os.environ.get("PYTHONPATH", ""))
    args = ["sudo", "env", *env_args, sys.executable, "-B", "-m", argv[0], *argv[1:]]
    try:
        os.execvp("sudo", args)
    except OSError as exc:
        sys.stderr.write(f"Не удалось запустить sudo: {exc}\n")
        sys.exit(1)


def consume_mode_flags(argv: List[str]) -> List[str]:
    out = []
    for a in argv:
        if a in ("--mobile", "--desktop", "--auto"):
            os.environ["STK_MODE"] = a[2:]
        else:
            out.append(a)
    return out


TOKEN_RE = re.compile(r"^\d{6,12}:[A-Za-z0-9_-]{30,}$")
