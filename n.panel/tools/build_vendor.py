#!/usr/bin/env python3
"""Собирает vendor/xp.css и vendor/98.css из исходников XP.css (botoxparty, MIT) без npm-зависимостей проекта.
Использование: build_vendor.py <папка с клоном XP.css> <папка вывода> [путь к esbuild].
Нужен только esbuild: он раскрывает вложенность CSS и сжимает файл."""
import os
import re
import shutil
import subprocess
import sys
import urllib.parse

SRC, OUT = sys.argv[1], sys.argv[2]
ESB = sys.argv[3] if len(sys.argv) > 3 else "esbuild"


def unwrap_plus(text: str) -> str:
    """В SCSS-исходниках `+ { label { ... } }` означает `& + label { ... }`: раскрываем в валидную вложенность CSS."""
    while True:
        m = re.search(r"\+\s*\{", text)
        if not m:
            return text
        start, depth, i = m.end(), 1, m.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            i += 1
        inner = text[start:i - 1]
        out, d, buf = [], 0, ""
        for ch in inner:
            if ch == "{":
                if d == 0:
                    buf = "+ " + buf.strip() + " "
                d += 1
            elif ch == "}":
                d -= 1
            buf += ch
            if ch == "}" and d == 0:
                out.append(buf)
                buf = ""
        text = text[:m.start()] + "".join(out) + text[i:]


def inline(path: str, seen=None) -> str:
    text = open(path, encoding="utf-8").read()
    base = os.path.dirname(path)

    def imp(m):
        p = os.path.normpath(os.path.join(base, m.group(1)))
        return inline(p)
    text = re.sub(r'@import\s+"([^"]+)";', imp, text)

    def svg(m):
        rel = m.group(1)
        for d in (base, os.path.join(SRC, "gui")):
            p = os.path.normpath(os.path.join(d, rel))
            if os.path.isfile(p):
                data = re.sub(r"\s+", " ", open(p, encoding="utf-8").read()).strip()
                return 'url("data:image/svg+xml,' + data.replace("%", "%25").replace("#", "%23").replace('"', "'") + '")'
        raise SystemExit("нет иконки " + rel)
    text = unwrap_plus(text)
    text = re.sub(r'svg-load\("([^"]+)"\)', svg, text)
    text = re.sub(r'url\("fonts/converted/([^"]+)"\)', r'url("fonts/\1")', text)
    return text


os.makedirs(os.path.join(OUT, "fonts"), exist_ok=True)
for f in os.listdir(os.path.join(SRC, "gui/fonts/converted")):
    shutil.copy(os.path.join(SRC, "gui/fonts/converted", f), os.path.join(OUT, "fonts", f))
shutil.copy(os.path.join(SRC, "LICENSE"), os.path.join(OUT, "LICENSE-XP.css.txt"))
for theme, name in (("XP", "xp"), ("98", "98")):
    css = inline(os.path.join(SRC, "themes", theme, "index.scss"))
    tmp = os.path.join(OUT, name + ".src.css")
    open(tmp, "w", encoding="utf-8").write(css)
    subprocess.check_call([ESB, tmp, "--minify", "--target=chrome90,firefox90,safari14", "--outfile=" + os.path.join(OUT, name + ".css")])
    os.remove(tmp)
    print(name, os.path.getsize(os.path.join(OUT, name + ".css")))

for name in ("xp", "98"):
    open(os.path.join(OUT, name + ".layer.css"), "w").write('@import url("%s.css") layer(lib);\n' % name)
open(os.path.join(OUT, "none.css"), "w").write("/* тема nui: без внешних стилей */\n")
