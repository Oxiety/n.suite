"""Разбор времени по-русски для напоминаний: «через 20 минут», «завтра в 9», «5.12 18:30», «каждый понедельник в 10».

parse_when(текст, сейчас) → Parsed(at, repeat, rest): когда сработать, правило повтора и остаток текста без времени.
Ничего не угадывает молча: если времени в тексте нет, at = None.
"""
from __future__ import annotations

import calendar
import datetime as dt
import re
from typing import Any, Dict, NamedTuple, Optional

WEEKDAYS = {"понедельник": 0, "пн": 0, "вторник": 1, "вт": 1, "среда": 2, "среду": 2, "ср": 2, "четверг": 3, "чт": 3,
            "пятница": 4, "пятницу": 4, "пт": 4, "суббота": 5, "субботу": 5, "сб": 5, "воскресенье": 6, "вс": 6}
WD_NAMES = ["понедельник", "вторник", "среду", "четверг", "пятницу", "субботу", "воскресенье"]
MONTHS = {"января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6, "июля": 7, "августа": 8,
          "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12}
DAYPARTS = {"утром": 9, "утра": 9, "днем": 13, "днём": 13, "вечером": 19, "вечера": 19, "ночью": 23}
_WD = "|".join(sorted(WEEKDAYS, key=len, reverse=True))
_MON = "|".join(MONTHS)


class Parsed(NamedTuple):
    at: Optional[dt.datetime]
    repeat: Optional[Dict[str, Any]]
    rest: str


def _cut(text: str, m: "re.Match[str]") -> str:
    return (text[:m.start()] + " " + text[m.end():])


def _clean(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip(" ,.;:-—")
    return re.sub(r"^(?:и|что|чтобы|про|о|об)\s+", "", text, flags=re.I) if len(text.split()) > 1 else text


def _time_of(text: str):
    """(час, минута, текст без времени) или None."""
    m = re.search(r"(?:\b(?:в|к|около)\s+)?\b([01]?\d|2[0-3])[:.]([0-5]\d)\b(?:\s*(утра|вечера|дня|ночи))?", text)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        if m.group(3) in ("вечера", "дня") and h < 12:
            h += 12
        return h, mi, _cut(text, m)
    m = re.search(r"\b(?:в|к)\s+([01]?\d|2[0-3])\b(?:\s*(?:час\w*|ч\b))?(?:\s*(утра|вечера|дня|ночи))?", text)
    if m:
        return int(m.group(1)), 0, _cut(text, m)
    return None


def _daypart(text: str):
    m = re.search(r"\b(утром|днем|днём|вечером|ночью)\b", text)
    return (DAYPARTS[m.group(1)], _cut(text, m)) if m else None


def _repeat_at(now: dt.datetime, rep: Dict[str, Any]) -> dt.datetime:
    return next_repeat(rep, now - dt.timedelta(seconds=1))


def next_repeat(rep: Dict[str, Any], after: dt.datetime) -> dt.datetime:
    """Ближайшее срабатывание строго после `after` по правилу повтора."""
    h, mi, kind = rep.get("h", 9), rep.get("m", 0), rep["kind"]
    day = after.replace(hour=h, minute=mi, second=0, microsecond=0)
    if kind == "daily":
        return day if day > after else day + dt.timedelta(days=1)
    if kind == "weekly":
        wd = rep.get("wd", 0)
        d = day + dt.timedelta(days=(wd - day.weekday()) % 7)
        return d if d > after else d + dt.timedelta(days=7)
    # monthly
    dom = rep.get("day", 1)
    y, mo = after.year, after.month
    for _ in range(14):
        last = calendar.monthrange(y, mo)[1]
        cand = after.replace(year=y, month=mo, day=min(dom, last), hour=h, minute=mi, second=0, microsecond=0)
        if cand > after:
            return cand
        mo += 1
        if mo > 12:
            y, mo = y + 1, 1
    return day + dt.timedelta(days=30)


def describe_repeat(rep: Dict[str, Any]) -> str:
    t = f"{rep.get('h', 9):02d}:{rep.get('m', 0):02d}"
    if rep["kind"] == "daily":
        return f"каждый день в {t}"
    if rep["kind"] == "weekly":
        return f"каждый(ую) {WD_NAMES[rep.get('wd', 0)]} в {t}"
    return f"каждый месяц, {rep.get('day', 1)}-го числа в {t}"


def parse_when(text: str, now: dt.datetime) -> Parsed:
    t = text.lower().replace("ё", "е")
    orig = text
    # — повторы —
    rep: Optional[Dict[str, Any]] = None
    m = re.search(r"\b(?:кажд\w+|ежедневно|еженедельно|ежемесячно)\s*(день|дн\w*|неделю|месяц|утро|вечер|ночь|" + _WD + r")?", t)
    if m:
        word = m.group(1) or ""
        full = m.group(0)
        if "ежемесячно" in full or word == "месяц":
            rep = {"kind": "monthly"}
        elif "еженедельно" in full or word == "неделю":
            rep = {"kind": "weekly", "wd": now.weekday()}
        elif word in WEEKDAYS:
            rep = {"kind": "weekly", "wd": WEEKDAYS[word]}
        else:
            rep = {"kind": "daily"}
            if word == "вечер":
                rep.update(h=19)
            elif word == "ночь":
                rep.update(h=23)
        t = _cut(t, m)
        tm = _time_of(t)
        if tm:
            rep["h"], rep["m"], t = tm[0], tm[1], tm[2]
        else:
            dp = _daypart(t)
            if dp:
                rep["h"], t = dp
        if rep["kind"] == "monthly":
            md = re.search(r"\b(\d{1,2})\s*(?:-?го)?\s*числа\b", t)
            rep["day"] = int(md.group(1)) if md else now.day
            if md:
                t = _cut(t, md)
        rep.setdefault("h", 9)
        rep.setdefault("m", 0)
        return Parsed(_repeat_at(now, rep), rep, _clean(_strip_like(orig, t)))
    # — через … —
    m = re.search(r"\bчерез\s+(?:(\d+)\s*)?(полчаса|минуту|минут\w*|мин\b|м\b|часа|час\w*|ч\b|дня|день|дн\w*|д\b|недел\w*|н\b)", t)
    if m:
        n = int(m.group(1)) if m.group(1) else 1
        unit = m.group(2)
        if unit == "полчаса":
            delta = dt.timedelta(minutes=30)
        elif unit.startswith(("мин", "м")):
            delta = dt.timedelta(minutes=n)
        elif unit.startswith(("час", "ч")):
            delta = dt.timedelta(hours=n)
        elif unit.startswith(("д", "дн")):
            delta = dt.timedelta(days=n)
        else:
            delta = dt.timedelta(weeks=n)
        t = _cut(t, m)
        return Parsed((now + delta).replace(second=0, microsecond=0), None, _clean(_strip_like(orig, t)))
    # — дата —
    day: Optional[dt.date] = None
    m = re.search(r"\b(сегодня|завтра|послезавтра)\b", t)
    if m:
        day = now.date() + dt.timedelta(days={"сегодня": 0, "завтра": 1, "послезавтра": 2}[m.group(1)])
        t = _cut(t, m)
    if day is None:
        m = re.search(r"\b(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?(?!\d)", t)
        if m and not re.match(r"\d{1,2}[:]\d{2}", m.group(0)):
            d_, mo_ = int(m.group(1)), int(m.group(2))
            y_ = now.year if not m.group(3) else (int(m.group(3)) + (2000 if int(m.group(3)) < 100 else 0))
            try:
                day = dt.date(y_, mo_, d_)
                if not m.group(3) and day < now.date():
                    day = dt.date(y_ + 1, mo_, d_)
                t = _cut(t, m)
            except ValueError:
                day = None
    if day is None:
        m = re.search(r"\b(\d{1,2})\s+(" + _MON + r")\b", t)
        if m:
            try:
                day = dt.date(now.year, MONTHS[m.group(2)], int(m.group(1)))
                if day < now.date():
                    day = day.replace(year=now.year + 1)
                t = _cut(t, m)
            except ValueError:
                day = None
    if day is None:
        m = re.search(r"\b(?:в|во|на)?\s*(" + _WD + r")\b", t)
        if m and m.group(1):
            wd = WEEKDAYS[m.group(1)]
            day = now.date() + dt.timedelta(days=(wd - now.weekday()) % 7 or 7)
            t = _cut(t, m)
    # — время —
    hm = None
    tm = _time_of(t)
    if tm:
        hm, t = (tm[0], tm[1]), tm[2]
    else:
        dp = _daypart(t)
        if dp:
            hm, t = (dp[0], 0), dp[1]
    if day is None and hm is None:
        return Parsed(None, None, _clean(orig))
    if hm is None:
        h, mi = 9, 0
        if day == now.date() and now.replace(hour=9, minute=0, second=0, microsecond=0) <= now:
            at = (now + dt.timedelta(hours=1)).replace(second=0, microsecond=0)
            return Parsed(at, None, _clean(_strip_like(orig, t)))
    else:
        h, mi = hm
    base = day or now.date()
    at = dt.datetime.combine(base, dt.time(h, mi), tzinfo=now.tzinfo)
    if day is None:
        if at <= now:
            # «в 5» без уточнения: ближайшее из H и H+12, иначе завтра
            alt = at + dt.timedelta(hours=12) if h < 12 else at
            at = alt if alt > now else at + dt.timedelta(days=1)
    elif at <= now and day == now.date():
        at = at + dt.timedelta(days=1)
    return Parsed(at, None, _clean(_strip_like(orig, t)))


def _strip_like(orig: str, cleaned_lower: str) -> str:
    """Остаток текста с исходным регистром: берём слова из orig, которые уцелели в cleaned_lower (по порядку)."""
    keep = cleaned_lower.split()
    out, i = [], 0
    for w in orig.split():
        wl = w.lower().replace("ё", "е")
        if i < len(keep) and wl.strip(",.;:!?") == keep[i].strip(",.;:!?"):
            out.append(w)
            i += 1
    return " ".join(out)


def human(at: dt.datetime, now: dt.datetime) -> str:
    """«сегодня в 19:00», «завтра в 9:00», «пт 5 дек, 18:30»."""
    d = (at.date() - now.date()).days
    t = at.strftime("%H:%M")
    if d == 0:
        return f"сегодня в {t}"
    if d == 1:
        return f"завтра в {t}"
    if d == 2:
        return f"послезавтра в {t}"
    names = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
    mons = ["", "янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]
    return f"{names[at.weekday()]} {at.day} {mons[at.month]}{'' if at.year == now.year else ' ' + str(at.year)}, {t}"
