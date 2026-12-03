"""Командная строка панели: команды выполняются как фоновые задания, вывод забирается порциями.

Задание — это `bash -c КОМАНДА` в выбранной папке. Вывод ограничен, долгие команды можно остановить.
Тот же механизм используют «Обновления» и другие окна, которым нужен живой вывод.
"""
from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from typing import Any, Dict, List, Optional

from . import config
from .util import ApiError, need, opt

MAX_OUT = 2_000_000
MAX_JOBS = 40
_jobs: Dict[str, "Job"] = {}
_lk = threading.Lock()


class Job:
    def __init__(self, jid: str, cmd: str, cwd: str, title: str):
        self.id, self.cmd, self.cwd, self.title = jid, cmd, cwd, title
        self.out = bytearray()
        self.code: Optional[int] = None
        self.started = time.time()
        self.ended: Optional[float] = None
        self.proc: Optional[subprocess.Popen] = None
        self.truncated = False
        self.killed = False

    def run(self, timeout: int) -> None:
        env = dict(os.environ, TERM="dumb", LC_ALL="C.UTF-8", DEBIAN_FRONTEND="noninteractive", SYSTEMD_PAGER="", PAGER="cat", GIT_PAGER="cat")
        try:
            self.proc = subprocess.Popen(["/bin/bash", "-c", self.cmd], cwd=self.cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         stdin=subprocess.DEVNULL, env=env, start_new_session=True)
        except OSError as exc:
            self.out += f"Не удалось запустить: {exc}\n".encode()
            self.code, self.ended = 126, time.time()
            return
        timer = threading.Timer(timeout, self.stop)
        timer.daemon = True
        timer.start()
        assert self.proc.stdout
        while True:
            chunk = os.read(self.proc.stdout.fileno(), 8192)
            if not chunk:
                break
            if len(self.out) < MAX_OUT:
                self.out += chunk
            elif not self.truncated:
                self.truncated = True
                self.out += "\n[вывод обрезан: слишком длинный]\n".encode()
        self.code = self.proc.wait()
        timer.cancel()
        self.ended = time.time()

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.killed = True
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
                threading.Timer(3, lambda: self.proc.poll() is None and os.killpg(self.proc.pid, signal.SIGKILL)).start()
            except (ProcessLookupError, PermissionError, OSError):
                pass


def start(cmd: str, cwd: str = "/", title: str = "", timeout: Optional[int] = None) -> Job:
    if not os.path.isdir(cwd):
        raise ApiError("Папка не найдена.", 404)
    timeout = timeout or int(config.load().get("shell_timeout", 600))
    with _lk:
        if len([j for j in _jobs.values() if j.code is None]) >= 8:
            raise ApiError("Слишком много одновременных заданий. Дождитесь завершения или остановите лишние.", 429)
        if len(_jobs) >= MAX_JOBS:
            for k in [k for k, j in sorted(_jobs.items(), key=lambda kv: kv[1].started) if j.code is not None][:10]:
                del _jobs[k]
        job = Job(os.urandom(6).hex(), cmd, cwd, title or cmd[:60])
        _jobs[job.id] = job
    threading.Thread(target=job.run, args=(timeout,), daemon=True).start()
    return job


def _job(jid: str) -> Job:
    j = _jobs.get(jid)
    if not j:
        raise ApiError("Задание не найдено (возможно, уже удалено).", 404)
    return j


def api_run(body: dict, ctx) -> Dict[str, Any]:
    cmd = need(body, "cmd")
    if len(cmd) > 20000:
        raise ApiError("Команда слишком длинная.")
    cwd = opt(body, "cwd", "/root" if os.path.isdir("/root") and os.access("/root", os.R_OK) else "/")
    job = start(cmd, cwd, opt(body, "title"))
    ctx.audit("shell", f"[{cwd}] {cmd}")
    return {"id": job.id}


def api_poll(q: dict) -> Dict[str, Any]:
    j = _job(need(q, "id"))
    since = int(opt(q, "since", "0") or 0)
    data = bytes(j.out[since:])
    # не отдаём оборванный многобайтовый символ
    cut = len(data)
    while cut > 0 and cut > len(data) - 4 and (data[cut - 1] & 0xC0) == 0x80:
        cut -= 1
    if cut > 0 and cut < len(data) and data[cut - 1] >= 0xC0:
        cut -= 1
    if j.code is not None:
        cut = len(data)
    chunk = data[:cut]
    return {"text": chunk.decode("utf-8", errors="replace"), "next": since + len(chunk), "done": j.code is not None, "code": j.code,
            "killed": j.killed, "elapsed": round((j.ended or time.time()) - j.started, 1)}


def api_stop(body: dict, ctx) -> Dict[str, Any]:
    j = _job(need(body, "id"))
    j.stop()
    ctx.audit("shell-stop", j.cmd)
    return {"ok": True}


def api_jobs(q: dict) -> Dict[str, Any]:
    rows = [{"id": j.id, "title": j.title, "cmd": j.cmd, "cwd": j.cwd, "running": j.code is None, "code": j.code, "started": int(j.started)}
            for j in sorted(_jobs.values(), key=lambda j: -j.started)]
    return {"jobs": rows}


GET = {"poll": api_poll, "jobs": api_jobs}
POST = {"run": api_run, "stop": api_stop}
