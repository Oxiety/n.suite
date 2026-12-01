"""Командная строка n.exp."""
from __future__ import annotations

import os
import sys
from typing import List, Optional

from . import PRODUCT, __version__

HELP = f"""{PRODUCT} {__version__}: файловый менеджер в терминале

  nexp [ПАПКА]     открыть проводник (по умолчанию текущая папка)
  nexp --version   версия
  nexp --selftest  самопроверка

Внутри: стрелки или касание, Enter открыть, C/X/V копировать-вырезать-вставить,
D в корзину, R переименовать, N создать, O остальное, ? подсказка, Esc выход.
Для системных папок запускайте через sudo: sudo nexp /etc
"""


def selftest() -> int:
    import tempfile
    from . import fs
    with tempfile.TemporaryDirectory() as d:
        a = fs.touch(d, "a.txt")
        b = fs.mkdir(d, "b")
        fs.copy(a, b)
        assert [e.name for e in fs.list_dir(d)] == ["b", "a.txt"]
        arc = fs.make_archive([a], d, "t", "zip")
        assert fs.extract(arc, d)
    print(f"{PRODUCT}: самопроверка пройдена")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("-h", "--help", "help"):
        print(HELP)
        return 0
    if argv and argv[0] in ("-V", "--version", "version"):
        print(f"{PRODUCT} {__version__}")
        return 0
    if argv and argv[0] == "--selftest":
        return selftest()
    start = argv[0] if argv else os.getcwd()
    start = os.path.expanduser(start)
    if os.path.isfile(start):
        start = os.path.dirname(os.path.abspath(start))
    if not os.path.isdir(start):
        print(f"Папки «{start}» нет.", file=sys.stderr)
        return 2
    from .app import run
    return run(start)
