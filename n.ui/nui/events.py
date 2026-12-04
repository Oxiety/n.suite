"""Шина событий n.suite: программы кладут события в общую очередь, Сторож (n.bots) рассылает их в Telegram.

Токен Telegram есть только у n.bots; остальным программам он не нужен:

    from nui import events
    events.emit("n.mail", "Письмо отправлено на ivan@example.com")
    events.emit("n.panel", "Диск заполнен на 91%", level="warn", key="disk", every=3600)

Каталог: /var/lib/n-suite/events (queue — ждут отправки, log — отправленные). Сдвигается NSUITE_ROOT,
а полностью переопределяется NSUITE_EVENTS. emit() никогда не бросает исключений: сбой очереди не должен ломать программу.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Any, Dict, List

LEVELS = ("info", "warn", "crit")
MAX_QUEUE = 500          # дальше события отбрасываются (Сторож не работает или не читает)
MAX_LOG = 300            # сколько отправленных событий хранить
MAX_TEXT = 600


def base_dir() -> str:
    env = os.environ.get("NSUITE_EVENTS")
    if env:
        return env
    return os.environ.get("NSUITE_ROOT", "") + "/var/lib/n-suite/events"


def _dir(name: str) -> str:
    p = os.path.join(base_dir(), name)
    os.makedirs(p, mode=0o750, exist_ok=True)
    return p


def emit(source: str, text: str, level: str = "info", key: str = "", every: int = 0) -> bool:
    """Положить событие в очередь. key + every: не чаще одного раза в every секунд на ключ. True, если событие записано."""
    try:
        if level not in LEVELS:
            level = "info"
        text = (text or "").strip()[:MAX_TEXT]
        if not text:
            return False
        if key and every > 0:
            mark = os.path.join(_dir("state"), hashlib.sha1((source + "\0" + key).encode("utf-8")).hexdigest()[:20])
            try:
                if time.time() - os.path.getmtime(mark) < every:
                    return False
            except OSError:
                pass
            with open(mark, "w", encoding="utf-8"):
                pass
        q = _dir("queue")
        if len(os.listdir(q)) >= MAX_QUEUE:
            return False
        name = f"{time.time_ns()}-{os.urandom(3).hex()}.json"
        tmp = os.path.join(q, "." + name)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"ts": time.time(), "source": str(source)[:40], "level": level, "key": key[:80], "text": text}, f, ensure_ascii=False)
        os.replace(tmp, os.path.join(q, name))
        return True
    except OSError:
        return False


def _read(path: str) -> Dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and d.get("text"):
            d["_path"] = path
            return d
    except (OSError, ValueError):
        pass
    return {}


def pending(limit: int = 20) -> List[Dict[str, Any]]:
    """Ждущие отправки события, от старых к новым."""
    try:
        q = _dir("queue")
        names = sorted(n for n in os.listdir(q) if n.endswith(".json") and not n.startswith("."))[:limit]
    except OSError:
        return []
    out = []
    for n in names:
        e = _read(os.path.join(q, n))
        if e:
            out.append(e)
        else:
            try:
                os.remove(os.path.join(q, n))        # повреждённый файл не должен блокировать очередь
            except OSError:
                pass
    return out


def done(event: Dict[str, Any]) -> None:
    """Событие отправлено: переносится в журнал; журнал обрезается до MAX_LOG."""
    try:
        src = event["_path"]
        lg = _dir("log")
        os.replace(src, os.path.join(lg, os.path.basename(src)))
        names = sorted(os.listdir(lg))
        for n in names[:-MAX_LOG]:
            os.remove(os.path.join(lg, n))
    except (OSError, KeyError):
        pass


def history(limit: int = 100) -> List[Dict[str, Any]]:
    """Последние события, новые первыми; sent=False для тех, что ещё в очереди."""
    rows: List[Dict[str, Any]] = []
    for name, sent in (("queue", False), ("log", True)):
        try:
            d = _dir(name)
            for n in sorted(os.listdir(d))[-limit:]:
                if n.endswith(".json") and not n.startswith("."):
                    e = _read(os.path.join(d, n))
                    if e:
                        e.pop("_path", None)
                        e["sent"] = sent
                        rows.append(e)
        except OSError:
            pass
    rows.sort(key=lambda e: e.get("ts", 0), reverse=True)
    return rows[:limit]


def queue_size() -> int:
    try:
        return len([n for n in os.listdir(_dir("queue")) if n.endswith(".json") and not n.startswith(".")])
    except OSError:
        return 0
