"""Резервные копии: профили, создание, проверка, распаковка в «песочницу», очистка."""
from __future__ import annotations

import hashlib
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from . import core
from nui import term as ui
from .core import P, run
from nui.term import Act, C, Col, Term, confirm, list_view, message, pager, prompt_text, spinner, st, menu


def profiles() -> Dict[str, Dict[str, Any]]:
    return core.load_config().get("backup_profiles", {})


def _safe_name(s: str) -> str:
    return "".join(ch for ch in s if ch.isalnum() or ch in "-_")


def create(profile: str, log=lambda s: None) -> Tuple[bool, str]:
    """Создаёт архив профиля. Служба останавливается на время копирования и ВСЕГДА запускается обратно."""
    pr = profiles().get(profile)
    if not pr:
        return False, "Профиль не найден."
    missing = [p for p in pr["paths"] if not os.path.exists(P(p))]
    if missing:
        return False, "Не найдено: " + ", ".join(missing)
    dest = P(pr["dest"])
    os.makedirs(dest, exist_ok=True)
    os.chmod(dest, 0o700)
    stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
    archive = os.path.join(dest, f"{_safe_name(profile)}-{stamp}.tar.gz")
    service = pr.get("service")
    was_active = False
    if service:
        was_active = run(["systemctl", "is-active", service], timeout=10).out.strip() == "active"
    err = ""
    try:
        if was_active:
            log(f"Останавливаю {service}…")
            r = run(["systemctl", "stop", service], timeout=90)
            if not r.ok:
                return False, f"Не удалось остановить {service}: {r.text}"
        log("Упаковываю файлы…")
        rel = [p.lstrip("/") for p in pr["paths"]]
        base = P("/") if core.ROOT else "/"
        r = run(["tar", "--warning=no-file-changed", "-czf", archive, "-C", base, *rel], timeout=3600)
        if not r.ok and r.rc != 1:
            err = r.text
    finally:
        if was_active:
            log(f"Запускаю {service} обратно…")
            r2 = run(["systemctl", "start", service], timeout=90)
            if not r2.ok:
                err += f"\nВНИМАНИЕ: не удалось запустить {service}: {r2.text}"
    if err.strip():
        if os.path.exists(archive):
            os.unlink(archive)
        return False, err.strip()
    os.chmod(archive, 0o600)
    sha = _sha256(archive)
    core.atomic_write(archive + ".sha256", f"{sha}  {os.path.basename(archive)}\n", 0o600)
    core.audit("backup " + profile, archive)
    prune(profile)
    return True, archive


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def prune(profile: str) -> int:
    pr = profiles().get(profile) or {}
    keep = int(pr.get("keep", 10))
    items = [b for b in list_archives() if b["profile"] == profile]
    removed = 0
    for b in items[keep:]:
        for p in (b["path"], b["path"] + ".sha256"):
            try:
                os.unlink(p)
            except OSError:
                pass
        removed += 1
    return removed


def list_archives() -> List[Dict[str, Any]]:
    out = []
    seen = set()
    dests = {pn: P(pr["dest"]) for pn, pr in profiles().items()}
    for pn, d in dests.items():
        if d in seen or not os.path.isdir(d):
            continue
        seen.add(d)
        for fn in os.listdir(d):
            if not fn.endswith(".tar.gz"):
                continue
            p = os.path.join(d, fn)
            try:
                s = os.stat(p)
            except OSError:
                continue
            m = re.match(r"^(.*)-\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}\.tar\.gz$", fn)
            prof = m.group(1) if m else fn[:-7]
            out.append({"id": p, "name": fn, "path": p, "profile": prof, "size": s.st_size, "mtime": s.st_mtime,
                        "has_sha": os.path.exists(p + ".sha256")})
    out.sort(key=lambda b: b["mtime"], reverse=True)
    return out


def verify(path: str) -> Tuple[bool, str]:
    shp = path + ".sha256"
    if os.path.exists(shp):
        want = core.read_text(shp).split()[0]
        got = _sha256(path)
        if want != got:
            return False, "Контрольная сумма НЕ совпадает — архив повреждён."
    r = run(["tar", "-tzf", path], timeout=1800)
    if not r.ok:
        return False, "Архив не читается: " + r.text[:300]
    n = len(r.out.splitlines())
    return True, f"Архив цел: {n} объектов" + (", контрольная сумма совпала." if os.path.exists(shp) else " (контрольной суммы нет).")


def extract_staging(path: str) -> Tuple[bool, str]:
    """Распаковка в отдельный каталог — рабочие данные НЕ затираются."""
    base = P(os.path.join(core.load_config()["shared_dir"], "restore"))
    dest = os.path.join(base, os.path.basename(path)[:-7] + "-" + time.strftime("%H%M%S"))
    os.makedirs(dest, mode=0o700, exist_ok=True)
    r = run(["tar", "-xzf", path, "-C", dest, "--no-same-owner"], timeout=3600)
    if not r.ok:
        return False, r.text
    core.audit("restore-staging", dest)
    return True, dest


def run_view(term: Term) -> None:
    def load() -> List[Dict[str, Any]]:
        return list_archives()

    def new(term: Term, row):
        pr = profiles()
        if not pr:
            return ("warn", "Нет профилей резервного копирования. Добавьте: клавиша A.")
        items = [(k, v.get("title", k), ", ".join(v["paths"])) for k, v in pr.items()]
        key = menu(term, "Для чего делаем копию?", items, width=100, keys=False) if len(items) > 1 else items[0][0]
        if key is None:
            return None
        p = pr[key]
        lines = ["В архив войдут:"] + [f"  • {x}" for x in p["paths"]] + ["", f"Куда: {p['dest']}"]
        if p.get("service"):
            lines += ["", st(f"Служба {p['service']} будет кратковременно остановлена для согласованной копии БД.", C.warn)]
        if not confirm(term, lines, "Создать резервную копию", yes="Создать", no="Отмена", default_yes=True):
            return ("info", "Отменено.")
        ok, msg = spinner(term, "Делаю резервную копию…", lambda: create(key))
        if not ok:
            message(term, "Копия не создана", msg.splitlines()[:12], "err")
            return ("err", "Копия не создана.")
        return ("ok", f"Готово: {os.path.basename(msg)}")

    def ver(term: Term, row):
        ok, msg = spinner(term, "Проверяю архив…", lambda: verify(row["path"]))
        return ("ok" if ok else "err", msg)

    def ext(term: Term, row):
        if not confirm(term, ["Распаковать архив в отдельный каталог для просмотра?",
                              "Рабочие файлы не изменятся — восстановление делай осознанно, вручную."],
                       "Распаковка", yes="Распаковать", no="Отмена", default_yes=True):
            return None
        ok, msg = spinner(term, "Распаковываю…", lambda: extract_staging(row["path"]))
        if ok:
            message(term, "Готово", ["Содержимое распаковано сюда:", "", st(msg, C.acc, bold=True), "",
                                     "Проверьте файлы и скопируйте нужное на место вручную."], "ok")
            return ("ok", "Распаковано.")
        return ("err", msg[:100])

    def delete(term: Term, row):
        if not confirm(term, [f"Удалить архив {row['name']}?", "Это нельзя отменить."], "Удаление", danger=True, yes="Удалить", no="Отмена"):
            return None
        for p in (row["path"], row["path"] + ".sha256"):
            try:
                os.unlink(p)
            except OSError:
                pass
        core.audit("delete backup", row["path"])
        return ("ok", "Архив удалён.")

    def add_profile(term: Term, row):
        name = prompt_text(term, "Новый профиль", "Короткое имя профиля (латиницей)", "",
                           lambda v: None if v.replace("-", "").replace("_", "").isalnum() and v.isascii() else "Только латиница, цифры, - и _")
        if not name:
            return None
        paths = prompt_text(term, "Новый профиль", "Что копировать — пути через пробел (абсолютные)", "",
                            lambda v: None if all(p.startswith("/") and p not in ("/",) for p in v.split()) else "Нужны абсолютные пути, не «/».")
        if not paths:
            return None
        svc = prompt_text(term, "Новый профиль", "Служба, которую остановить на время копирования (пусто — не останавливать)",
                          "", allow_empty=True)
        if svc is None:
            return None
        cfg = core.load_config()
        cfg.setdefault("backup_profiles", {})[name] = {"title": name, "paths": paths.split(), "service": svc or None,
                                                      "dest": f"{cfg['shared_dir'].rstrip('/')}/backups/{name}", "keep": 10}
        core.save_config(cfg)
        core.audit("backup profile added", name)
        return ("ok", f"Профиль «{name}» добавлен в config.json.")

    def prune_all(term: Term, row):
        if not confirm(term, ["Удалить старые копии сверх лимита хранения (keep) для всех профилей?"], "Очистка", yes="Очистить", no="Отмена"):
            return None
        n = sum(prune(p) for p in profiles())
        return ("ok", f"Удалено архивов: {n}.")

    cols = [
        Col("Дата", lambda r: time.strftime("%d.%m.%Y %H:%M", time.localtime(r["mtime"])), 17),
        Col("Профиль", "profile", 16, color=lambda r: C.acc),
        Col("Размер", lambda r: core.human_size(r["size"]), 11, "r"),
        Col("Сумма", lambda r: "✓ sha256" if r["has_sha"] else "—", 10, color=lambda r: C.ok if r["has_sha"] else C.dim),
        Col("Файл", "name", 0, color=lambda r: C.dim),
    ]
    acts = [Act("n", "Создать копию", new, needs_row=False), Act("v", "Проверить", ver),
            Act("x", "Распаковать", ext), Act("d", "Удалить", delete), Act("a", "Профиль", add_profile, needs_row=False),
            Act("p", "Очистка", prune_all, needs_row=False)]
    def card(r):
        return (f"{r['profile']}  {time.strftime('%d.%m %H:%M', time.localtime(r['mtime']))}",
                f"{core.human_size(r['size'])}" + (" · sha256 ✓" if r["has_sha"] else ""), C.acc)

    list_view(term, "Резервные копии", cols, load, acts, on_enter=ver, sel_hint="проверить",
              empty="Копий пока нет. Нажмите N, чтобы создать первую.", card=card)
