"""Экраны «сайтов из GitHub» в dummy-nginx: U — обновить, I — создать сайт из репозитория."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from . import engine as E
from . import gitsite as G
from nui import term as ui
from nui.term import C, Term, confirm, menu, message, pager, prompt_text, spinner, st

ICON = {"new": ("+", C.ok), "changed": ("~", C.warn), "removed": ("−", C.bad)}


def plan_lines(p: G.Plan, limit: int = 12) -> List[str]:
    out: List[str] = []
    if p.commits:
        out += [st("Что нового:", C.text, bold=True)] + ["  " + c[:70] for c in p.commits[:5]] + [""]
    rows = [("new", f) for f in p.new] + [("changed", f) for f in p.changed] + [("removed", f) for f in p.removed]
    out.append(st(f"Файлов: новых {len(p.new)}, изменится {len(p.changed)}, удалится {len(p.removed)}", C.text, bold=True))
    for k, f in rows[:limit]:
        ic, col = ICON[k]
        out.append("  " + st(ic, col, bold=True) + " " + f[:60])
    if len(rows) > limit:
        out.append(st(f"  …и ещё {len(rows) - limit}", C.dim))
    if p.links_skipped:
        out.append(st(f"  Символических ссылок пропущено: {p.links_skipped} (из соображений безопасности)", C.dim))
    return out


def _pick_repo(term: Term, site_name: str = "", domains: Optional[List[str]] = None) -> Optional[Tuple[str, str, str, List[str]]]:
    """→ (repo, branch, name, domains) либо None."""
    preset = None
    items = [(k, f"{v['repo']}  →  {' '.join(v['domains'])}", "готовый вариант") for k, v in G.PRESETS.items()]
    if items:
        items.append(("m", "Другой репозиторий", "ввести адрес вручную"))
        r = menu(term, "Откуда брать сайт", items, width=90,
                 subtitle=["Репозиторий на GitHub (публичный). Сайт будет копией его файлов."], keys=False)
        if r is None:
            return None
    else:
        r = "m"
    if r in G.PRESETS:
        preset = G.PRESETS[r]
        repo, branch, name, doms = preset["repo"], preset["branch"], site_name or r, list(preset["domains"])
    else:
        repo = prompt_text(term, "Репозиторий", "Адрес: владелец/репо или https://github.com/…", validator=lambda v: G.normalize_repo(v)[1] or None,
                           hint="Например: владелец/репозиторий")
        if not repo:
            return None
        branch, name, doms = "main", site_name, list(domains or [])
    b = prompt_text(term, "Ветка", "Ветка репозитория", branch, validator=G.check_branch)
    if not b:
        return None
    return repo, b, name, doms


def act_update(term: Term, row: Dict[str, Any]):
    s = row["site"]
    err = G.root_error(s)
    if err:
        message(term, "Из GitHub нельзя", [err], "warn")
        return ("warn", err)
    name = s.name
    if not G.get(name):
        pick = None
        for pk, pre in G.PRESETS.items():
            if set(pre["domains"]) & set(s.domains):
                if confirm(term, [f"У сайта домен {' '.join(s.domains)}.", f"Привязать его к репозиторию {pre['repo']} (ветка {pre['branch']})?"],
                           "Привязать к GitHub", yes="Привязать", no="Другой", default_yes=True):
                    pick = (pre["repo"], pre["branch"])
                break
        if not pick:
            r = _pick_repo(term, name, s.domains)
            if not r:
                return ("info", "Отменено.")
            pick = (r[0], r[1])
        ok, msg = G.link(name, pick[0], pick[1])
        if not ok:
            message(term, "Не получилось", [msg], "err")
            return ("err", msg)
    return _update_menu(term, name)


def _update_menu(term: Term, name: str):
    status = None
    plan: Optional[G.Plan] = None
    idx = 0
    while True:
        plan, perr = spinner(term, "Сверяюсь с GitHub…", lambda: G.make_plan(name))
        d = G.describe(name) or {}
        sub = [st(f"{d.get('repo', '?')} · ветка {d.get('branch', '?')}", C.text, bold=True),
               f"Сейчас на сайте: {d.get('deployed') or '—'} {d.get('subject', '')}".rstrip()]
        if perr:
            sub.append(st("Не удалось проверить: " + perr, C.bad))
        elif plan and plan.empty:
            sub.append(st("✓ Сайт актуален, обновлять нечего.", C.ok))
        elif plan:
            sub.append(st(f"Есть обновление: файлов затронет {plan.total}", C.warn, bold=True))
        sub.append("")
        items = [("u", "Обновить", "подтянуть новое; то, чего нет в репозитории, не трогаю"),
                 ("f", "Принудительно обновить", "сайт станет точной копией репозитория, лишнее удалится"),
                 ("z", "Отменить последнее обновление", "вернуть как было" if d.get("can_undo") else "пока нечего отменять"),
                 ("v", "История", "что и когда выкатывалось"),
                 ("r", "Другой репозиторий или ветка", ""),
                 ("x", "Отвязать от GitHub", "файлы сайта останутся")]
        r = menu(term, f"GitHub · {name}", items, subtitle=sub, selected=idx, width=90, status=status,
                 disabled=[] if d.get("can_undo") else ["z"], hints=[("↑↓", "выбор"), ("Enter", "выбрать"), ("Esc", "назад")])
        status = None
        if r is None:
            return ("info", "Готово.") if True else None
        idx = [i[0] for i in items].index(r)
        if r in ("u", "f"):
            force = r == "f"
            p, e = spinner(term, "Считаю, что изменится…", lambda: G.make_plan(name, force=force))
            if not p:
                message(term, "Не получилось", [e], "err")
                continue
            if p.empty:
                message(term, "Обновлять нечего", ["Сайт уже совпадает с репозиторием" + (" (лишних файлов нет)." if force else ".")], "ok")
                continue
            lines = plan_lines(p)
            if force:
                lines += ["", st("Принудительно: правки на сервере затрутся, лишние файлы удалятся.", C.bad, bold=True), "Отменить можно кнопкой «Отменить последнее обновление»."]
            else:
                lines += ["", "Отменить можно кнопкой «Отменить последнее обновление»."]
            if not confirm(term, lines, "Принудительное обновление" if force else "Обновление", danger=force, yes="Обновить", no="Отмена"):
                continue
            ok, msg = spinner(term, "Обновляю сайт…", lambda: G.apply(p))
            status = ("ok" if ok else "err", msg)
        elif r == "z":
            if confirm(term, ["Вернуть сайт к состоянию до последнего обновления?", "Файлы, добавленные тем обновлением, удалятся; изменённые и удалённые вернутся."], "Отмена обновления", yes="Откатить"):
                ok, msg = G.undo(name)
                status = ("ok" if ok else "err", msg)
        elif r == "v":
            h = (G.describe(name) or {}).get("history", [])
            pager(term, f"История · {name}", [f"{x['ts']}  {x['mode']:7} {x.get('from') or '—':>7} → {x.get('to') or '—':<7} файлов {x.get('files', 0)}" for x in reversed(h)] or ["(пока пусто)"])
        elif r == "r":
            pk = _pick_repo(term, name)
            if pk:
                ok, msg = G.link(name, pk[0], pk[1])
                status = ("ok" if ok else "err", "Привязано." if ok else msg)
        elif r == "x":
            if confirm(term, ["Отвязать сайт от репозитория?", "Файлы на сайте не удаляются, просто кнопка обновления перестанет работать."], "Отвязать", yes="Отвязать"):
                G.unlink(name)
                return ("ok", "Отвязано.")


def act_new_from_git(term: Term, row: Optional[Dict[str, Any]]):
    pk = _pick_repo(term)
    if not pk:
        return ("info", "Отменено.")
    repo, branch, name, doms = pk
    names = [s.name for s in E.list_sites()]
    if name in names:
        site = E.get_site(name)
        if confirm(term, [f"Сайт «{name}» уже есть.", "Привязать его к этому репозиторию и обновить из него?"], "Сайт уже существует", yes="Привязать", no="Отмена"):
            ok, msg = G.link(name, repo, branch)
            if not ok:
                message(term, "Не получилось", [msg], "err")
                return ("err", msg)
            return _update_menu(term, name)
        return ("info", "Отменено.")
    name = prompt_text(term, "Имя сайта", "Короткое имя (латиницей)", name, validator=lambda v: E.validate_name(v, names)) if not name or E.validate_name(name, names) else name
    if not name:
        return ("info", "Отменено.")
    ds = prompt_text(term, "Домены", "Домены сайта (через пробел)", " ".join(doms), validator=E.validate_domains, allow_empty=True,
                     hint="Например: example.com www.example.com")
    if ds is None:
        return ("info", "Отменено.")
    domains = E.parse_domains(ds)
    if not confirm(term, [f"Создам сайт «{name}» ({' '.join(domains) or 'без домена'}),", f"скачаю {G.short_repo(G.normalize_repo(repo)[0])} (ветка {branch}) и выложу файлы в {E.web_root().rstrip('/')}/{name}.",
                          "", "HTTPS можно включить потом клавишей H."], "Сайт из GitHub", yes="Создать", no="Отмена"):
        return ("info", "Отменено.")
    ok, msg = spinner(term, "Создаю сайт и качаю репозиторий…", lambda: G.create_site(name, repo, branch, domains))
    if not ok:
        message(term, "Не получилось", [msg], "err")
        return ("err", msg)
    message(term, "Готово", [st(f"Сайт «{name}» создан из {repo}.", C.ok, bold=True), msg, "", "Дальше: домен должен смотреть на IP сервера, потом H — HTTPS.", "Обновлять — клавиша U."], "ok")
    return ("ok", f"Сайт «{name}» создан.")
