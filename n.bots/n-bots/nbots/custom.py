"""Свои боты: добавляются прямо из nbots, без правки кода n.suite и переживают обновления.

Определения лежат в /etc/n-bots/custom-bots/ (читает служба nbots, пишет root):
  <id>.json  — описание (название, вид, кнопки);
  <id>.py    — только для вида «script»: класс Custom(Bot) с вашей логикой.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
from typing import Any, Dict, List, Optional, Type

from .bot import Bot
from .core import CONFIG_DIR, P, SERVICE_USER, atomic_write

CUSTOM_DIR = P(os.path.join(CONFIG_DIR, "custom-bots"))
ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,23}$")
RESERVED = {"sentinel", "music", "northling", "notes", "custom", "all"}

SCRIPT_TEMPLATE = '''"""Свой бот «{title}». Файл можно править; после правки выполните: sudo nbots restart {id}."""
from nbots.bot import Bot


class Custom(Bot):
    id = "{id}"
    title = "{title}"
    COMMANDS = [("menu", "показать кнопки"), ("ping", "проверка связи")]
    MENU = [["🏓 Пинг"]]
    BUTTONS = {{"🏓 Пинг": "cmd_ping"}}
    PLACEHOLDER = "Что делаем?"

    def welcome(self) -> str:
        return "Здравствуйте! Это бот «{title}». Его код находится в {path}"

    def cmd_ping(self, msg, args):
        self.say(msg["chat"]["id"], "Понг 🏓 Всё работает.")
'''


def path_json(bot_id: str) -> str:
    return os.path.join(CUSTOM_DIR, bot_id + ".json")


def path_py(bot_id: str) -> str:
    return os.path.join(CUSTOM_DIR, bot_id + ".py")


def valid_id(bot_id: str) -> Optional[str]:
    if not ID_RE.match(bot_id):
        return "Латиница, цифры и дефис, 2–24 символа, начинается с буквы"
    if bot_id in RESERVED:
        return "Это имя занято встроенным ботом"
    return None


def load_defs() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    try:
        names = sorted(os.listdir(CUSTOM_DIR))
    except OSError:
        return out
    for n in names:
        if not n.endswith(".json"):
            continue
        try:
            with open(os.path.join(CUSTOM_DIR, n), encoding="utf-8") as fh:
                d = json.load(fh)
        except (OSError, ValueError):
            continue
        if isinstance(d, dict) and not valid_id(str(d.get("id", ""))) and d.get("kind") in ("simple", "script"):
            out.append(d)
    return out


def save_def(d: Dict[str, Any]) -> None:
    atomic_write(path_json(d["id"]), json.dumps(d, ensure_ascii=False, indent=2) + "\n", 0o644)


def create(bot_id: str, title: str, kind: str, desc: str = "") -> Dict[str, Any]:
    err = valid_id(bot_id)
    if err:
        raise ValueError(err)
    if os.path.exists(path_json(bot_id)):
        raise ValueError("Бот с таким именем уже есть")
    os.makedirs(CUSTOM_DIR, mode=0o755, exist_ok=True)
    d: Dict[str, Any] = {"id": bot_id, "title": title.strip() or bot_id, "kind": kind,
                         "desc": desc.strip() or ("Свой бот" if kind == "simple" else "Свой бот (Python)")}
    if kind == "simple":
        d["welcome"] = "Здравствуйте! Выберите действие кнопками внизу 👇"
        d["buttons"] = [{"label": "👋 Привет", "reply": "И вам здравствуйте!"}]
    else:
        atomic_write(path_py(bot_id), SCRIPT_TEMPLATE.format(id=bot_id, title=d["title"].replace('"', "'").replace("\\", ""),
                                                              path=path_py(bot_id)), 0o644)
    save_def(d)
    return d


def remove(bot_id: str) -> None:
    for p in (path_json(bot_id), path_py(bot_id)):
        try:
            os.remove(p)
        except OSError:
            pass


def is_custom(bot_id: str) -> bool:
    return os.path.exists(path_json(bot_id))


def simple_class(d: Dict[str, Any]) -> Type[Bot]:
    """Бот «кнопка → ответ»: описывается одним JSON, без кода."""
    buttons = [b for b in d.get("buttons", []) if isinstance(b, dict) and b.get("label") and b.get("reply")][:24]
    rows = [[b["label"] for b in buttons[i:i + 2]] for i in range(0, len(buttons), 2)]
    attrs: Dict[str, Any] = {"id": d["id"], "title": d.get("title", d["id"]), "MENU": rows or [["❓ Помощь"]],
                             "COMMANDS": [("menu", "показать кнопки"), ("help", "помощь")],
                             "PLACEHOLDER": "Выберите действие 👇", "BUTTONS": {}}

    def make(reply: str):
        def handler(self: Bot, msg: Dict[str, Any], args: str) -> None:
            self.say(msg["chat"]["id"], reply)
        return handler

    for i, b in enumerate(buttons):
        name = f"cmd_b{i}"
        attrs[name] = make(str(b["reply"]))
        attrs["BUTTONS"][b["label"]] = name
    if not buttons:
        attrs["BUTTONS"]["❓ Помощь"] = "cmd_help"
    welcome = str(d.get("welcome") or "Здравствуйте!")
    attrs["welcome"] = lambda self: welcome
    return type("SimpleBot_" + d["id"].replace("-", "_"), (Bot,), attrs)


def script_class(bot_id: str) -> Type[Bot]:
    spec = importlib.util.spec_from_file_location("nbots_custom_" + bot_id.replace("-", "_"), path_py(bot_id))
    if not spec or not spec.loader:
        raise ImportError(f"не удалось открыть {path_py(bot_id)}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)           # код принадлежит владельцу сервера, поэтому выполняется
    cls = getattr(mod, "Custom", None)
    if not (isinstance(cls, type) and issubclass(cls, Bot)):
        raise ImportError(f"в {path_py(bot_id)} нет класса Custom(Bot)")
    cls.id = bot_id
    return cls


def bot_class(d: Dict[str, Any]) -> Type[Bot]:
    return simple_class(d) if d["kind"] == "simple" else script_class(d["id"])
