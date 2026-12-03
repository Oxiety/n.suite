#!/usr/bin/env python3
"""Проверка и чистка эмодзи в репозитории n.suite.

  python3 tools/noemoji.py            проверить (код выхода 1, если нашлись)
  python3 tools/noemoji.py --fix      заменить на текст / убрать

Эмодзи в n.suite не используются: ни в интерфейсе, ни в документации, ни в тестах.
Исключения: боты Telegram (n.bots) целиком и значки папок и файлов в проводнике (n.exp) и в дереве прав (stk/perms.py): см. ALLOWED.
Обычные символы интерфейса (стрелки ← ↑ → ↓, рамки, ● ○ ▲ ▸ ✓ ✗ ★) разрешены:
они не входят в набор Emoji и одинаково выглядят в любом терминале, включая телефонные.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

# Символы BMP со свойством Unicode Emoji=Yes (кроме цифр, # и *), которые могут встретиться в тексте.
_BMP = (
    "‼⁉™ℹ↔↕↖↗↘↙↩↪⌚⌛⌨⏏"
    "⏩⏪⏫⏬⏭⏮⏯⏰⏱⏲⏳⏸⏹⏺Ⓜ▪▫"
    "▶◀◻◼◽◾☀☁☂☃☄☎☑☔☕☘☝"
    "☠☢☣☦☪☮☯☸☹☺♀♂♈♉♊♋♌"
    "♍♎♏♐♑♒♓♟♠♣♥♦♨♻♾♿⚒"
    "⚓⚔⚕⚖⚗⚙⚛⚜⚠⚡⚧⚪⚫⚰⚱⚽⚾"
    "⛄⛅⛈⛎⛏⛑⛓⛔⛩⛪⛰⛱⛲⛳⛴⛵⛷"
    "⛸⛹⛺⛽✂✅✈✉✊✋✌✍✏✒✔✖✝"
    "✡✨✳✴❄❇❌❎❓❔❕❗❣❤➕➖➗"
    "➡➰➿⤴⤵⬅⬆⬇⬛⬜⭐⭕〰〽㊗㊙"
)
EMOJI_CHARS = "[" + _BMP + "\U0001F000-\U0001FAFF️‍⃣]"
EMOJI = re.compile("(?:" + EMOJI_CHARS + ")+")

# Смысловые значки: в начале строки заменяются короткой текстовой меткой, иначе просто убираются.
TAGS = {
    "✅": "[ok]", "✔": "[ok]", "\U0001F7E2": "[ok]",
    "❌": "[x]", "✖": "[x]", "\U0001F534": "[!]",
    "⚠": "[!]", "\U0001F6A8": "[!]", "\U0001F7E0": "[!]", "\U0001F7E1": "[~]",
    "\U0001F6D1": "[!]", "\U0001F6AB": "[x]",
}
# Единственное разрешённое исключение: значки папок и файлов в проводнике и в дереве прав (текстом их не передать).
ALLOWED = {
    "n.stk/stk/perms.py": "\U0001F4C1\U0001F4C2\U0001F4C4",
    "n.exp/nexp/": "\U0001F4C1\U0001F4C2\U0001F4C4\U0001F517\U0001F5BC\U0001F3B5\U0001F3AC\U0001F4E6\U0001F4DD\U0001F4BE\U0001F9E9",
    "n.bots/": "*",                                    # в ботах эмодзи оставлены: это часть живого языка и кнопок Telegram
    "n.exp/tests/": "\U0001F4C1\U0001F4C2\U0001F4C4\U0001F517\U0001F5BC\U0001F3B5\U0001F3AC\U0001F4E6\U0001F4DD\U0001F4BE\U0001F9E9",
}
SKIP_DIRS = {".git", "__pycache__", "node_modules"}
BINARY = (".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff", ".woff2", ".zip", ".gz")


def tracked(root: str) -> list[str]:
    try:
        out = subprocess.check_output(["git", "-C", root, "ls-files"], text=True, stderr=subprocess.DEVNULL)
        files = [f for f in out.split("\n") if f]
        if files:
            return [os.path.join(root, f) for f in files]
    except Exception:
        pass
    res = []
    for d, ds, fs in os.walk(root):
        ds[:] = [x for x in ds if x not in SKIP_DIRS]
        res += [os.path.join(d, f) for f in fs]
    return res


def allowed_for(rel: str) -> str:
    rel = rel.replace(os.sep, "/")
    allowed = [v for k, v in ALLOWED.items() if rel == k or (k.endswith("/") and rel.startswith(k))]
    return "*" if "*" in allowed else "".join(allowed)


def scan(text: str, allow: str = "") -> list[tuple[int, str]]:
    hits = []
    for i, line in enumerate(text.split("\n"), 1):
        if allow:
            line = "".join(c for c in line if c not in allow)
        m = EMOJI.findall(line)
        if m:
            hits.append((i, "".join(m)))
    return hits


def _clean(seq: str) -> str:
    return "".join(c for c in seq if c not in "️‍⃣")


def fix_text(text: str) -> str:
    """Заменяет эмодзи: смысловые значки в начале строки (\u2705, \u26a0 ...) становятся меткой [ok] / [!] / [x],
    остальные убираются вместе с одним соседним пробелом."""
    pat = re.compile(r"((?<=\S) )?(" + EMOJI.pattern + r")( ?)")

    def repl(m: re.Match) -> str:
        g1, seq, g3 = m.group(1) or "", _clean(m.group(2)), m.group(3) or ""
        if not seq:
            return (g1 + g3) if (g1 and g3) else (g1 or g3 if False else "")
        if not g1 and g3 and seq[0] in TAGS:
            return TAGS[seq[0]] + " "
        if g1 and g3:
            return " "
        return ""
    return pat.sub(repl, text)


def process(root: str, fix: bool) -> int:
    bad = 0
    for path in tracked(root):
        if path.endswith(BINARY) or os.path.basename(path) == "noemoji.py":
            continue
        try:
            text = open(path, encoding="utf-8").read()
        except (UnicodeDecodeError, IsADirectoryError, FileNotFoundError):
            continue
        allow = allowed_for(os.path.relpath(path, root))
        if allow == "*":
            continue
        hits = scan(text, allow)
        if not hits:
            continue
        bad += len(hits)
        if fix:
            if allow:
                continue                                  # в разрешённых файлах автоматически не чистим
            new = fix_text(text)
            open(path, "w", encoding="utf-8").write(new)
        else:
            for ln, ch in hits[:5]:
                print(f"{os.path.relpath(path, root)}:{ln}: {ch}")
            if len(hits) > 5:
                print(f"{os.path.relpath(path, root)}: ... всего строк: {len(hits)}")
    return bad


def main(argv: list[str]) -> int:
    root = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    fix = "--fix" in argv
    n = process(root, fix)
    if fix:
        print("исправлено строк:", n)
        return 0
    if n:
        print(f"Найдены эмодзи: {n} строк. Запусти: python3 tools/noemoji.py --fix")
        return 1
    print("Эмодзи не найдено.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
