"""Интерфейс n.exp: проводник на движке n.ui (таблица на широком экране, карточки и тапы на телефоне)."""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from nui import term as ui
from nui.term import (Act, C, Col, Term, confirm, list_view, menu, message, pager, prompt_text, spinner, st, wrap)

from . import PRODUCT, __version__, fs

Row = Dict[str, Any]


class Explorer:
    def __init__(self, start: str) -> None:
        self.cwd = fs.norm(start)
        self.hidden = False
        self.sort = "name"
        self.reverse = False
        self.marks: Set[str] = set()
        self.clip_mode = ""                       # "copy" | "cut"
        self.clip: List[str] = []
        self.uni = ui.G["h"] != "-"

    # ───── данные ─────
    def icon(self, e: Optional[fs.Entry], opened: bool = False) -> str:
        table = fs.ICONS if self.uni else fs.ASCII_ICONS
        if e is None:
            return table["dir_open"]
        return table["dir_open" if opened else e.kind]

    def load(self) -> List[Row]:
        rows: List[Row] = []
        parent = os.path.dirname(self.cwd)
        if parent != self.cwd:
            rows.append({"id": "..", "name": "..", "e": None, "up": True})
        try:
            entries = fs.list_dir(self.cwd, self.hidden, self.sort, self.reverse)
        except fs.FsError as exc:
            rows.append({"id": "!err", "name": str(exc), "e": None, "err": True})
            return rows
        for e in entries:
            rows.append({"id": e.path, "name": e.name, "e": e})
        return rows

    def label(self, r: Row) -> str:
        e: Optional[fs.Entry] = r["e"]
        if r.get("err"):
            return r["name"]
        if e is None:
            return f"{self.icon(None)} .."
        mark = "[x] " if e.path in self.marks else ""
        tail = "/" if e.is_dir and not e.is_link else ""
        link = f" -> {e.target}" if e.is_link else ""
        return f"{mark}{self.icon(e)} {e.name}{tail}{link}"

    def size_of(self, r: Row) -> str:
        e = r["e"]
        return "" if e is None or e.is_dir else fs.human_size(e.size)

    def color(self, r: Row):
        e = r["e"]
        if r.get("err"):
            return C.bad
        if e is None or e.is_dir:
            return C.acc
        if e.broken:
            return C.bad
        if e.is_link:
            return C.blue
        if e.mode & 0o111:
            return C.ok
        return C.dim if e.name.startswith(".") else C.text

    def card(self, r: Row):
        e = r["e"]
        if e is None:
            return self.label(r), "" if r.get("err") else "на уровень выше", self.color(r)
        sub = " · ".join(x for x in (self.size_of(r), fs.fmt_mode(e.mode), fs.fmt_time(e.mtime)) if x)
        return self.label(r), sub, self.color(r)

    def info(self) -> List[str]:
        w = shutil.get_terminal_size((80, 24)).columns
        lines = [st(x, C.text, bold=True) for x in wrap("Папка: " + self.cwd, max(w - 4, 20))]
        extra = []
        if self.marks:
            extra.append(f"отмечено: {len(self.marks)}")
        if self.clip:
            extra.append(("копирование" if self.clip_mode == "copy" else "перенос") + f": {len(self.clip)} (V: вставить сюда)")
        if self.hidden:
            extra.append("скрытые показаны")
        if extra:
            lines.append(st(" · ".join(extra), C.dim))
        return lines

    # ───── цели действий ─────
    def targets(self, row: Optional[Row]) -> List[str]:
        if self.marks:
            return sorted(p for p in self.marks if os.path.lexists(p))
        if row and row["e"] is not None:
            return [row["e"].path]
        return []

    def need_targets(self, row: Optional[Row]) -> Tuple[Optional[List[str]], Optional[Tuple[str, str]]]:
        t = self.targets(row)
        if not t:
            return None, ("warn", "Сначала выберите файл или папку.")
        return t, None

    # ───── навигация ─────
    def go(self, path: str) -> Optional[Tuple[str, str]]:
        path = fs.norm(path)
        if not os.path.isdir(path):
            return ("err", f"«{path}» не папка или её нет.")
        if not os.access(path, os.R_OK | os.X_OK):
            return ("err", fs.describe_oserror(PermissionError(), path))
        self.cwd = path
        self.marks.clear()
        return ("top", "")

    def open_row(self, term: Term, row: Row) -> Any:
        e: Optional[fs.Entry] = row["e"]
        if row.get("err"):
            return None
        if e is None:
            came = self.cwd
            res = self.go(os.path.dirname(self.cwd))
            return res
        if e.is_dir:
            return self.go(e.path)
        if fs.is_archive(e.name):
            ch = menu(term, e.name, [("x", "Распаковать здесь", "в новую папку рядом с архивом"),
                                     ("v", "Посмотреть как текст", "если это обычный файл")], width=70)
            if ch == "x":
                return self.extract(term, row)
            if ch != "v":
                return ("info", "Отменено.")
        return self.view_file(term, e)

    def view_file(self, term: Term, e: fs.Entry) -> Any:
        try:
            lines = fs.read_text(e.path)
        except fs.FsError as exc:
            return ("err", str(exc))
        if lines is None:
            message(term, e.name, fs.info_lines(e) + ["", "Это двоичный файл: показать его как текст нельзя."], "info")
            return None
        pager(term, e.name, lines or ["(пустой файл)"])
        return None

    # ───── действия ─────
    def act_info(self, term: Term, row: Optional[Row]) -> Any:
        if row is None or row["e"] is None:
            message(term, "Папка", [f"Путь: {self.cwd}"] + (["Права: " + fs.fmt_mode(os.stat(self.cwd).st_mode)] if os.path.isdir(self.cwd) else []))
            return None
        e = row["e"]
        lines = spinner(term, "Считаю…", lambda: fs.info_lines(e))
        message(term, "Свойства", lines, "info")
        return None

    def act_mark(self, term: Term, row: Optional[Row]) -> Any:
        if row is None or row["e"] is None:
            return ("warn", "Эту строку отметить нельзя.")
        p = row["e"].path
        self.marks.symmetric_difference_update({p})
        return None

    def act_clip(self, mode: str):
        def fn(term: Term, row: Optional[Row]) -> Any:
            t, err = self.need_targets(row)
            if err:
                return err
            self.clip_mode, self.clip = mode, list(t)
            self.marks.clear()
            return ("ok", f"{'Скопировано' if mode == 'copy' else 'Вырезано'} в буфер: {len(t)}. Откройте нужную папку и нажмите V.")
        return fn

    def act_paste(self, term: Term, row: Optional[Row]) -> Any:
        if not self.clip:
            return ("warn", "Буфер пуст: сначала C (копировать) или X (вырезать).")
        done, errs = 0, []
        for src in self.clip:
            try:
                if self.clip_mode == "cut":
                    if os.path.dirname(src) == self.cwd:
                        continue
                    fs.move(src, self.cwd)
                else:
                    fs.copy(src, self.cwd)
                done += 1
            except fs.FsError as exc:
                errs.append(str(exc))
        if self.clip_mode == "cut":
            self.clip, self.clip_mode = [], ""
        if errs:
            message(term, "Не всё получилось", errs[:8], "warn")
        return ("ok" if done and not errs else "warn", f"Вставлено объектов: {done}." + (f" Ошибок: {len(errs)}." if errs else ""))

    def act_delete(self, term: Term, row: Optional[Row], forever: bool = False) -> Any:
        t, err = self.need_targets(row)
        if err:
            return err
        names = [os.path.basename(p) for p in t]
        shown = names[:8] + ([f"и ещё {len(names) - 8}"] if len(names) > 8 else [])
        lines = (["Удалить навсегда? Вернуть будет нельзя:"] if forever else ["Переместить в корзину? Потом можно вернуть (Ещё, Корзина):"]) + [""] + ["  " + n for n in shown]
        if not confirm(term, lines, "Удаление", danger=True, yes="Удалить" if forever else "В корзину"):
            return ("info", "Отменено.")
        done, errs = 0, []
        for p in t:
            try:
                fs.delete_forever(p) if forever else fs.to_trash(p)
                done += 1
            except fs.FsError as exc:
                errs.append(str(exc))
        self.marks.clear()
        if errs:
            message(term, "Не всё удалось", errs[:8], "warn")
        return ("ok" if not errs else "warn", f"{'Удалено' if forever else 'В корзине'}: {done}.")

    def act_rename(self, term: Term, row: Optional[Row]) -> Any:
        if row is None or row["e"] is None:
            return ("warn", "Сначала выберите файл или папку.")
        e = row["e"]
        new = prompt_text(term, "Переименовать", "Новое имя", default=e.name,
                          validator=lambda v: _verr(v))
        if not new or new == e.name:
            return ("info", "Отменено.")
        try:
            fs.rename(e.path, new)
        except fs.FsError as exc:
            return ("err", str(exc))
        return ("ok", f"Переименовано: {new}")

    def act_new(self, term: Term, row: Optional[Row]) -> Any:
        kind = menu(term, "Создать", [("d", "Папку", "новая пустая папка здесь"), ("f", "Пустой файл", "затем его можно открыть в редакторе (E)")], width=70)
        if not kind:
            return ("info", "Отменено.")
        name = prompt_text(term, "Создать папку" if kind == "d" else "Создать файл", "Имя", validator=lambda v: _verr(v))
        if not name:
            return ("info", "Отменено.")
        try:
            (fs.mkdir if kind == "d" else fs.touch)(self.cwd, name)
        except fs.FsError as exc:
            return ("err", str(exc))
        return ("ok", f"Создано: {name}")

    def act_edit(self, term: Term, row: Optional[Row]) -> Any:
        if row is None or row["e"] is None or row["e"].is_dir:
            return ("warn", "Выберите файл.")
        ed = os.environ.get("EDITOR") or next((x for x in ("nano", "vim", "vi") if shutil.which(x)), "")
        if not ed or not shutil.which(ed.split()[0]):
            message(term, "Редактор не найден", ["Для правки файлов нужен текстовый редактор.", "Поставьте его командой:  sudo apt install nano",
                                                  "или задайте свой в переменной EDITOR."], "warn")
            return None
        with term.suspended(wait=False):
            subprocess.call(ed.split() + [row["e"].path])
        return ("ok", "Редактор закрыт.")

    def extract(self, term: Term, row: Optional[Row]) -> Any:
        if row is None or row["e"] is None or not fs.is_archive(row["e"].name):
            return ("warn", "Выберите архив (zip, tar, tar.gz, tgz, tar.bz2, tar.xz).")
        e = row["e"]
        try:
            dst = spinner(term, "Распаковываю…", lambda: fs.extract(e.path, self.cwd))
        except fs.FsError as exc:
            return ("err", str(exc))
        return ("ok", f"Распаковано в «{os.path.basename(dst)}».")

    def act_archive(self, term: Term, row: Optional[Row]) -> Any:
        t, err = self.need_targets(row)
        if err:
            return err
        fmt = menu(term, "Создать архив", [("zip", "ZIP", "открывается везде, в том числе на Windows и телефоне"),
                                           ("tgz", "TAR.GZ", "стандарт для Linux")], width=70)
        if not fmt:
            return ("info", "Отменено.")
        default = os.path.basename(t[0]) if len(t) == 1 else "архив"
        name = prompt_text(term, "Имя архива", "Имя без расширения", default=default, validator=lambda v: _verr(v))
        if not name:
            return ("info", "Отменено.")
        try:
            dst = spinner(term, "Упаковываю…", lambda: fs.make_archive(t, self.cwd, name, fmt))
        except fs.FsError as exc:
            return ("err", str(exc))
        self.marks.clear()
        return ("ok", f"Создан архив «{os.path.basename(dst)}».")

    def act_perms(self, term: Term, row: Optional[Row]) -> Any:
        if row is None or row["e"] is None:
            return ("warn", "Сначала выберите файл или папку.")
        e = row["e"]
        items = [(p[0], p[1], p[2]) for p in fs.PRESETS]
        if shutil.which("stk"):
            items.append(("stk", "Подробно: права для отдельных людей", "откроется раздел прав n. VPS STK"))
        else:
            items.append(("none", "Подробно: права для отдельных людей", "нужна программа n. VPS STK: sudo nsuite install stk"))
        c = menu(term, f"Права: {e.name}", items, subtitle=[f"Сейчас: {fs.fmt_mode(e.mode)} ({e.mode & 0o7777:04o})"], width=96,
                 disabled=["none"])
        if not c:
            return ("info", "Отменено.")
        if c == "stk":
            with term.suspended(wait=False):
                subprocess.call(["stk", "perms", e.path])
            return ("info", "Вернулись из раздела прав.")
        rec = False
        if e.is_dir:
            rec = confirm(term, ["Применить и ко всему содержимому папки?", "Файлы получат режим для файлов, папки: для папок."],
                          "Вложенные файлы", yes="Да, ко всему", no="Только к папке")
        if not confirm(term, [f"Объект: {e.path}", f"Режим: {next(p[1] for p in fs.PRESETS if p[0] == c)}" + (" (рекурсивно)" if rec else "")],
                       "Изменить права", yes="Применить"):
            return ("info", "Отменено.")
        try:
            n = fs.apply_preset(e.path, c, rec)
        except fs.FsError as exc:
            return ("err", str(exc))
        return ("ok", f"Права изменены у объектов: {n}.")

    def act_goto(self, term: Term, row: Optional[Row]) -> Any:
        v = prompt_text(term, "Перейти", "Путь к папке", default=self.cwd, validator=lambda p: None if os.path.isdir(os.path.expanduser(p)) else "Такой папки нет.")
        if not v:
            return ("info", "Отменено.")
        return self.go(v)

    def act_hidden(self, term: Term, row: Optional[Row]) -> Any:
        self.hidden = not self.hidden
        return ("info", "Скрытые файлы показаны." if self.hidden else "Скрытые файлы скрыты.")

    def act_sort(self, term: Term, row: Optional[Row]) -> Any:
        items = [(k, v, "сейчас" if k == self.sort else "") for k, v in fs.SORTS.items()]
        items.append(("rev", "Обратный порядок", "включён" if self.reverse else "выключен"))
        c = menu(term, "Сортировка", items, width=70)
        if not c:
            return ("info", "Отменено.")
        if c == "rev":
            self.reverse = not self.reverse
        else:
            self.sort = c
        return ("info", f"Сортировка: {fs.SORTS[self.sort]}{', в обратном порядке' if self.reverse else ''}.")

    def act_markall(self, term: Term, row: Optional[Row]) -> Any:
        if self.marks:
            self.marks.clear()
            return ("info", "Отметки сняты.")
        self.marks = {r["e"].path for r in self.load() if r["e"] is not None}
        return ("info", f"Отмечено: {len(self.marks)}.")

    def act_trash(self, term: Term, row: Optional[Row]) -> Any:
        def load() -> List[Row]:
            return [{"id": str(d["stored"]), "name": os.path.basename(str(d["orig"])), "orig": str(d["orig"]),
                     "when": fs.fmt_time(float(d.get("ts", 0))), "d": d} for d in reversed(fs.trash_list())]

        def restore(t: Term, r: Optional[Row]) -> Any:
            try:
                dst = fs.restore(r["d"])
            except fs.FsError as exc:
                return ("err", str(exc))
            return ("ok", f"Возвращено: {dst}")

        def forever(t: Term, r: Optional[Row]) -> Any:
            if not confirm(t, [f"Удалить «{r['name']}» навсегда?"], "Из корзины", danger=True, yes="Удалить"):
                return ("info", "Отменено.")
            try:
                fs.delete_forever(str(r["id"]), skip_check=True)
                fs._trash_save([d for d in fs.trash_list() if d.get("stored") != r["id"]])
            except fs.FsError as exc:
                return ("err", str(exc))
            return ("ok", "Удалено навсегда.")

        def empty(t: Term, r: Optional[Row]) -> Any:
            if not fs.trash_list():
                return ("info", "Корзина пуста.")
            if not confirm(t, ["Удалить всё из корзины навсегда?"], "Очистить корзину", danger=True, yes="Очистить"):
                return ("info", "Отменено.")
            return ("ok", f"Удалено навсегда: {fs.empty_trash()}.")

        cols = [Col("Имя", "name", 22), Col("Откуда", "orig", 0, color=lambda r: C.dim), Col("Когда", "when", 12)]
        acts = [Act("r", "Вернуть", restore), Act("d", "Удалить навсегда", forever), Act("e", "Очистить всё", empty, needs_row=False)]
        list_view(term, "Корзина", cols, load, acts, empty="Корзина пуста.",
                  card=lambda r: (r["name"], f"{r['orig']} · {r['when']}", C.text))
        return None

    def act_more(self, term: Term, row: Optional[Row]) -> Any:
        items = [("g", "Перейти по пути", "ввести адрес папки (G)"), ("e", "Править в редакторе", "открыть файл в nano/vim (E)"),
                 ("z", "Создать архив", "упаковать выбранное в ZIP или TAR.GZ (Z)"), ("u", "Распаковать архив", "zip, tar, tar.gz (U)"),
                 ("p", "Права", "кто может читать и менять (P)"), ("a", "Отметить всё / снять", "для действий над группой (A)"),
                 ("s", "Сортировка", "по имени, размеру, дате (S)"), ("h", "Скрытые файлы", "показать или спрятать (H)"),
                 ("t", "Корзина", "вернуть удалённое (T)"), ("k", "Удалить навсегда", "минуя корзину"),
                 ("l", "Домой", "перейти в домашнюю папку (~)")]
        c = menu(term, "Ещё", items, width=90)
        if not c:
            return None
        return self.dispatch(term, row, c)

    def dispatch(self, term: Term, row: Optional[Row], key: str) -> Any:
        table = {"g": self.act_goto, "e": self.act_edit, "z": self.act_archive, "u": self.extract, "p": self.act_perms,
                 "a": self.act_markall, "s": self.act_sort, "h": self.act_hidden, "t": self.act_trash,
                 "k": lambda t, r: self.act_delete(t, r, forever=True), "l": lambda t, r: self.go("~")}
        return table[key](term, row)

    def help(self, term: Term, row: Optional[Row]) -> Any:
        pager(term, "Подсказка n.exp", [
            "Перемещение: стрелки или касание строки. Повторное касание или Enter открывает папку или файл.",
            "На уровень выше: строка «..», стрелка влево или Backspace.", "",
            "C копировать, X вырезать, V вставить в открытую папку.",
            "M (или пробел) отметить файл, чтобы действовать над несколькими сразу.",
            "D в корзину, R переименовать, N создать папку или файл, I свойства.",
            "O открывает остальное: поиск пути, архивы, права, сортировка, корзина.",
            "/ фильтр списка по имени, Esc или Q выход.", "",
            "Удалённое сначала попадает в корзину и его можно вернуть (O, затем Корзина).",
            "Для системных папок нужны права администратора: запустите  sudo nexp.",
        ])
        return None

    def actions(self) -> List[Act]:
        def enter(term: Term, row: Optional[Row]) -> Any:
            return self.open_row(term, row) if row else None

        def up(term: Term, row: Optional[Row]) -> Any:
            return self.go(os.path.dirname(self.cwd)) if os.path.dirname(self.cwd) != self.cwd else ("info", "Это корень.")

        def right(term: Term, row: Optional[Row]) -> Any:
            return self.open_row(term, row) if row and row["e"] is not None and row["e"].is_dir else None
        a = [Act("c", "Копировать", self.act_clip("copy")), Act("x", "Вырезать", self.act_clip("cut")),
             Act("v", "Вставить", self.act_paste, needs_row=False), Act("d", "В корзину", self.act_delete),
             Act("r", "Переименовать", self.act_rename), Act("n", "Создать", self.act_new, needs_row=False),
             Act("m", "Отметить", self.act_mark), Act("i", "Свойства", self.act_info),
             Act("o", "Ещё", self.act_more, needs_row=False), Act("?", "Помощь", self.help, needs_row=False, hint=False),
             Act(" ", "Отметить", self.act_mark, hint=False), Act("backspace", "Вверх", up, needs_row=False, hint=False),
             Act("left", "Вверх", up, needs_row=False, hint=False), Act("right", "Открыть", right, hint=False)]
        for k in "gezupasthkl":
            a.append(Act(k, k, (lambda kk: lambda t, r: self.dispatch(t, r, kk))(k), needs_row=False, hint=False))
        return a

    def run(self, term: Term) -> None:
        cols = [Col("Имя", self.label, 0, color=self.color), Col("Размер", self.size_of, 9, "r", color=lambda r: C.dim),
                Col("Права", lambda r: fs.fmt_mode(r["e"].mode) if r["e"] else "", 10, color=lambda r: C.dim),
                Col("Изменён", lambda r: fs.fmt_time(r["e"].mtime) if r["e"] else "", 12, color=lambda r: C.dim)]
        list_view(term, "Проводник", cols, self.load, self.actions(), empty="Папка пуста. N: создать файл или папку.",
                  info=self.info, on_enter=self.open_row, sel_hint="открыть", card=self.card)


def _verr(v: str) -> Optional[str]:
    try:
        fs.validate_name(v)
    except fs.FsError as exc:
        return str(exc)
    return None


def run(start: str) -> int:
    ui.configure("n.exp", __version__, "проводник")
    try:
        term = Term()
    except ui.NotInteractive:
        print(f"{PRODUCT} работает только в интерактивном терминале.")
        return 1
    ex = Explorer(start)
    with term:
        ex.run(term)
    return 0
