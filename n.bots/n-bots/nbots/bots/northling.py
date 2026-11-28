"""Бот northling.space: заливка файлов в репозиторий через GitHub API, без админ-панели."""
from __future__ import annotations

import base64
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from ..bot import Bot
from ..tg import TgError, TgNetError, esc, kb

GH = os.environ.get("NBOTS_GITHUB_API", "https://api.github.com")
SAFE = re.compile(r"[^A-Za-z0-9._-]+")


class GhError(Exception):
    def __init__(self, code: int, msg: str) -> None:
        super().__init__(f"GitHub {code}: {msg}")
        self.code = code


class Northling(Bot):
    id = "northling"
    title = "northling.space"
    COMMANDS = [("whoami", "проверить токен и репозиторий"), ("ls", "файлы в папке загрузок или data"),
                ("folder", "папка для загрузок: /folder img/uploads"),
                ("get", "скачать JSON из data: /get name"), ("put", "заменить data-файл: ответь на JSON командой /put name"),
                ("id", "мой Telegram ID"), ("help", "справка")]

    def __init__(self, *a: Any, **k: Any) -> None:
        super().__init__(*a, **k)
        self.folder: Dict[int, str] = {}

    # — настройки —
    @property
    def repo(self) -> str:
        return str(self.cfg.opt("repo", "Oxiety/northling"))

    @property
    def branch(self) -> str:
        return str(self.cfg.opt("branch", "main"))

    @property
    def default_folder(self) -> str:
        return str(self.cfg.opt("upload_dir", "img/uploads")).strip("/")

    def current_folder(self, user: int) -> str:
        return self.folder.get(user, self.default_folder)

    # — GitHub —
    def gh(self, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Any:
        url = f"{GH}/repos/{self.repo}/{path.lstrip('/')}" if not path.startswith("/user") else GH + path
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": "Bearer " + str(self.cfg.opt("github_token", "")),
            "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "n.bots-northling/1.0", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            try:
                m = json.loads(e.read().decode()).get("message", "")
            except Exception:  # noqa: BLE001
                m = e.reason
            raise GhError(e.code, str(m))
        except (urllib.error.URLError, OSError) as e:
            raise GhError(0, str(e))

    def get_file(self, path: str) -> Optional[Dict[str, Any]]:
        try:
            return self.gh("GET", f"contents/{urllib.parse.quote(path)}?ref={self.branch}")
        except GhError as e:
            if e.code == 404:
                return None
            raise

    def put_file(self, path: str, content: bytes, message: str) -> Tuple[str, bool]:
        old = self.get_file(path)
        body: Dict[str, Any] = {"message": message, "branch": self.branch,
                                "content": base64.b64encode(content).decode()}
        if isinstance(old, dict) and old.get("sha"):
            body["sha"] = old["sha"]
        self.gh("PUT", f"contents/{urllib.parse.quote(path)}", body)
        return path, bool(old)

    # — команды —
    def cmd_whoami(self, msg: Dict[str, Any], args: str) -> None:
        chat = msg["chat"]["id"]
        try:
            me = self.gh("GET", "/user")
            repo = self.gh("GET", "")
            perm = (repo.get("permissions") or {})
            self.say(chat, f"✅ Токен принадлежит <b>{esc(me.get('login'))}</b>\nРепозиторий: <code>{esc(self.repo)}</code> "
                           f"· ветка <code>{esc(self.branch)}</code>\nЗапись: {'да' if perm.get('push') else 'НЕТ'}")
        except GhError as e:
            self.say(chat, f"❌ {esc(e)}")

    def cmd_folder(self, msg: Dict[str, Any], args: str) -> None:
        user, chat = msg["from"]["id"], msg["chat"]["id"]
        if not args:
            self.say(chat, f"Текущая папка: <code>{esc(self.current_folder(user))}</code>")
            return
        p = args.strip().strip("/")
        if ".." in p.split("/") or not re.fullmatch(r"[A-Za-z0-9._/-]+", p):
            self.say(chat, "Недопустимый путь.")
            return
        self.folder[user] = p
        self.say(chat, f"Теперь загружаю в <code>{esc(p)}</code>")

    def cmd_ls(self, msg: Dict[str, Any], args: str) -> None:
        chat = msg["chat"]["id"]
        path = (args.strip().strip("/") if args else self.current_folder(msg["from"]["id"]))
        if ".." in path.split("/"):
            self.say(chat, "Недопустимый путь.")
            return
        try:
            items = self.gh("GET", f"contents/{urllib.parse.quote(path)}?ref={self.branch}")
        except GhError as e:
            self.say(chat, f"❌ {esc(e)}")
            return
        if not isinstance(items, list):
            self.say(chat, "Это файл, а не папка.")
            return
        items.sort(key=lambda x: (x["type"] != "dir", x["name"].lower()))
        rows = [("📁 " if i["type"] == "dir" else "📄 ") + esc(i["name"]) for i in items[:60]]
        more = f"\n… и ещё {len(items) - 60}" if len(items) > 60 else ""
        self.say(chat, f"<b>{esc(path)}</b> ({len(items)})\n" + "\n".join(rows) + more)

    def cmd_get(self, msg: Dict[str, Any], args: str) -> None:
        chat = msg["chat"]["id"]
        name = SAFE.sub("", args.strip())
        if not name:
            self.say(chat, "Формат: <code>/get name</code> (из папки data)")
            return
        if not name.endswith(".json"):
            name += ".json"
        f = self.get_file("data/" + name)
        if not f or "content" not in f:
            self.say(chat, "Такого файла нет.")
            return
        self.tg.send_document(chat, (name, base64.b64decode(f["content"])), f"data/{esc(name)}")

    def cmd_put(self, msg: Dict[str, Any], args: str) -> None:
        chat = msg["chat"]["id"]
        doc = (msg.get("reply_to_message") or {}).get("document")
        name = SAFE.sub("", args.strip())
        if not doc or not name:
            self.say(chat, "Ответь этой командой на сообщение с JSON-файлом: <code>/put name</code>")
            return
        if not name.endswith(".json"):
            name += ".json"
        data = self.download_doc(doc)
        try:
            json.loads(data.decode("utf-8"))
        except ValueError:
            self.say(chat, "❌ Это не валидный JSON — не загружаю.")
            return
        path, existed = self.put_file("data/" + name, data, f"data/{name}: update via n.bots")
        self.say(chat, f"✅ {'Обновлён' if existed else 'Создан'} <code>{esc(path)}</code>")

    def download_doc(self, doc: Dict[str, Any]) -> bytes:
        info = self.tg.get_file(doc["file_id"])
        return self.tg.download(info["file_path"])

    # — приём файлов —
    def on_message(self, msg: Dict[str, Any]) -> None:
        chat, user = msg["chat"]["id"], msg["from"]["id"]
        if "document" in msg:
            f = msg["document"]
            name = f.get("file_name") or f"file-{int(time.time())}"
            fid = f["file_id"]
        elif "photo" in msg:
            f = msg["photo"][-1]
            name, fid = f"photo-{time.strftime('%Y%m%d-%H%M%S')}.jpg", f["file_id"]
        else:
            self.say(chat, "Пришли файл (лучше как документ, чтобы не сжимался) — залью в репозиторий.")
            return
        if f.get("file_size", 0) > 20 * 1024 * 1024:
            self.say(chat, "Файл больше 20 МБ — Telegram не отдаёт такие боту.")
            return
        name = SAFE.sub("-", name).strip("-.") or "file"
        folder = self.current_folder(user)
        path = f"{folder}/{name}"
        try:
            info = self.tg.get_file(fid)
            data = self.tg.download(info["file_path"])
            _, existed = self.put_file(path, data, f"{path}: upload via n.bots")
        except GhError as e:
            self.say(chat, f"❌ {esc(e)}")
            return
        except (TgError, TgNetError) as e:
            self.say(chat, f"❌ Telegram: {esc(e)}")
            return
        site = str(self.cfg.opt("site_url", "https://northling.space")).rstrip("/")
        self.say(chat, f"✅ {'Перезаписан' if existed else 'Загружен'}: <code>{esc(path)}</code> "
                       f"({len(data) // 1024} КБ)\n{esc(site)}/{esc(path)}\n\nСайт обновится после деплоя GitHub Pages.")
