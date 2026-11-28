"""Мини-драйвер: запускает программу в pty, шлёт клавиши, возвращает последний кадр (текстом)."""
import os, pty, re, select, sys, time, struct, fcntl, termios, signal

ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

def drive(argv, keys, env=None, rows=34, cols=120, delay=0.35, settle=0.6):
    pid, fd = pty.fork()
    if pid == 0:
        e = dict(os.environ); e.update(env or {}); e["TERM"] = "xterm-256color"; e["LANG"] = "C.UTF-8"
        os.execvpe(argv[0], argv, e)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
    out = b""
    frames = []
    def pump(t):
        nonlocal out
        end = time.time() + t
        while time.time() < end:
            r, _, _ = select.select([fd], [], [], 0.05)
            if r:
                try:
                    d = os.read(fd, 65536)
                except OSError:
                    return False
                if not d:
                    return False
                out += d
        return True
    pump(settle + 0.8)
    alive = True
    for k in keys:
        if isinstance(k, float):
            pump(k); continue
        os.write(fd, k.encode() if isinstance(k, str) else k)
        alive = pump(delay)
        if not alive: break
    pump(settle)
    try:
        os.kill(pid, 0)
    except OSError:
        pass
    status = None
    try:
        p, s = os.waitpid(pid, os.WNOHANG)
        if p: status = os.waitstatus_to_exitcode(s)
    except ChildProcessError:
        pass
    if status is None:
        os.kill(pid, signal.SIGKILL); os.waitpid(pid, 0)
    txt = out.decode("utf-8", "replace")
    chunks = txt.split("\x1b[H")
    last = chunks[-1] if len(chunks) > 1 else txt
    screen = ANSI.sub("", last.replace("\r\n", "\n"))
    return screen, status, txt

if __name__ == "__main__":
    pass
