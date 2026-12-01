"""nhelp — краткая справка по всем командам набора (берётся из манифеста, поэтому всегда актуальна)."""
from __future__ import annotations

import shutil
from typing import List

from nui import suite


def _wrap(text: str, width: int, indent: int) -> List[str]:
    out, line = [], ""
    for w in text.split():
        if line and len(line) + 1 + len(w) > width - indent:
            out.append(line)
            line = w
        else:
            line = f"{line} {w}".strip()
    if line:
        out.append(line)
    return out or [""]


def render(only: str = "", width: int = 0) -> str:
    width = width or min(shutil.get_terminal_size((80, 24)).columns, 100)
    comps = {k: v for k, v in suite.components().items() if v.get("commands")}
    if only:
        key = only.lower().lstrip("n").lstrip(".").strip() or only.lower()
        match = [k for k, v in comps.items() if only.lower() in (k, v["title"].lower().replace(" ", ""))
                 or key == k or any(b == only for b in v.get("bins", []))]
        if not match:
            return f"Нет такой программы: {only}. Доступные: {', '.join(comps)}"
        comps = {k: comps[k] for k in match}
    lines: List[str] = []
    narrow = width < 64
    for cid, c in comps.items():
        head = _wrap(f"{c['title']} — {c['desc']}", width, 0)
        lines += head
        for cmd in c["commands"]:
            name, desc = cmd["name"], cmd["desc"]
            if narrow or len(name) > 28:
                lines.append(f"  {name}")
                lines += ["      " + s for s in _wrap(desc, width, 6)]
            else:
                pad = 30
                wrapped = _wrap(desc, width, pad + 2)
                lines.append(f"  {name:<{pad}}{wrapped[0]}")
                lines += [" " * (pad + 2) + s for s in wrapped[1:]]
        lines.append("")
    if not only:
        for t in ("Подробнее о программе: nhelp stk (или mail, exp, bots).", "Проверка зависимостей: sudo nsuite doctor"):
            lines += _wrap(t, width, 0)
    return "\n".join(lines).rstrip() + "\n"


def main(argv: List[str]) -> int:
    if argv and argv[0] in ("-h", "--help"):
        print("nhelp [ПРОГРАММА] — краткая справка по командам n.suite")
        return 0
    print(render(argv[0] if argv else ""), end="")
    return 0
