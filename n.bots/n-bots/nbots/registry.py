"""Реестр ботов: описание, поля настройки, класс."""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional, Type

from .bot import Bot


class Field:
    """Поле настройки. required — значение обязательно (мастер не примет пустое); check — функция «значение → текст ошибки или None»."""

    def __init__(self, key: str, label: str, default: str = "", secret: bool = False, hint: str = "",
                 required: bool = False, check: Optional[Callable[[str], Optional[str]]] = None) -> None:
        self.key, self.label, self.default, self.secret, self.hint = key, label, default, secret, hint
        self.required, self.check = required, check


def check_repo(v: str) -> Optional[str]:
    return None if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", v.strip()) else "Формат: владелец/репозиторий, например owner/site-repo"


def check_url(v: str) -> Optional[str]:
    return None if not v.strip() or re.fullmatch(r"https?://[^\s/]+\S*", v.strip()) else "Адрес должен начинаться с https://"


class Spec:
    def __init__(self, id: str, title: str, desc: str, fields: List[Field], needs_groups: bool = False,
                 custom: Optional[Dict[str, Any]] = None) -> None:
        self.id, self.title, self.desc, self.fields, self.needs_groups = id, title, desc, fields, needs_groups
        self.custom = custom                      # описание своего бота (None — встроенный)

    def cls(self) -> Type[Bot]:
        if self.custom is not None:
            from . import custom
            return custom.bot_class(self.custom)
        if self.id == "sentinel":
            from .bots.sentinel import Sentinel
            return Sentinel
        if self.id == "music":
            from .bots.music import Music
            return Music
        if self.id == "notes":
            from .bots.notes import Notes
            return Notes
        from .bots.northling import Northling
        return Northling


SPECS: List[Spec] = [
    Spec("sentinel", "Сторож", "Следит за сервером и шлёт тревоги. Только чтение.", [
        Field("disk_percent", "Порог диска, %", "90"),
        Field("mem_percent", "Порог памяти, %", "92"),
        Field("load_per_cpu", "Порог нагрузки на ядро", "2.0")], True),
    Spec("music", "n.music", "Обложки, ссылки на тексты и скачивание треков (yt-dlp).", [
        Field("country", "Страна каталога (двухбуквенный код, например us или de)", "ru"),
        Field("musixmatch_key", "Ключ Musixmatch (необязательно)", "", True, "для коротких фрагментов текста"),
        Field("cache_mb", "Лимит кэша аудио, МБ", "500", False, "старые треки вытесняются сами"),
        Field("uwu", "uwu-режим по умолчанию? (yes/no)", "no", False, "переключается и в боте: /uwu")]),
    Spec("notes", "Заметки", "Заметки, файлы и напоминания («завтра в 9», «каждый понедельник»).", [
        Field("tz", "Часовой пояс", "", False, "пусто — часовой пояс сервера; например Europe/Berlin")]),
    # id «northling» оставлен внутри для совместимости с установленными службами (n-bot@northling) и манифестом n.ui
    Spec("northling", "Сайт", "Загрузка артов, фото и музыки на сайт без админки.", [
        Field("github_token", "GitHub-токен (Contents: read and write)", "", True),
        Field("repo", "Репозиторий сайта (владелец/имя)", "", False, "например owner/site-repo", True, check_repo),
        Field("branch", "Ветка", "main"),
        Field("site_url", "Адрес сайта", "", False, "например https://example.com; необязательно", False, check_url),
        Field("new_first", "Новые сверху? (yes/no)", "no", False, "no — в конец списка, как в админке"),
        Field("tz", "Часовой пояс для дат", "", False, "пусто — часовой пояс сервера")]),
]


def all_specs() -> List[Spec]:
    """Встроенные боты + свои из /etc/n-suite/custom-bots."""
    from . import custom
    extra = [Spec(d["id"], d.get("title", d["id"]), d.get("desc", "Свой бот"), [], False, d) for d in custom.load_defs()]
    return SPECS + extra


def spec(bot_id: str) -> Spec:
    for s in all_specs():
        if s.id == bot_id:
            return s
    raise KeyError(bot_id)
