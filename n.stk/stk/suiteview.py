"""Раздел «n.suite»: какие программы набора стоят на сервере, их версии и службы."""
from __future__ import annotations

from typing import List, Tuple

from nui import suite
from nui import term as ui
from nui.term import C, Term, pager, st

Check = Tuple[str, str, str]


def _apps():
    comps = suite.components()
    for cid, state in suite.detect().items():
        if comps[cid].get("kind") != "lib":
            yield cid, comps[cid], state


def checks() -> List[Check]:
    """Для диагностики: у установленных программ с службами хотя бы одна должна работать."""
    out: List[Check] = []
    for cid, c, s in _apps():
        if not s.installed or not c.get("units"):
            continue
        if s.active is None:
            continue
        if s.active:
            out.append(("ok", c["title"], f"{s.version}, работает: {', '.join(u.split('.')[0] for u in s.services)}"))
        else:
            out.append(("warn", c["title"], f"{s.version}, но ни одна служба не запущена ({c['units'][0].split('.')[0]}…)"))
    return out


def lines() -> List[str]:
    out = [st("Программы набора на этом сервере", C.acc, bold=True), ""]
    for cid, c, s in _apps():
        if s.installed:
            svc = ""
            if s.active is True:
                svc = st("  ● работает", C.ok)
            elif s.active is False:
                svc = st("  ○ службы остановлены", C.warn)
            out.append(f"  {st('●', C.ok)} {st(c['title'].ljust(12), C.text, bold=True)} {s.version.ljust(8)}{svc}")
        else:
            out.append(f"  {st('○', C.dim)} {st(c['title'].ljust(12), C.dim)} {st('не установлена', C.dim)}"
                       f"   {st('nsuite install ' + cid, C.dim)}")
    cfg = suite.config()
    out += ["", st("Общий конфиг", C.acc, bold=True),
            f"  {suite.config_path()}" + ("" if cfg else st("  (нет — программы используют свои настройки)", C.dim))]
    for k in sorted(cfg):
        out.append(f"    {k}: {cfg[k]}")
    out += ["", st("Установка и обновление:  sudo nsuite install <программы>  ·  sudo nsuite update", C.dim)]
    return out


def run_view(term: Term) -> None:
    pager(term, "n.suite", lines())
