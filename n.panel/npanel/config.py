"""Настройки панели и пути. Для тестов всё сдвигается переменной NPANEL_ROOT."""
from __future__ import annotations

import json
import os
from typing import Any, Dict

DEFAULTS: Dict[str, Any] = {
    "host": "127.0.0.1",
    "port": 8765,
    "allowed_hosts": [],          # дополнительные имена в заголовке Host (например panel.example.com)
    "session_hours": 8,
    "max_upload_mb": 512,
    "shell_timeout": 600,
    "theme": "nui",
    "tls": False,                 # HTTPS с сертификатом из /etc/n-panel/tls (нужен для входа по ключу из браузера)
    "allow_password": True,       # вход по паролю; установщик выключает его, если есть ключи
    "idle_minutes": 10,           # сеанс закрывается после стольких минут без действий пользователя
    "leave_seconds": 60,          # и через столько секунд после закрытия вкладки
}


def R(path: str) -> str:
    root = os.environ.get("NPANEL_ROOT", "")
    return os.path.join(root, path.lstrip("/")) if root else path


def etc_dir() -> str:
    return R("/etc/n-panel")


def data_dir() -> str:
    return R("/var/lib/n-panel")


def log_dir() -> str:
    return R("/var/log/n-panel")


def load() -> Dict[str, Any]:
    cfg = dict(DEFAULTS)
    try:
        with open(os.path.join(etc_dir(), "config.json"), encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            cfg.update({k: v for k, v in data.items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    return cfg


def save(cfg: Dict[str, Any]) -> None:
    os.makedirs(etc_dir(), exist_ok=True)
    p = os.path.join(etc_dir(), "config.json")
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({k: cfg[k] for k in DEFAULTS if k in cfg}, f, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o640)
    os.replace(tmp, p)
