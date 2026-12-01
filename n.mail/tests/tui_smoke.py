"""Прогон терминального клиента в pty против фальшивых IMAP/SMTP: показывает кадры. Запуск: python3 tests/tui_smoke.py"""
import json, os, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, ".."))
import fakeservers as fs
import test_mail as tm
from ptydrive import drive
from nmail import config

def setup(tmp, password_in_cfg=True):
    env = tm.Env(); env.start()
    cfg = {"imap_ssl": False, "imap_port": env.imap.server_address[1], "smtp_starttls": False,
           "smtp_port": env.smtp.server_address[1], "user": "testuser", "domain": "mail.test"}
    if password_in_cfg: cfg["password"] = "secret"
    p = os.path.join(tmp, "config.json"); open(p, "w").write(json.dumps(cfg))
    ed = os.path.join(tmp, "ed.sh"); open(ed, "w").write('#!/bin/sh\nprintf "Тело из редактора\\nвторая строка\\n" > "$1"\n'); os.chmod(ed, 0o755)
    e = {"NMAIL_CONFIG": p, "HOME": tmp, "EDITOR": ed, "PYTHONPATH": os.path.join(HERE, ".."), "STK_ASCII": ""}
    return env, e

def show(title, screen):
    print("=" * 30, title); print(screen)

def main():
    tmp = tempfile.mkdtemp()
    argv = [sys.executable, "-B", "-m", "nmail"]
    if "pw" not in sys.argv[1:]:
        main_main(tmp, argv)
    pw_part(tmp, argv)

def main_main(tmp, argv):
    env, e = setup(tmp)
    s, st, _ = drive(argv, [], e, rows=34, cols=120); show("старт (120x34, стопкой)", s)
    s, st, _ = drive(argv, ["j", "j", "\x1b[B"], e, rows=34, cols=120); show("выбрано письмо с вложением", s)
    s, st, _ = drive(argv, ["d", 1.0], e, rows=34, cols=120); show("после d", s)
    print("INBOX:", [m["uid"] for m in env.store.folders["INBOX"]], "TRASH:", [m["uid"] for m in env.store.folders["Trash"]])
    s, st, _ = drive(argv, ["2"], e, rows=30, cols=150); show("Отправленные, 150x30 (две колонки)", s)
    s, st, _ = drive(argv, ["\x1b[B", "\x1b[B", "r", "\r", "\r", "\r", "\r", "\r"], e, rows=34, cols=120, delay=0.5); show("ответ: после всех шагов", s)
    print("SMTP получено:", len(env.smtp.received))
    if env.smtp.received:
        import email, email.policy
        m = email.message_from_bytes(env.smtp.received[0][2], policy=email.policy.default)
        print("To:", m["To"], "| Subject:", m["Subject"], "| In-Reply-To:", m["In-Reply-To"]); print(m.get_body(("plain",)).get_content())
    s, st, _ = drive(argv, ["q"], e); print("выход по q, код:", st)
    env.stop()

def pw_part(tmp, argv):
    # без пароля в конфиге — спрашивает
    env, e = setup(tmp, password_in_cfg=False)
    s, st, _ = drive(argv, [], e); show("запрос пароля", s)
    s, st, _ = drive(argv, ["\r", "wrong", "\r"], e); show("неверный пароль", s)
    s, st, _ = drive(argv, ["\r", "secret", "\r"], e, delay=0.6); show("верный пароль", s.split("\n")[0:4])
    env.stop()
main()
