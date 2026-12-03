"""Обслуживание: проверка здоровья сервера, очистка диска, резервные копии, сертификаты, заметки. Всё простым языком."""
from __future__ import annotations

import glob
import os
import re
import shlex
import shutil
import time
from typing import Any, Dict, List

from . import config, shell, sysinfo
from .util import ApiError, need, opt, run

BACKUP_NAME = re.compile(r"^[\w.\-]{1,80}\.tar\.gz$")


def backup_dir() -> str:
    return config.R("/var/backups/n-panel")


def _size(path: str) -> int:
    total = 0
    if os.path.isfile(path):
        try:
            return os.path.getsize(path)
        except OSError:
            return 0
    for root, _d, names in os.walk(path):
        for n in names:
            try:
                total += os.lstat(os.path.join(root, n)).st_size
            except OSError:
                pass
    return total


# ── здоровье ────────────────────────────────────────────────────────────────

def _cert_days(path: str):
    rc, out, _ = run(["openssl", "x509", "-enddate", "-noout", "-in", path], 10)
    if rc or "=" not in out:
        return None
    try:
        t = time.mktime(time.strptime(out.split("=", 1)[1].strip(), "%b %d %H:%M:%S %Y %Z"))
    except ValueError:
        return None
    return int((t - time.time()) // 86400)


def health(q: dict) -> Dict[str, Any]:
    items: List[Dict[str, str]] = []

    def add(level: str, title: str, text: str, app: str = "") -> None:
        items.append({"level": level, "title": title, "text": text, "app": app})

    for d in sysinfo.disks():
        if d["fs"] in ("iso9660", "squashfs") or d["total"] < 1 << 28:
            continue
        pct = d["used"] * 100 // d["total"]
        free_gb = d["free"] / (1 << 30)
        if pct >= 95:
            add("bad", f"Диск {d['mount']} почти полон", f"Занято {pct}%, свободно {free_gb:.1f} ГБ. Сервис может встать. Освободите место.", "care:clean")
        elif pct >= 85:
            add("warn", f"Диск {d['mount']} заполняется", f"Занято {pct}%. Пора почистить лишнее.", "care:clean")
        else:
            add("ok", f"Диск {d['mount']}", f"Занято {pct}%, свободно {free_gb:.1f} ГБ.")
    m = sysinfo.mem_summary()
    mp = int(m["used"] * 100 // m["total"]) if m.get("total") else 0
    if mp >= 92:
        add("bad", "Память почти закончилась", f"Занято {mp}%. Посмотрите в «Диспетчере задач», какая программа жрёт память.", "tasks")
    elif mp >= 80:
        add("warn", "Памяти остаётся мало", f"Занято {mp}%.", "tasks")
    else:
        add("ok", "Память", f"Занято {mp}%.")
    la = os.getloadavg()[0] if hasattr(os, "getloadavg") else 0
    cores = os.cpu_count() or 1
    if la > cores * 2:
        add("bad", "Процессор перегружен", f"Нагрузка {la:.1f} при {cores} ядрах.", "tasks")
    elif la > cores:
        add("warn", "Процессор занят", f"Нагрузка {la:.1f} при {cores} ядрах.", "tasks")
    else:
        add("ok", "Процессор", f"Нагрузка {la:.1f} при {cores} ядрах.")
    rc, out, _ = run(["systemctl", "--failed", "--no-legend", "--plain"], 10)
    failed = [ln.split()[0] for ln in out.splitlines() if ln.strip()] if rc == 0 else []
    if failed:
        add("bad", "Есть упавшие службы", ", ".join(failed[:5]) + (" и другие" if len(failed) > 5 else "") + ". Откройте «Службы» и перезапустите.", "services")
    elif rc == 0:
        add("ok", "Службы", "Упавших служб нет.")
    if os.path.exists("/var/run/reboot-required"):
        add("warn", "Нужна перезагрузка", "После обновлений система просит перезагрузку. Сделайте её в удобное время.", "settings")
    rc, out, _ = run(["ufw", "status"], 10)
    if rc == 127:
        add("warn", "Файрвол не установлен", "Без файрвола открыты все порты программ. Установите ufw в «Сеть и безопасность».", "net")
    elif "inactive" in out.lower() or "неактив" in out.lower():
        add("warn", "Файрвол выключен", "Включите его в «Сеть и безопасность», только не забудьте разрешить SSH и порт панели.", "net")
    elif rc == 0:
        add("ok", "Файрвол", "Включён.")
    try:
        cfg = open(config.R("/etc/ssh/sshd_config"), encoding="utf-8", errors="replace").read()
        if re.search(r"^\s*PasswordAuthentication\s+yes", cfg, re.M | re.I):
            add("warn", "SSH пускает по паролю", "Пароли перебирают ботами. Надёжнее входить по ключу и отключить пароль.")
    except OSError:
        pass
    for c in certs({})["certs"]:
        d = c["days"]
        if d is not None and d < 0:
            add("bad", f"Сертификат {c['name']} просрочен", "Сайт или панель покажут предупреждение в браузере.", "care:certs")
        elif d is not None and d < 14:
            add("warn", f"Сертификат {c['name']} скоро истекает", f"Осталось {d} дн.", "care:certs")
    if not glob.glob(os.path.join(backup_dir(), "*.tar.gz")):
        add("warn", "Резервных копий нет", "Сделайте копию важных папок на вкладке «Бэкапы».", "care:backup")
    return {"items": items, "bad": sum(i["level"] == "bad" for i in items), "warn": sum(i["level"] == "warn" for i in items)}


# ── очистка ─────────────────────────────────────────────────────────────────

def _rotated_logs() -> List[str]:
    out = []
    for pat in ("*.gz", "*.[0-9]", "*.old", "*.[0-9].gz"):
        out += glob.glob(config.R("/var/log/" + pat)) + glob.glob(config.R("/var/log/*/" + pat))
    return sorted(set(out))


def _targets() -> Dict[str, Dict[str, Any]]:
    from . import files
    journal = config.R("/var/log/journal")
    return {
        "apt": {"title": "Кэш установщика пакетов", "text": "Скачанные установочные файлы. Безопасно, при надобности скачаются снова.",
                "size": _size(config.R("/var/cache/apt/archives"))},
        "journal": {"title": "Старые записи журнала системы", "text": "Оставим последние 100 МБ, остальное удалим.",
                    "size": max(0, _size(journal) - (100 << 20)) if os.path.isdir(journal) else 0},
        "logs": {"title": "Старые архивы логов", "text": "Сжатые копии журналов программ из /var/log (*.gz, *.1).",
                 "size": sum(_size(p) for p in _rotated_logs())},
        "trash": {"title": "Корзина панели", "text": "Файлы, удалённые через проводник. Вернуть будет нельзя.",
                  "size": _size(files._trash_dir()) if os.path.isdir(files._trash_dir()) else 0},
        "crash": {"title": "Отчёты о сбоях", "text": "Файлы в /var/crash.", "size": _size(config.R("/var/crash")) if os.path.isdir(config.R("/var/crash")) else 0},
    }


def clean_scan(q: dict) -> Dict[str, Any]:
    t = _targets()
    return {"items": [dict(id=k, **v) for k, v in t.items()], "total": sum(v["size"] for v in t.values())}


def clean_run(body: dict, ctx) -> Dict[str, Any]:
    from . import files
    ids = [i for i in (body.get("ids") or []) if isinstance(i, str)]
    before = sum(v["size"] for k, v in _targets().items() if k in ids)
    for i in ids:
        if i == "apt":
            run(["apt-get", "clean"], 120)
        elif i == "journal":
            run(["journalctl", "--vacuum-size=100M"], 120)
        elif i == "logs":
            for p in _rotated_logs():
                try:
                    os.remove(p)
                except OSError:
                    pass
        elif i == "trash":
            shutil.rmtree(files._trash_dir(), ignore_errors=True)
        elif i == "crash":
            for p in glob.glob(config.R("/var/crash/*")):
                try:
                    os.remove(p) if os.path.isfile(p) else shutil.rmtree(p, ignore_errors=True)
                except OSError:
                    pass
        else:
            raise ApiError("Неизвестный пункт очистки.")
    after = sum(v["size"] for k, v in _targets().items() if k in ids)
    ctx.audit("cleanup", ",".join(ids))
    return {"freed": max(0, before - after)}


# ── резервные копии ─────────────────────────────────────────────────────────

def backup_list(q: dict) -> Dict[str, Any]:
    rows = []
    for p in sorted(glob.glob(os.path.join(backup_dir(), "*.tar.gz")), reverse=True):
        try:
            st = os.stat(p)
        except OSError:
            continue
        rows.append({"name": os.path.basename(p), "path": p, "size": st.st_size, "time": int(st.st_mtime)})
    return {"dir": backup_dir(), "items": rows, "free": shutil.disk_usage(backup_dir() if os.path.isdir(backup_dir()) else "/").free}


def backup_create(body: dict, ctx) -> Dict[str, Any]:
    paths = [p for p in (body.get("paths") or []) if isinstance(p, str) and p.strip()]
    if not paths:
        raise ApiError("Укажите, что копировать.")
    for p in paths:
        if not p.startswith("/") or not os.path.exists(config.R(p)):
            raise ApiError(f"Не найдено: {p}", 404)
    label = re.sub(r"[^\w.\-]+", "-", opt(body, "label", "backup")).strip("-")[:40] or "backup"
    name = f"{label}-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"
    os.makedirs(backup_dir(), mode=0o700, exist_ok=True)
    rel = " ".join(shlex.quote(p.lstrip("/")) for p in paths)
    cmd = f"tar -czf {shlex.quote(os.path.join(backup_dir(), name))} -C {shlex.quote(config.R('/'))} {rel} && echo 'Готово: {name}'"
    job = shell.start(cmd, "/", "Резервная копия", timeout=3600)
    ctx.audit("backup-create", f"{name} {' '.join(paths)}")
    return {"id": job.id, "name": name}


def _bk(name: str) -> str:
    if not BACKUP_NAME.match(name):
        raise ApiError("Некорректное имя копии.")
    p = os.path.join(backup_dir(), name)
    if not os.path.isfile(p):
        raise ApiError("Копия не найдена.", 404)
    return p


def backup_delete(body: dict, ctx) -> Dict[str, Any]:
    os.remove(_bk(need(body, "name")))
    ctx.audit("backup-delete", body["name"])
    return {"ok": True}


def backup_restore(body: dict, ctx) -> Dict[str, Any]:
    p = _bk(need(body, "name"))
    dest = opt(body, "dest", "/")
    if not os.path.isdir(config.R(dest)):
        raise ApiError("Папка назначения не найдена.", 404)
    job = shell.start(f"tar -xzf {shlex.quote(p)} -C {shlex.quote(config.R(dest))} && echo 'Восстановлено в {dest}'", "/", "Восстановление", timeout=3600)
    ctx.audit("backup-restore", f"{body['name']} -> {dest}")
    return {"id": job.id}


def backup_peek(q: dict) -> Dict[str, Any]:
    rc, out, _ = run(["tar", "-tzf", _bk(need(q, "name"))], 30)
    names = out.splitlines()
    return {"count": len(names), "names": names[:200]}


# ── сертификаты ─────────────────────────────────────────────────────────────

def certs(q: dict) -> Dict[str, Any]:
    found = []
    for p in sorted(glob.glob(config.R("/etc/letsencrypt/live/*/fullchain.pem"))):
        found.append((os.path.basename(os.path.dirname(p)), p))
    own = os.path.join(config.etc_dir(), "tls", "cert.pem")
    if os.path.isfile(own):
        found.append(("панель n.panel (самоподписанный)", own))
    return {"certs": [{"name": n, "path": p, "days": _cert_days(p)} for n, p in found]}


# ── заметки ─────────────────────────────────────────────────────────────────

def _notes_path() -> str:
    return os.path.join(config.data_dir(), "notes.txt")


def notes_get(q: dict) -> Dict[str, Any]:
    try:
        return {"text": open(_notes_path(), encoding="utf-8").read()}
    except OSError:
        return {"text": ""}


def notes_save(body: dict, ctx) -> Dict[str, Any]:
    text = str(body.get("text", ""))
    if len(text) > 200_000:
        raise ApiError("Заметки слишком длинные.", 413)
    os.makedirs(config.data_dir(), mode=0o700, exist_ok=True)
    tmp = _notes_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, _notes_path())
    return {"ok": True}


GET = {"health": health, "clean": clean_scan, "backups": backup_list, "peek": backup_peek, "certs": certs, "notes": notes_get}
POST = {"clean": clean_run, "backup": backup_create, "backup_delete": backup_delete, "backup_restore": backup_restore, "notes": notes_save}
