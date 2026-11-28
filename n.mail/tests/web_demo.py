"""Поднимает веб n. mail на фейковом IMAP/SMTP (для скриншотов и ручной проверки): python3 tests/web_demo.py PORT"""
import os, sys, threading, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, ".."))
import test_mail as tm
from nmail import web
env = tm.Env(); env.start()
for i in range(8):
    env.store.add("INBOX", tm.M_PLAIN, set())
env.cfg["secure_cookie"] = False
_orig = web.Handler.do_GET
def demo_get(self):
    if self.path == "/demo-login":
        c = self.app.create("northling", "secret")
        self.send_response(302); self.send_header("Location", "/"); self.send_header("Set-Cookie", f"{web.COOKIE}={c}; Path=/"); self.send_header("Content-Length", "0"); self.end_headers(); return
    _orig(self)
web.Handler.do_GET = demo_get
srv = web.make_server(env.cfg, "127.0.0.1", int(sys.argv[1]))
print("demo on", srv.server_address, flush=True)
srv.serve_forever()
