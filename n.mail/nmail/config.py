"""Конфигурация n. mail.

Слои (поздний перекрывает ранний):
  1. значения по умолчанию (нейтральные: домен example.com, список пользователей пуст; укажите свои через `nmail setup`);
  2. /etc/n-mail/config.json  (или файл из NMAIL_CONFIG) — общий, им пользуется веб-часть;
  3. ~/.config/nmail/config.toml — личный, только для терминального клиента.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict

PLACEHOLDER_DOMAIN = "example.com"
SYSTEM_CONFIG = os.environ.get("NMAIL_CONFIG", "/etc/n-mail/config.json")
USER_CONFIG = os.path.join(os.path.expanduser("~"), ".config", "nmail", "config.toml")

DEFAULTS: Dict[str, Any] = {
    "domain": PLACEHOLDER_DOMAIN,         # адрес отправителя = <логин>@<domain>; укажите свой: nmail setup
    "from_name": "",                      # необязательное «Имя» в поле От
    "imap_host": "127.0.0.1",
    "imap_port": 993,
    "imap_ssl": True,
    "imap_verify": False,                 # сертификат обычно выписан на публичное имя, а подключение идёт на 127.0.0.1
    "smtp_host": "127.0.0.1",
    "smtp_port": 587,
    "smtp_starttls": True,
    "smtp_verify": False,
    "allowed_users": [],                  # кто может входить в веб-интерфейс (логины Dovecot); задаётся в nmail setup
    "page_size": 50,
    "max_attachment_mb": 20,
    # веб
    "listen_host": "127.0.0.1",
    "listen_port": 8090,
    "secure_cookie": True,                # за nginx с HTTPS оставьте True
    "session_hours": 12,
    # терминал
    "user": "",
    "password": "",                       # лучше не хранить; если пусто, пароль будет запрошен при старте
    "password_file": "",
    "download_dir": "",
}


def _split_comment(line: str) -> str:
    out, q = [], ""
    for ch in line:
        if q:
            if ch == q:
                q = ""
        elif ch in "\"'":
            q = ch
        elif ch == "#":
            break
        out.append(ch)
    return "".join(out).strip()


def _value(raw: str) -> Any:
    raw = raw.strip()
    if raw in ("true", "false"):
        return raw == "true"
    if raw.startswith('"') and raw.endswith('"') and len(raw) >= 2:
        return json.loads(raw)
    if raw.startswith("'") and raw.endswith("'") and len(raw) >= 2:
        return raw[1:-1]
    if raw.startswith("["):
        return [_value(x) for x in re.findall(r'"(?:[^"\\]|\\.)*"|\'[^\']*\'|[^,\[\]\s]+', raw)]
    try:
        return int(raw)
    except ValueError:
        return raw


def parse_toml(text: str) -> Dict[str, Any]:
    """tomllib есть только в Python 3.11+, а на Ubuntu 22.04 стоит 3.10 — поэтому свой плоский разбор."""
    try:
        import tomllib  # type: ignore
        return tomllib.loads(text)
    except ImportError:
        pass
    out: Dict[str, Any] = {}
    for raw in text.splitlines():
        line = _split_comment(raw)
        if not line or line.startswith("["):
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = _value(v)
    return out


def _apply(cfg: Dict[str, Any], over: Dict[str, Any]) -> None:
    for k, v in over.items():
        if k in DEFAULTS and not isinstance(v, dict):
            want = type(DEFAULTS[k])
            if want is bool and isinstance(v, bool):
                cfg[k] = v
            elif want is int and isinstance(v, int) and not isinstance(v, bool):
                cfg[k] = v
            elif want is str and isinstance(v, str):
                cfg[k] = v
            elif want is list and isinstance(v, list):
                cfg[k] = [str(x) for x in v]


def _apply_suite(cfg: Dict[str, Any]) -> None:
    """Общий конфиг набора (/etc/n-suite/config.json): домен и администратор — значения по умолчанию.
    Свой конфиг n.mail (/etc/n-mail, ~/.config/nmail) всегда сильнее."""
    try:
        from nui import suite
        shared = suite.config()
    except Exception:  # noqa: BLE001
        return
    if isinstance(shared.get("domain"), str) and shared["domain"].strip():
        cfg["domain"] = shared["domain"].strip()
    if isinstance(shared.get("admin"), str) and shared["admin"].strip():
        cfg["allowed_users"] = [shared["admin"].strip()]


def is_configured(cfg: Dict[str, Any]) -> bool:
    """Домен указан (не заглушка example.com)."""
    d = str(cfg.get("domain", "")).strip().lower()
    return bool(d) and d not in (PLACEHOLDER_DOMAIN, "localhost")


NOT_CONFIGURED = ("Домен почты не настроен (сейчас example.com). Выполните «sudo nmail setup» "
                  "или укажите domain в /etc/n-mail/config.json.")


def load(web: bool = False) -> Dict[str, Any]:
    """web=True — личный toml не читаем (у службы нет домашнего каталога)."""
    cfg: Dict[str, Any] = json.loads(json.dumps(DEFAULTS))
    cfg["_errors"] = []
    _apply_suite(cfg)
    paths = [(SYSTEM_CONFIG, "json")] + ([] if web else [(USER_CONFIG, "toml")])
    for path, kind in paths:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                text = fh.read()
            _apply(cfg, json.loads(text) if kind == "json" else parse_toml(text))
            cfg["_loaded_" + kind] = path
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as exc:
            cfg["_errors"].append(f"{path}: {exc}")
    return cfg


def resolve_password(cfg: Dict[str, Any]) -> str:
    if cfg.get("password"):
        return str(cfg["password"])
    pf = cfg.get("password_file")
    if pf:
        try:
            with open(os.path.expanduser(pf), "r", encoding="utf-8") as fh:
                return fh.read().strip("\r\n")
        except OSError:
            return ""
    return ""
