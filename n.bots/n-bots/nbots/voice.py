"""Голос ботов: живой тон «на ты» и необязательный uwu-режим.

Таблица фраз — словарь «ключ → вариант»; вариант это:
  • строка;
  • список строк (выбирается случайная — чтобы бот не повторялся как автомат);
  • словарь {"n": обычный, "u": uwu} — каждый из них тоже строка или список.
Если для uwu своего варианта нет, обычная фраза пропускается через uwuify().
Код, <pre>, ссылки и числа uwuify() не трогает — функция бота остаётся исправной, меняется только подача.
"""
from __future__ import annotations

import random
import re
import zlib
from typing import Any, Dict, List, Union

Phrase = Union[str, List[str], Dict[str, Any]]

EMOTES = [":3", ">:3", "UwU", "OwO", "(˶ᵔ ᵕ ᵔ˶)", "(≧◡≦)", "♡", "(*≧ω≦)", "~", "🐾", "✨", "(◕‿◕)♡", "nya~"]
_SWAPS = [("Привет", "Приветик"), ("привет", "приветик"), ("Спасибо", "Спасибочки"), ("спасибо", "спасибочки"),
          ("Пожалуйста", "Пожалуйстааа"), ("Готово", "Готовенько"), ("готово", "готовенько"), ("Хорошо", "Хорошечно"),
          ("Ошибка", "Ой-ой, ошибочка"), ("Не нашёл", "Не нашёл, прости"), ("Сейчас", "Сейчаааас"),
          ("Пока", "Пока-пока"), ("Держи", "Держи-держи")]
_SPLIT = re.compile(r"(<[^>]*>|https?://\S+)")


def uwuify(text: str) -> str:
    """Милая подача для обычной фразы. Не ломает HTML-разметку, <code>/<pre> и ссылки."""
    rnd = random.Random(zlib.crc32(text.encode("utf-8")))
    out: List[str] = []
    skip = 0                                           # внутри <code>/<pre> текст не трогаем
    for tok in _SPLIT.split(text):
        if not tok:
            continue
        low = tok.lower()
        if tok.startswith("<"):
            if low.startswith(("<code", "<pre")):
                skip += 1
            elif low.startswith(("</code", "</pre")):
                skip = max(0, skip - 1)
            out.append(tok)
        elif skip or tok.startswith("http"):
            out.append(tok)
        else:
            for a, b in _SWAPS:
                tok = tok.replace(a, b)
            tok = re.sub(r"(?<=[а-яёa-z])\.(?=\s|$)", "~", tok)            # «Готово.» → «Готово~», но не «1.5»
            tok = re.sub(r"!(?=\s|$)", lambda m: "!" + rnd.choice(["~", "!", " ♡"]), tok)
            out.append(tok)
    res = "".join(out).rstrip()
    if not res.endswith(("</pre>", "</code>")) and not re.search(r"(:3|UwU|OwO|♡|nya~|[~✨🐾)])\s*$", res):
        res += " " + rnd.choice(EMOTES)
    return res


_TAG = re.compile(r"<(?!/?(?:b|i|u|s|em|strong|code|pre|a|tg-spoiler|blockquote)\b)")
_AMP = re.compile(r"&(?!#?\w+;)")


def safe_html(text: str) -> str:
    """Смайлики вроде «><» — это не теги. Голый «<» и «&» Telegram отвергает целиком, поэтому экранируем всё, что не настоящая разметка."""
    return _AMP.sub("&amp;", _TAG.sub("&lt;", text))


class Voice:
    """Достаёт фразу по ключу в нужной подаче и подставляет значения: v("done", name="x")."""

    def __init__(self, table: Dict[str, Phrase], uwu: bool = False) -> None:
        self.table, self.uwu = table, uwu

    @staticmethod
    def _pick(v: Any) -> str:
        return random.choice(v) if isinstance(v, list) else str(v)

    def __call__(self, key: str, **kw: Any) -> str:
        ph = self.table.get(key) or BASE.get(key)
        if ph is None:
            return key
        if isinstance(ph, dict):
            raw = self._pick(ph["u"]) if self.uwu and "u" in ph else self._pick(ph["n"])
            if self.uwu and "u" not in ph:
                raw = uwuify(raw)
        else:
            raw = self._pick(ph)
            if self.uwu:
                raw = uwuify(raw)
        try:
            out = raw.format(**kw) if kw else raw
        except (KeyError, IndexError):
            out = raw
        return safe_html(out)


# Общие фразы: подходят любому боту. Свои ботам дописывать в собственных таблицах.
BASE: Dict[str, Phrase] = {
    "private": {"n": "🔒 Это приватный бот. Твой Telegram ID: <code>{user}</code>\nЕсли ты хозяин — впиши этот ID в настройки бота.",
                "u": "🔒 Ой, это личный бот, я пока не знаю тебя ><\nТвой Telegram ID: <code>{user}</code> — если ты хозяин, впиши его в настройки, и мы подружимся :3"},
    "cancelled": {"n": ["✖️ Ладно, отменил.", "✖️ Окей, проехали.", "✖️ Отменено — ничего не трогал."],
                  "u": ["✖️ Хорошечко, отменил~ :3", "✖️ Ой, ладно-ладно, ничего не делаем UwU"]},
    "unknown_cmd": {"n": "Не знаю такой команды 🤔 Жми /menu — там всё, что я умею.",
                    "u": "Эмм, такой команды я не знаю >< Жми /menu, там всё-всё, что я умею :3"},
    "need_button": {"n": "Сейчас жду нажатия кнопки под сообщением выше 👆 (или /cancel, если передумал).",
                    "u": "Я сейчас жду, пока ты нажмёшь кнопочку выше 👆 (или /cancel, если передумал~)"},
    "need_text": {"n": "Мне нужен текст — напиши словами.", "u": "Мне нужны слова, напиши текстиком, пожалуйста~"},
    "outdated": {"n": "Это сообщение уже устарело — повтори действие заново.", "u": "Ой, это сообщение уже протухло >< Давай заново?"},
    "oops": {"n": "❌ Что-то пошло не так: {err}", "u": "❌ Ой-ой, что-то сломалось: {err} ><"},
}
