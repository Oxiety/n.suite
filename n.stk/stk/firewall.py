"""Файрвол (ufw): правила, включение/выключение. Защита SSH от самоблокировки.

Важно: Security Groups Yandex Cloud работают отдельно и выше ufw — оба слоя должны пропускать порт.
Docker публикует порты в обход ufw (через собственные правила iptables).
"""
from __future__ import annotations

import ipaddress
import re
from typing import Any, Dict, List, Optional, Tuple

from . import core
from nui import term as ui
from .core import run
from nui.term import Act, C, Col, G, Term, confirm, list_view, menu, message, pager, prompt_text, spinner, st

RULE_RE = re.compile(r"^\[\s*(\d+)\]\s+(.+?)\s{2,}(ALLOW|DENY|REJECT|LIMIT)(?:\s+(IN|OUT|FWD))?\s{2,}(.+?)\s*$")
ACTIONS = {"ALLOW": "разрешить", "DENY": "блокировать", "REJECT": "отклонить", "LIMIT": "ограничить"}


def available() -> bool:
    return core.have("ufw")


def status() -> Dict[str, Any]:
    """{'active': bool|None, 'default': str, 'rules': [...]}"""
    r = run(["ufw", "status", "numbered"], timeout=15)
    out = r.out
    active = None
    if "Status: active" in out:
        active = True
    elif "Status: inactive" in out:
        active = False
    rules: List[Dict[str, Any]] = []
    for ln in out.splitlines():
        m = RULE_RE.match(ln)
        if not m:
            continue
        num, to, action, direction, frm = m.groups()
        v6 = "(v6)" in to or "(v6)" in frm
        to_c = to.replace("(v6)", "").strip()
        frm_c = frm.replace("(v6)", "").strip()
        rules.append({"id": f"{num}", "num": int(num), "to": to_c, "action": action, "dir": direction or "IN",
                      "from": frm_c, "v6": v6, "port": _port_of(to_c)})
    v = run(["ufw", "status", "verbose"], timeout=15).out
    m = re.search(r"^Default:\s*(.+)$", v, re.M)
    return {"active": active, "default": m.group(1).strip() if m else "", "rules": rules, "error": r.err.strip() if not r.ok else ""}


def _port_of(to: str) -> Optional[int]:
    m = re.match(r"^(\d+)(?:/(tcp|udp))?$", to)
    return int(m.group(1)) if m else None


def ssh_ports() -> List[int]:
    from .nginx import engine as E
    ports = sorted({l.port for l in E.listeners() if l.process == "sshd" and l.proto.startswith("tcp")})
    return ports or [22]


def rule_allows_port(rules: List[Dict[str, Any]], port: int) -> bool:
    for r in rules:
        if r["action"] in ("ALLOW", "LIMIT") and r["dir"] == "IN":
            if r["port"] == port:
                return True
            m = re.match(r"^(\d+):(\d+)", r["to"])
            if m and int(m.group(1)) <= port <= int(m.group(2)):
                return True
            if r["to"] == "Anywhere":
                return True
    return False


def port_allowed(port: int) -> Optional[bool]:
    """None — ufw не установлен/выключен (ограничений нет); иначе открыт ли порт."""
    if not available():
        return None
    st_ = status()
    if not st_["active"]:
        return None
    return rule_allows_port(st_["rules"], port)


def validate_port(v: str) -> Optional[str]:
    if re.match(r"^\d{1,5}$", v) and 1 <= int(v) <= 65535:
        return None
    m = re.match(r"^(\d{1,5}):(\d{1,5})$", v)
    if m and 1 <= int(m.group(1)) < int(m.group(2)) <= 65535:
        return None
    return "Порт — число 1–65535 или диапазон вида 6000:6010."


def validate_source(v: str) -> Optional[str]:
    if not v or v.lower() in ("any", "anywhere", "все"):
        return None
    try:
        ipaddress.ip_network(v, strict=False)
        return None
    except ValueError:
        return "Нужен IP или сеть: 203.0.113.5 или 203.0.113.0/24 (пусто — откуда угодно)."


def build_rule_cmd(action: str, port: str, proto: str, source: str) -> List[str]:
    """ufw allow|deny|limit ... — без shell, значения уже провалидированы."""
    cmd = ["ufw", action]
    src = "" if (not source or source.lower() in ("any", "anywhere", "все")) else source
    if src:
        cmd += ["from", src, "to", "any", "port", port]
        if proto != "any":
            cmd += ["proto", proto]
    else:
        cmd.append(port if proto == "any" else f"{port}/{proto}")
    return cmd


def add_rule(action: str, port: str, proto: str, source: str) -> core.Result:
    if action == "deny" and not source and proto in ("any", "tcp") and port.isdigit() and int(port) in ssh_ports():
        return core.Result(1, "", "Блокировка порта SSH запрещена защитой STK — вы потеряете доступ к серверу.")
    r = run(build_rule_cmd(action, port, proto, source), timeout=30)
    core.audit("ufw " + " ".join(build_rule_cmd(action, port, proto, source)[1:]), "ok" if r.ok else r.text)
    return r


def delete_rule(rule: Dict[str, Any]) -> core.Result:
    if rule["from"] in ("Anywhere",) and rule["dir"] == "IN" and rule["action"] in ACTIONS and rule["to"] != "Anywhere":
        # правило без источника — удаляем по описанию: уходят сразу IPv4 и IPv6
        r = run(["ufw", "--force", "delete", rule["action"].lower(), rule["to"]], timeout=30)
        if r.ok:
            core.audit("ufw delete", f"{rule['action']} {rule['to']}")
            return r
    r = run(["ufw", "--force", "delete", str(rule["num"])], timeout=30)
    core.audit("ufw delete #" + str(rule["num"]), f"{rule['to']} {rule['action']} from {rule['from']}")
    return r


def set_enabled(on: bool) -> core.Result:
    r = run(["ufw", "--force", "enable"] if on else ["ufw", "disable"], timeout=60)
    core.audit("ufw " + ("enable" if on else "disable"), "ok" if r.ok else r.text)
    return r


# ───────────────────────── интерфейс ─────────────────────────

def _label_to(r: Dict[str, Any]) -> str:
    to = r["to"]
    return {"Anywhere": "любой порт"}.get(to, to)


def run_view(term: Term) -> None:
    if not available():
        message(term, "ufw не установлен", [
            "Файрвол ufw не установлен на этом сервере.", "",
            st("Установка (одна команда):", C.text, bold=True), "  sudo apt install ufw", "",
            "Он ставится выключенным — ничего не заблокируется, пока вы сам не включите его здесь."], "warn")
        return
    ssh = ssh_ports()

    def load() -> List[Dict[str, Any]]:
        stt = status()
        rows = []
        for r in stt["rules"]:
            r = dict(r)
            r["ssh"] = r["port"] in ssh and r["action"] in ("ALLOW", "LIMIT")
            rows.append(r)
        return rows

    def info() -> List[str]:
        stt = status()
        a = stt["active"]
        badge = (st(f" {G['dot']} ВКЛЮЧЁН ", C.black, C.ok, bold=True) if a else
                 st(f" {G['ring']} ВЫКЛЮЧЕН ", C.black, C.warn, bold=True) if a is False else st(" ? ", C.black, C.dim))
        line = " " + st("ufw", C.acc, bold=True) + " " + badge
        if stt["default"] and not ui.is_compact():
            line += "   " + st(stt["default"], C.dim)
        line += "   " + st(f"SSH-порт: {', '.join(map(str, ssh))}", C.dim)
        return [line, ""]

    def wizard_add(term: Term, row):
        act = menu(term, "Что сделать с портом?", [
            ("allow", "Разрешить", "открыть порт (например 80, 443, 8080)"),
            ("deny", "Заблокировать", "закрыть порт"),
            ("limit", "Разрешить с лимитом", "защита от перебора: до 6 попыток/30 с (для SSH)")], width=84, keys=False)
        if act is None:
            return None
        port = prompt_text(term, "Правило файрвола", "Порт (например 8080) или диапазон 6000:6010", "", validate_port,
                           hint="Порт уже занятого приложения можно посмотреть в разделе «Порты».")
        if not port:
            return None
        proto = menu(term, "Протокол", [("tcp", "TCP", "сайты, SSH, почти всё"), ("udp", "UDP", "игры, DNS, VPN"),
                                        ("any", "Оба", "TCP и UDP")], width=70, keys=False)
        if proto is None:
            return None
        if ":" in port and proto == "any":
            message(term, "Нужен протокол", ["Для диапазона портов укажите TCP или UDP."], "warn")
            return None
        src = prompt_text(term, "Правило файрвола", "Откуда разрешено? IP/сеть (пусто — откуда угодно)", "",
                          validate_source, allow_empty=True,
                          hint="Для порта админки лучше указать свой IP: 203.0.113.5")
        if src is None:
            return None
        spec = " ".join(build_rule_cmd(act, port, proto, src)[1:])
        if not confirm(term, [f"Добавить правило:  ufw {spec}", "",
                              st("Напоминание: Security Group в Yandex Cloud тоже должна пропускать этот порт.", C.dim)],
                       "Подтверждение", yes="Добавить", no="Отмена", default_yes=True):
            return ("info", "Отменено.")
        r = spinner(term, "Добавляю правило…", lambda: add_rule(act, port, proto, src))
        if not r.ok:
            message(term, "Не получилось", r.text.splitlines()[:8], "err")
            return ("err", "Правило не добавлено.")
        return ("ok", "Правило добавлено.")

    def delete(term: Term, row):
        if row["ssh"]:
            if not confirm(term, [st("Это правило пускает вас по SSH!", C.bad, bold=True),
                                  "Если удалить его при включённом файрволе, вы потеряете доступ к серверу."],
                           "Опасно", danger=True, yes="Всё равно удалить", no="Отмена"):
                return ("info", "Отменено.")
            typed = prompt_text(term, "Подтверждение", "Для подтверждения введите слово SSH", "",
                                lambda v: None if v == "SSH" else "Введите ровно SSH.", allow_empty=True)
            if typed != "SSH":
                return ("info", "Отменено.")
        elif not confirm(term, [f"Удалить правило «{row['action'].lower()} {row['to']}» (от: {row['from']})?"],
                         "Удаление", danger=True, yes="Удалить", no="Отмена"):
            return ("info", "Отменено.")
        r = spinner(term, "Удаляю…", lambda: delete_rule(row))
        if not r.ok:
            message(term, "Не получилось", r.text.splitlines()[:8], "err")
            return ("err", "Не удалось удалить.")
        return ("ok", "Правило удалено.")

    def toggle(term: Term, row):
        stt = status()
        if stt["active"]:
            if not confirm(term, ["Выключить файрвол?", "Правила сохранятся, но защита перестанет работать."],
                           "Выключение", danger=True, yes="Выключить", no="Отмена"):
                return ("info", "Отменено.")
            r = spinner(term, "Выключаю…", lambda: set_enabled(False))
            return ("ok", "Файрвол выключен.") if r.ok else ("err", r.text[:80])
        # включение: SSH обязан быть разрешён
        missing = [p for p in ssh if not rule_allows_port(stt["rules"], p)]
        if missing:
            if not confirm(term, [st(f"SSH (порт {', '.join(map(str, missing))}) пока не разрешён в правилах!", C.warn, bold=True),
                                  "Если включить файрвол сейчас, вы потеряете доступ к серверу.", "",
                                  "Разрешить SSH и сразу включить файрвол?"],
                           "Защита от блокировки", yes="Да, разрешить SSH и включить", no="Отмена", default_yes=True):
                return ("info", "Отменено — файрвол не включён.")
            for p in missing:
                r = add_rule("allow", str(p), "tcp", "")
                if not r.ok:
                    message(term, "Не получилось", r.text.splitlines()[:8], "err")
                    return ("err", "SSH не разрешён — файрвол не включён.")
        elif not confirm(term, ["Включить файрвол?", f"SSH-порт {', '.join(map(str, ssh))} разрешён — доступ сохранится.", "",
                                st("Помните: порты сайтов (80/443 и др.) тоже должны быть разрешены.", C.dim)],
                         "Включение", yes="Включить", no="Отмена", default_yes=True):
            return ("info", "Отменено.")
        r = spinner(term, "Включаю…", lambda: set_enabled(True))
        if not r.ok:
            message(term, "Не получилось", r.text.splitlines()[:8], "err")
            return ("err", "Файрвол не включён.")
        return ("ok", "Файрвол включён.")

    def quick(term: Term, row):
        items = [("80", "Веб: HTTP 80", "для сайтов по HTTP"), ("443", "Веб: HTTPS 443", "для сайтов по HTTPS"),
                 ("ssh", "SSH", "доступ к серверу (уже учтён защитой)")]
        k = menu(term, "Быстро открыть порт", items, width=76, keys=False)
        if k is None:
            return None
        ports = [str(p) for p in ssh] if k == "ssh" else [k]
        for p in ports:
            r = add_rule("allow", p, "tcp", "")
            if not r.ok:
                message(term, "Не получилось", r.text.splitlines()[:8], "err")
                return ("err", "Не удалось.")
        return ("ok", f"Порт {', '.join(ports)}/tcp открыт.")

    def raw(term: Term, row):
        r = run(["ufw", "status", "verbose"], timeout=15)
        pager(term, "ufw status verbose", (r.out or r.err).splitlines())

    cols = [
        Col("№", "num", 4, "r", color=lambda r: C.dim),
        Col("Действие", lambda r: ACTIONS.get(r["action"], r["action"]), 13,
            color=lambda r: C.ok if r["action"] in ("ALLOW", "LIMIT") else C.bad),
        Col("Порт / служба", _label_to, 20, color=lambda r: C.acc),
        Col("Откуда", lambda r: "откуда угодно" if r["from"] == "Anywhere" else r["from"], 0),
        Col("IP", lambda r: "v6" if r["v6"] else "v4", 4, color=lambda r: C.dim),
        Col("", lambda r: "SSH" if r["ssh"] else "", 4, color=lambda r: C.warn),
    ]

    def card(r):
        t1 = f"{ACTIONS.get(r['action'], r['action'])} {_label_to(r)}" + ("  [SSH]" if r["ssh"] else "")
        return t1, f"откуда: {'угодно' if r['from'] == 'Anywhere' else r['from']} · {'IPv6' if r['v6'] else 'IPv4'}", \
            (C.ok if r["action"] in ("ALLOW", "LIMIT") else C.bad)

    acts = [Act("n", "Правило", wizard_add, needs_row=False), Act("o", "Открыть порт", quick, needs_row=False),
            Act("d", "Удалить", delete), Act("e", "Вкл/Выкл", toggle, needs_row=False),
            Act("i", "Подробно", raw, needs_row=False, hint=False)]
    list_view(term, "Файрвол", cols, load, acts, info=info, refresh=6.0, card=card,
              empty="Правил пока нет. N — своё правило, O — быстро открыть 80/443.")


def plain() -> int:
    if not available():
        print("ufw не установлен: sudo apt install ufw")
        return 1
    stt = status()
    print("Файрвол:", {True: "ВКЛЮЧЁН", False: "ВЫКЛЮЧЕН"}.get(stt["active"], "неизвестно"), "|", stt["default"])
    for r in stt["rules"]:
        print(f"{r['num']:>3}  {r['action']:<7}{r['to']:<20}от {r['from']}{' (v6)' if r['v6'] else ''}")
    print(f"\nSSH-порт: {', '.join(map(str, ssh_ports()))}")
    return 0
