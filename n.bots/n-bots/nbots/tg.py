"""Минимальный клиент Telegram Bot API на urllib (без зависимостей)."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, Dict, List, Optional, Tuple, Union

import nproxy

API = os.environ.get("NBOTS_TG_API", "https://api.telegram.org")


class TgError(Exception):
    def __init__(self, code: int, desc: str, retry_after: int = 0) -> None:
        super().__init__(f"Telegram {code}: {desc}")
        self.code, self.desc, self.retry_after = code, desc, retry_after


class TgNetError(Exception):
    pass


def esc(s: Any) -> str:
    """Экранирование для parse_mode=HTML."""
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


FileArg = Union[str, Tuple[str, bytes]]


class Telegram:
    def __init__(self, token: str, api: Optional[str] = None,
                 opener: Optional[urllib.request.OpenerDirector] = None) -> None:
        self._token = token
        self.api = (api or API).rstrip("/")
        self.opener = opener or nproxy.build_opener()

    def _scrub(self, text: str) -> str:
        return text.replace(self._token, "<token>") if self._token else text

    def call(self, method: str, params: Optional[Dict[str, Any]] = None,
             files: Optional[Dict[str, Tuple[str, bytes]]] = None, timeout: float = 40) -> Any:
        url = f"{self.api}/bot{self._token}/{method}"
        for attempt in range(4):
            try:
                if files:
                    body, ctype = _multipart(params or {}, files)
                else:
                    body, ctype = json.dumps(params or {}).encode(), "application/json"
                req = urllib.request.Request(url, data=body, headers={"Content-Type": ctype})
                with self.opener.open(req, timeout=timeout) as r:
                    data = json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                try:
                    data = json.loads(e.read().decode("utf-8"))
                except Exception:
                    raise TgError(e.code, e.reason or "HTTP error")
            except (urllib.error.URLError, OSError, ValueError) as e:
                raise TgNetError(self._scrub(str(e)))
            if data.get("ok"):
                return data.get("result")
            ra = int((data.get("parameters") or {}).get("retry_after", 0))
            if data.get("error_code") == 429 and attempt < 3:
                time.sleep(min(max(ra, 1), 30))
                continue
            raise TgError(int(data.get("error_code", 0)), str(data.get("description", "")), ra)
        raise TgError(429, "too many retries")

    def get_me(self) -> Dict[str, Any]:
        return self.call("getMe", timeout=15)

    def get_updates(self, offset: int, timeout: int = 25) -> List[Dict[str, Any]]:
        return self.call("getUpdates", {"offset": offset, "timeout": timeout,
                                        "allowed_updates": ["message", "callback_query"]}, timeout=timeout + 15)

    def send_message(self, chat_id: int, text: str, markup: Optional[Dict[str, Any]] = None,
                     preview: bool = False, parse_mode: str = "HTML", silent: bool = False,
                     timeout: float = 0) -> Dict[str, Any]:
        p: Dict[str, Any] = {"chat_id": chat_id, "text": text[:4096], "parse_mode": parse_mode,
                             "disable_web_page_preview": not preview}
        if silent:
            p["disable_notification"] = True
        if markup:
            p["reply_markup"] = markup
        return self.call("sendMessage", p, timeout=timeout) if timeout else self.call("sendMessage", p)

    def edit_message(self, chat_id: int, message_id: int, text: str, markup: Optional[Dict[str, Any]] = None) -> Any:
        p: Dict[str, Any] = {"chat_id": chat_id, "message_id": message_id, "text": text[:4096], "parse_mode": "HTML",
                             "disable_web_page_preview": True}
        if markup is not None:
            p["reply_markup"] = markup
        return self.call("editMessageText", p)

    def answer_callback(self, cb_id: str, text: str = "", alert: bool = False) -> Any:
        return self.call("answerCallbackQuery", {"callback_query_id": cb_id, "text": text[:200], "show_alert": alert})

    def _send_file(self, method: str, field: str, chat_id: int, f: FileArg, caption: str = "",
                   markup: Optional[Dict[str, Any]] = None) -> Any:
        p: Dict[str, Any] = {"chat_id": chat_id}
        if caption:
            p["caption"] = caption[:1024]
            p["parse_mode"] = "HTML"
        if markup:
            p["reply_markup"] = json.dumps(markup) if not isinstance(f, str) else markup
        if isinstance(f, str):
            p[field] = f
            return self.call(method, p)
        return self.call(method, p, files={field: f})

    def send_photo(self, chat_id: int, photo: FileArg, caption: str = "", markup: Optional[Dict[str, Any]] = None) -> Any:
        return self._send_file("sendPhoto", "photo", chat_id, photo, caption, markup)

    def send_document(self, chat_id: int, doc: FileArg, caption: str = "", markup: Optional[Dict[str, Any]] = None) -> Any:
        return self._send_file("sendDocument", "document", chat_id, doc, caption, markup)

    def send_audio(self, chat_id: int, audio: FileArg, caption: str = "", title: str = "", performer: str = "") -> Any:
        p: Dict[str, Any] = {"chat_id": chat_id}
        if caption:
            p["caption"], p["parse_mode"] = caption[:1024], "HTML"
        if title:
            p["title"] = title[:200]
        if performer:
            p["performer"] = performer[:200]
        if isinstance(audio, str):
            p["audio"] = audio
            return self.call("sendAudio", p)
        return self.call("sendAudio", p, files={"audio": audio}, timeout=180)

    def chat_action(self, chat_id: int, action: str = "typing") -> None:
        try:
            self.call("sendChatAction", {"chat_id": chat_id, "action": action}, timeout=10)
        except (TgError, TgNetError):
            pass

    def set_commands(self, commands: List[Tuple[str, str]]) -> Any:
        return self.call("setMyCommands", {"commands": [{"command": c, "description": d[:250]} for c, d in commands]})

    def get_file(self, file_id: str) -> Dict[str, Any]:
        return self.call("getFile", {"file_id": file_id})

    def download(self, file_path: str, limit: int = 21 * 1024 * 1024) -> bytes:
        url = f"{self.api}/file/bot{self._token}/{file_path}"
        try:
            with self.opener.open(url, timeout=60) as r:
                data = r.read(limit + 1)
        except (urllib.error.URLError, OSError) as e:
            raise TgNetError(self._scrub(str(e)))
        if len(data) > limit:
            raise TgError(413, "файл слишком большой")
        return data


def _multipart(params: Dict[str, Any], files: Dict[str, Tuple[str, bytes]]) -> Tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    out = bytearray()
    for k, v in params.items():
        out += f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    for k, (name, content) in files.items():
        out += (f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{name}"\r\n'
                f'Content-Type: application/octet-stream\r\n\r\n').encode() + content + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"


def rkb(rows: List[List[str]], placeholder: str = "") -> Dict[str, Any]:
    """Постоянная клавиатура под полем ввода: строки подписей кнопок."""
    out: Dict[str, Any] = {"keyboard": [[{"text": t} for t in row] for row in rows],
                           "resize_keyboard": True, "is_persistent": True}
    if placeholder:
        out["input_field_placeholder"] = placeholder[:64]
    return out


def kb(rows: List[List[Tuple[str, str]]]) -> Dict[str, Any]:
    """Инлайн-клавиатура: строки кнопок (текст, callback_data либо URL, если начинается с http)."""
    out = []
    for row in rows:
        r = []
        for text, data in row:
            if data.startswith("http"):
                r.append({"text": text, "url": data})
            else:
                r.append({"text": text, "callback_data": data[:64]})
        out.append(r)
    return {"inline_keyboard": out}
