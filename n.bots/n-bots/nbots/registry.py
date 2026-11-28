"""Реестр ботов: описание, поля настройки, класс."""
from __future__ import annotations

from typing import Any, Dict, List, Type

from .bot import Bot


class Field:
    def __init__(self, key: str, label: str, default: str = "", secret: bool = False, hint: str = "") -> None:
        self.key, self.label, self.default, self.secret, self.hint = key, label, default, secret, hint


class Spec:
    def __init__(self, id: str, title: str, desc: str, fields: List[Field], needs_groups: bool = False) -> None:
        self.id, self.title, self.desc, self.fields, self.needs_groups = id, title, desc, fields, needs_groups

    def cls(self) -> Type[Bot]:
        if self.id == "sentinel":
            from .bots.sentinel import Sentinel
            return Sentinel
        if self.id == "music":
            from .bots.music import Music
            return Music
        from .bots.northling import Northling
        return Northling


SPECS: List[Spec] = [
    Spec("sentinel", "Сторож", "Следит за сервером и шлёт тревоги. Только чтение.", [
        Field("disk_percent", "Порог диска, %", "90"),
        Field("mem_percent", "Порог памяти, %", "92"),
        Field("load_per_cpu", "Порог нагрузки на ядро", "2.0")], True),
    Spec("music", "n.music", "Обложки и тексты песен. Аудио — заглушка.", [
        Field("country", "Страна каталога (ru, us…)", "ru"),
        Field("musixmatch_key", "Ключ Musixmatch (необязательно)", "", True, "для коротких фрагментов текста")]),
    Spec("northling", "northling.space", "Загрузка файлов в репозиторий сайта через GitHub.", [
        Field("github_token", "GitHub-токен (repo contents: write)", "", True),
        Field("repo", "Репозиторий", "Oxiety/northling"),
        Field("branch", "Ветка", "main"),
        Field("upload_dir", "Папка загрузок", "img/uploads"),
        Field("site_url", "Адрес сайта", "https://northling.space")]),
]


def spec(bot_id: str) -> Spec:
    for s in SPECS:
        if s.id == bot_id:
            return s
    raise KeyError(bot_id)
