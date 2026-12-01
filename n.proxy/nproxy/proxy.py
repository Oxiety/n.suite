"""Безопасная конфигурация HTTP-прокси и urllib opener для n.suite."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, Optional

CONFIG_PATH = os.environ.get("NPROXY_CONFIG", "/etc/n-suite/proxy.json")


class ProxyError(Exception):
    """Ошибка конфигурации или проверки прокси."""


def _as_bool(v: Any) -> bool:
    """В JSON, правленном вручную, встречается "false" строкой: bool("false") был бы True."""
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on", "да")
    return bool(v)


@dataclass
class ProxyConfig:
    enabled: bool = False
    host: str = ""
    port: int = 0
    username: str = ""
    password: str = ""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ProxyConfig":
        try:
            return cls(
                enabled=_as_bool(data.get("enabled", False)),
                host=str(data.get("host", "")).strip(),
                port=int(data.get("port", 0) or 0),
                username=str(data.get("username", "")),
                password=str(data.get("password", "")),
            )
        except (TypeError, ValueError) as exc:
            raise ProxyError("Некорректная конфигурация прокси") from exc

    def validate(self) -> None:
        if not self.enabled:
            return
        if not self.host or any(c in self.host for c in "/?#@:") or any(c.isspace() for c in self.host):
            raise ProxyError("Укажите корректный адрес прокси без схемы и пути")
        if not 1 <= self.port <= 65535:
            raise ProxyError("Порт должен быть от 1 до 65535")
        if bool(self.username) != bool(self.password):
            raise ProxyError("Для авторизации нужны и логин, и пароль")


def load_config(path: Optional[str] = None) -> ProxyConfig:
    target = path or CONFIG_PATH
    try:
        with open(target, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return ProxyConfig()
    except (OSError, ValueError) as exc:
        raise ProxyError(f"Не удалось прочитать конфигурацию прокси: {exc}") from exc
    if not isinstance(data, dict):
        raise ProxyError("Конфигурация прокси должна быть JSON-объектом")
    return ProxyConfig.from_dict(data)


def save_config(config: ProxyConfig, path: Optional[str] = None) -> None:
    config.validate()
    target = path or CONFIG_PATH
    parent = os.path.dirname(os.path.abspath(target))
    os.makedirs(parent, mode=0o750, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".proxy-", dir=parent, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(config.__dict__, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o640)
        try:
            shutil.chown(tmp, user="root", group="nbots")
        except (LookupError, PermissionError, OSError):
            pass
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def proxy_url(config: ProxyConfig) -> str:
    config.validate()
    auth = ""
    if config.username:
        user = urllib.parse.quote(config.username, safe="")
        password = urllib.parse.quote(config.password, safe="")
        auth = f"{user}:{password}@"
    return f"http://{auth}{config.host}:{config.port}"


def build_opener(config: Optional[ProxyConfig] = None) -> urllib.request.OpenerDirector:
    cfg = config if config is not None else load_config()
    cfg.validate()
    if not cfg.enabled:
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    url = proxy_url(cfg)
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": url, "https": url})
    )


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def test_proxy(config: Optional[ProxyConfig] = None, timeout: float = 15) -> str:
    cfg = config if config is not None else load_config()
    if not cfg.enabled:
        raise ProxyError("Прокси отключён")
    base = build_opener(cfg)
    proxy_handlers = [h for h in base.handlers if isinstance(h, urllib.request.ProxyHandler)]
    opener = urllib.request.build_opener(*(proxy_handlers + [_NoRedirect()]))
    try:
        with opener.open("https://api.telegram.org", timeout=timeout) as response:
            return f"Telegram ответил: HTTP {response.status}"
    except urllib.error.HTTPError as exc:
        if exc.code in (301, 302, 303, 307, 308):
            return f"Telegram доступен через прокси: HTTP {exc.code}"
        raise ProxyError(f"Telegram вернул HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise ProxyError(f"Не удалось подключиться через прокси: {reason}") from exc
