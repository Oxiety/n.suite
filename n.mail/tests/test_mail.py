import base64
import email
import email.policy
import http.client
import json
import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nmail import config, mailcore, web  # noqa: E402
from nmail.mailcore import Mail, MailError, AuthError  # noqa: E402
import fakeservers as fs  # noqa: E402

CRLF = lambda s: s.replace("\n", "\r\n").encode("utf-8")

RU_TEXT = "Привет! Это тестовое письмо про сервер. " * 3
M_PLAIN = (b"From: =?utf-8?B?0JDQu9C40YHQsA==?= <alice@example.com>\r\nTo: testuser@example.com\r\n"
           b"Subject: =?utf-8?B?0KLQtdGB0YIg0L/QuNGB0YzQvNCw?=\r\nDate: Thu, 26 Nov 2026 10:00:00 +0200\r\n"
           b"Message-ID: <m1@example.com>\r\nMIME-Version: 1.0\r\nContent-Type: text/plain; charset=utf-8\r\n"
           b"Content-Transfer-Encoding: base64\r\n\r\n" + base64.encodebytes(RU_TEXT.encode()).replace(b"\n", b"\r\n"))
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\nfakepng").decode()
M_HTML = CRLF(f"""From: Shop <shop@example.org>
To: testuser@example.com
Subject: Promo
Date: Fri, 27 Nov 2026 09:30:00 +0200
Message-ID: <m2@example.org>
MIME-Version: 1.0
Content-Type: multipart/related; boundary="R"

--R
Content-Type: multipart/alternative; boundary="A"

--A
Content-Type: text/plain; charset=utf-8

Plain promo text
--A
Content-Type: text/html; charset=utf-8

<html><body onload="evil()"><h1>Big sale</h1><script>alert(1)</script><iframe src="http://evil"></iframe><a href="javascript:alert(2)">bad</a><img src="cid:logo1"><img src="http://tracker.example/p.gif"></body></html>
--A--
--R
Content-Type: image/png
Content-ID: <logo1>
Content-Transfer-Encoding: base64

{PNG}
--R--
""")
M_ATT = CRLF("""From: bob@example.net
To: testuser@example.com
Cc: carol@example.net
Subject: Report
Date: Fri, 27 Nov 2026 11:00:00 +0200
Message-ID: <m3@example.net>
References: <m0@example.net>
MIME-Version: 1.0
Content-Type: multipart/mixed; boundary="X"

--X
Content-Type: text/plain; charset=utf-8

See attached.
Second line
--X
Content-Type: application/octet-stream
Content-Disposition: attachment; filename*=UTF-8''%D0%BE%D1%82%D1%87%D1%91%D1%82.bin
Content-Transfer-Encoding: base64

AAECAwQ=
--X--
""")
M_SPAM = CRLF("From: spam@bad.biz\nTo: testuser@example.com\nSubject: WIN MONEY\nDate: Fri, 27 Nov 2026 08:00:00 +0200\nContent-Type: text/plain\n\nbuy now\n")


class Env:
    def start(self, flagged=True):
        self.store = fs.Store(flagged=flagged)
        for raw, fl in ((M_PLAIN, {"\\Seen"}), (M_HTML, set()), (M_ATT, set())):
            self.store.add("INBOX", raw, fl)
        self.store.add("Junk", M_SPAM, set())
        self.imap = fs.start_imap(self.store)
        self.smtp = fs.start_smtp()
        self.cfg = json.loads(json.dumps(config.DEFAULTS))
        self.cfg.update(imap_ssl=False, imap_port=self.imap.server_address[1], smtp_starttls=False,
                        smtp_port=self.smtp.server_address[1], secure_cookie=False, allowed_users=["testuser"])

    def stop(self):
        for s in (self.imap, self.smtp):
            s.shutdown()
            s.server_close()


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.env.start()
        self.m = Mail(self.env.cfg, "testuser", "secret").open()

    def tearDown(self):
        self.m.close()
        self.env.stop()

    def test_bad_password(self):
        with self.assertRaises(AuthError):
            Mail(self.env.cfg, "testuser", "nope").open()

    def test_unreachable(self):
        cfg = dict(self.env.cfg, imap_port=1)
        with self.assertRaises(MailError):
            Mail(cfg, "testuser", "secret").open()

    def test_folders_and_counts(self):
        fl = {f.role: f for f in self.m.folder_list()}
        self.assertEqual(fl["inbox"].total, 3)
        self.assertEqual(fl["inbox"].unseen, 2)
        self.assertEqual(fl["junk"].total, 1)
        self.assertEqual(fl["trash"].total, 0)
        self.assertEqual(fl["sent"].name, "Sent")

    def test_folders_without_special_use(self):
        self.env.stop()
        self.env.start(flagged=False)
        self.env.store.folders["Sent Items"] = []
        self.env.store.next["Sent Items"] = 1
        del self.env.store.folders["Sent"]
        m = Mail(self.env.cfg, "testuser", "secret").open()
        self.assertEqual(m.folders()["sent"].name, "Sent Items")
        m.close()

    def test_list(self):
        rows, total = self.m.list_messages("INBOX", 0, 50)
        self.assertEqual(total, 3)
        self.assertEqual([r["uid"] for r in rows], [3, 2, 1])
        r1 = rows[2]
        self.assertEqual(r1["subject"], "Тест письма")
        self.assertEqual(r1["from_name"], "Алиса")
        self.assertTrue(r1["seen"])
        self.assertIn("Привет! Это тестовое письмо", r1["preview"])
        self.assertTrue(r1["ts"] > 0)
        self.assertFalse(rows[0]["seen"])
        self.assertTrue(rows[0]["attach"])
        self.assertIn("Plain promo", rows[1]["preview"])
        rows, _ = self.m.list_messages("INBOX", 1, 1)
        self.assertEqual([r["uid"] for r in rows], [2])

    def test_get_and_seen(self):
        p = self.m.get("INBOX", 3)
        self.assertEqual(p.text.strip().splitlines(), ["See attached.", "Second line"])
        self.assertEqual(len(p.atts), 1)
        self.assertEqual(p.atts[0].name, "отчёт.bin")
        self.assertEqual(p.atts[0].data, b"\x00\x01\x02\x03\x04")
        self.assertIn("\\Seen", self.env.store.folders["INBOX"][2]["flags"])
        h = self.m.get("INBOX", 2, mark_seen=False)
        self.assertIn("Big sale", h.html)
        self.assertIn("logo1", h.cids)
        self.assertEqual(h.atts, [])
        self.assertNotIn("\\Seen", self.env.store.folders["INBOX"][1]["flags"])
        with self.assertRaises(MailError):
            self.m.get("INBOX", 99)

    def test_delete_move_flag(self):
        self.assertEqual(self.m.delete("INBOX", 1), "trash")
        self.assertEqual(len(self.env.store.folders["INBOX"]), 2)
        self.assertEqual(len(self.env.store.folders["Trash"]), 1)
        self.assertEqual(self.m.delete("Trash", 1), "purged")
        self.assertEqual(self.env.store.folders["Trash"], [])
        self.m.move("INBOX", 2, "Junk")
        self.assertEqual(len(self.env.store.folders["Junk"]), 2)
        self.m.set_seen("INBOX", 3, False)
        self.assertNotIn("\\Seen", self.env.store.folders["INBOX"][-1]["flags"])

    def test_recipients(self):
        self.assertEqual(mailcore.parse_recipients("A <a@x.org>; b@пример.рф"), ["a@x.org", "b@xn--e1afmkfd.xn--p1ai"])
        for bad in ("nobody", "яндекс@x.org", "a@"):
            with self.assertRaises(MailError):
                mailcore.parse_recipients(bad)

    def test_send_and_copy(self):
        cfg = self.env.cfg
        att = mailcore.Attachment("файл.txt", "text/plain", "данные".encode())
        msg, rc = mailcore.build_message(cfg, "testuser", "dest@example.com", "Тема письма", "Текст: привет\nвторая строка",
                                         cc="cc@example.com", attachments=[att], in_reply_to="<m3@example.net>",
                                         references="<m0@example.net> <m3@example.net>")
        warns = mailcore.send(cfg, "testuser", "secret", msg, rc)
        self.assertEqual(warns, [])
        mf, rcpts, data = self.env.smtp.received[0]
        self.assertEqual(mf, "testuser@example.com")
        self.assertEqual(rcpts, ["dest@example.com", "cc@example.com"])
        data.decode("ascii")   # smtputf8 выключен: на проводе только ASCII
        got = email.message_from_bytes(data, policy=email.policy.default)
        self.assertEqual(got["Subject"], "Тема письма")
        self.assertEqual(got["In-Reply-To"], "<m3@example.net>")
        self.assertIn("привет", got.get_body(("plain",)).get_content())
        self.assertEqual(next(got.iter_attachments()).get_filename(), "файл.txt")
        self.assertEqual(len(self.env.store.folders["Sent"]), 1)
        self.assertIn("\\Seen", self.env.store.folders["Sent"][0]["flags"])

    def test_send_errors(self):
        cfg = self.env.cfg
        self.env.smtp.bad_rcpts.add("ghost@example.com")
        msg, rc = mailcore.build_message(cfg, "testuser", "ghost@example.com", "x", "y")
        with self.assertRaises(MailError) as cm:
            mailcore.send(cfg, "testuser", "secret", msg, rc)
        self.assertIn("ghost@example.com", str(cm.exception))
        with self.assertRaises(AuthError):
            mailcore.send(cfg, "testuser", "wrong", msg, ["a@b.c"])
        with self.assertRaises(MailError):
            mailcore.build_message(cfg, "testuser", "", "x", "y")
        big = mailcore.Attachment("big.bin", "application/octet-stream", b"0" * (21 * 1024 * 1024))
        with self.assertRaises(MailError):
            mailcore.build_message(cfg, "testuser", "a@b.co", "x", "y", attachments=[big])

    def test_reply(self):
        p = self.m.get("INBOX", 3)
        d = mailcore.reply_draft(p, "testuser@example.com")
        self.assertEqual(d["to"], "bob@example.net")
        self.assertEqual(d["subject"], "Re: Report")
        self.assertTrue(d["body"].count("> See attached.") == 1)
        self.assertEqual(d["in_reply_to"], "<m3@example.net>")
        self.assertEqual(d["references"], "<m0@example.net> <m3@example.net>")
        self.assertIn("carol@example.net", mailcore.reply_draft(p, "testuser@example.com", all_=True)["cc"])
        p.subject = "Re: Report"
        self.assertEqual(mailcore.reply_draft(p, "x@y.z")["subject"], "Re: Report")


class WebTests(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.env.start()
        self.srv = web.make_server(self.env.cfg, "127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.cookie = ""

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.env.stop()

    def req(self, method, path, body=None, headers=None, raw=False, csrf=True):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": f"127.0.0.1:{self.port}"}
        if csrf and method == "POST":
            h["X-NMail"] = "1"
        if self.cookie:
            h["Cookie"] = self.cookie
        h.update(headers or {})
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
            h["Content-Type"] = "application/json"
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        sc = r.getheader("Set-Cookie")
        if sc and path == "/api/login" and r.status == 200:
            self.cookie = sc.split(";")[0]
        out = (r.status, data if raw else (json.loads(data) if data and r.getheader("Content-Type", "").startswith("application/json") else data), r)
        c.close()
        return out

    def login(self, user="testuser", pw="secret"):
        return self.req("POST", "/api/login", {"user": user, "password": pw})

    def test_static_and_headers(self):
        s, body, r = self.req("GET", "/", raw=True)
        self.assertEqual(s, 200)
        self.assertIn(b"n.mail", body)
        self.assertIn("frame-ancestors", r.getheader("Content-Security-Policy"))
        self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")
        self.assertEqual(self.req("GET", "/app.js", raw=True)[0], 200)
        self.assertEqual(self.req("GET", "/../etc/passwd")[0], 404)
        self.assertEqual(self.req("GET", "/healthz", raw=True)[1], b"ok")

    def test_auth_flow(self):
        self.assertEqual(self.req("GET", "/api/me")[0], 401)
        self.assertEqual(self.req("GET", "/api/folders")[0], 401)
        self.assertEqual(self.login(pw="bad")[0], 401)
        self.assertEqual(self.login(user="root", pw="secret")[0], 401)     # не из allowed_users
        s, _, r = self.req("POST", "/api/login", {"user": "testuser", "password": "secret"}, csrf=False)
        self.assertEqual(s, 403)
        s, d, r = self.login()
        self.assertEqual(s, 200)
        sc = r.getheader("Set-Cookie")
        self.assertIn("HttpOnly", sc)
        self.assertIn("SameSite=Strict", sc)
        s, d, _ = self.req("GET", "/api/me")
        self.assertEqual((s, d["address"]), (200, "testuser@example.com"))
        self.assertNotIn("secret", sc)
        self.cookie = self.cookie[:-3] + "xyz"
        self.assertEqual(self.req("GET", "/api/me")[0], 401)

    def test_login_with_full_address(self):
        self.assertEqual(self.login(user="testuser@example.com")[0], 200)

    def test_logout(self):
        self.login()
        self.assertEqual(self.req("POST", "/api/logout", {})[0], 200)
        # старый cookie больше не действует
        self.assertEqual(self.req("GET", "/api/me")[0], 401)

    def test_throttle(self):
        for _ in range(5):
            self.assertEqual(self.login(pw="bad")[0], 401)
        s, d, r = self.login(pw="bad")
        self.assertEqual(s, 429)
        self.assertEqual(self.login()[0], 429)     # даже верный пароль во время блокировки

    def test_csrf_origin(self):
        self.login()
        s, *_ = self.req("POST", "/api/flag", {"folder": "inbox", "uid": 1, "seen": False}, headers={"Origin": "https://evil.example"})
        self.assertEqual(s, 403)
        s, *_ = self.req("POST", "/api/flag", {"folder": "inbox", "uid": 1, "seen": False}, csrf=False)
        self.assertEqual(s, 403)

    def test_read_api(self):
        self.login()
        s, d, _ = self.req("GET", "/api/folders")
        roles = {f["role"]: f for f in d["folders"]}
        self.assertEqual(roles["inbox"]["unseen"], 2)
        self.assertEqual(roles["junk"]["title"], "Спам")
        s, d, _ = self.req("GET", "/api/messages?folder=inbox")
        self.assertEqual([m["uid"] for m in d["messages"]], [3, 2, 1])
        s, d, _ = self.req("GET", "/api/messages?folder=inbox&offset=2")
        self.assertEqual([m["uid"] for m in d["messages"]], [1])
        self.assertEqual(self.req("GET", "/api/messages?folder=../etc")[0], 400)
        s, d, _ = self.req("GET", "/api/message?folder=inbox&uid=3")
        self.assertEqual(d["attachments"][0]["name"], "отчёт.bin")
        self.assertEqual(d["reply"]["subject"], "Re: Report")
        self.assertFalse(d["has_html"])
        self.assertEqual(self.req("GET", "/api/message?folder=inbox&uid=abc")[0], 400)
        self.assertEqual(self.req("GET", "/api/message?folder=inbox&uid=999")[0], 400)
        s, d, _ = self.req("GET", "/api/messages?folder=trash")
        self.assertEqual(d["messages"], [])

    def test_html_is_sanitized_and_sandboxed(self):
        self.login()
        s, body, r = self.req("GET", "/api/html?folder=inbox&uid=2", raw=True)
        self.assertEqual(s, 200)
        html = body.decode()
        for bad in ("<script", "alert(1)", "<iframe", "javascript:", "onload"):
            self.assertNotIn(bad, html)
        self.assertIn("Big sale", html)
        self.assertIn("data:image/png;base64,", html)        # cid → data:
        csp = r.getheader("Content-Security-Policy")
        self.assertIn("default-src 'none'", csp)
        self.assertIn("sandbox", csp)
        self.assertNotIn("https:", csp)                      # внешние картинки по умолчанию выключены
        s, _, r2 = self.req("GET", "/api/html?folder=inbox&uid=2&img=1", raw=True)
        self.assertIn("img-src data: https: http:", r2.getheader("Content-Security-Policy"))
        self.assertEqual(self.req("GET", "/api/html?folder=inbox&uid=3")[0], 400)   # нет html-части

    def test_attachment_download(self):
        self.login()
        s, data, r = self.req("GET", "/api/att?folder=inbox&uid=3&i=0", raw=True)
        self.assertEqual((s, data), (200, b"\x00\x01\x02\x03\x04"))
        cd = r.getheader("Content-Disposition")
        self.assertTrue(cd.startswith("attachment;"))
        self.assertIn("filename*=UTF-8''%D0%BE%D1%82%D1%87%D1%91%D1%82.bin", cd)
        self.assertEqual(r.getheader("Content-Type"), "application/octet-stream")
        self.assertEqual(self.req("GET", "/api/att?folder=inbox&uid=3&i=5")[0], 400)

    def test_actions(self):
        self.login()
        s, d, _ = self.req("POST", "/api/delete", {"folder": "inbox", "uid": 1})
        self.assertEqual(d["result"], "trash")
        self.assertEqual(len(self.env.store.folders["Trash"]), 1)
        s, d, _ = self.req("POST", "/api/delete", {"folder": "trash", "uid": 1})
        self.assertEqual(d["result"], "purged")
        self.assertEqual(self.req("POST", "/api/move", {"folder": "inbox", "uid": 2, "to": "junk"})[0], 200)
        self.assertEqual(len(self.env.store.folders["Junk"]), 2)
        self.assertEqual(self.req("POST", "/api/flag", {"folder": "inbox", "uid": 3, "seen": True})[0], 200)
        self.assertIn("\\Seen", self.env.store.folders["INBOX"][0]["flags"])
        self.assertEqual(self.req("POST", "/api/move", {"folder": "inbox", "uid": 3, "to": "nope"})[0], 400)

    def multipart(self, fields, files):
        b = "----nmailtest"
        out = b""
        for k, v in fields.items():
            out += f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n'.encode() + v.encode() + b"\r\n"
        for name, fn, ct, data in files:
            out += f'--{b}\r\nContent-Disposition: form-data; name="{name}"; filename="{fn}"\r\nContent-Type: {ct}\r\n\r\n'.encode() + data + b"\r\n"
        out += f"--{b}--\r\n".encode()
        return out, {"Content-Type": f"multipart/form-data; boundary={b}"}

    def test_send(self):
        self.login()
        body, h = self.multipart({"to": "dest@example.com", "subject": "Привет", "body": "Текст письма\nстрока 2",
                                  "in_reply_to": "<m3@example.net>", "references": "<m3@example.net>"},
                                 [("files", "заметка.txt", "text/plain", "содержимое".encode()), ("files", "", "application/octet-stream", b"")])
        s, d, _ = self.req("POST", "/api/send", body, headers=h)
        self.assertEqual((s, d.get("ok"), d.get("warnings")), (200, True, []), d)
        _mf, rcpts, data = self.env.smtp.received[0]
        got = email.message_from_bytes(data, policy=email.policy.default)
        self.assertEqual(got["Subject"], "Привет")
        self.assertEqual(got["From"], "testuser@example.com")
        self.assertEqual([a.get_filename() for a in got.iter_attachments()], ["заметка.txt"])
        self.assertEqual(len(self.env.store.folders["Sent"]), 1)
        body, h = self.multipart({"to": "not an address", "subject": "x", "body": "y"}, [])
        s, d, _ = self.req("POST", "/api/send", body, headers=h)
        self.assertEqual(s, 400)
        self.assertIn("Некорректный адрес", d["error"])

    def test_keepalive_unread_body(self):
        """POST с неразобранным телом (отказ по CSRF / 401 / logout) не должен ломать следующий запрос на том же соединении."""
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": f"127.0.0.1:{self.port}", "Content-Type": "application/json"}
        for path in ("/api/flag", "/api/logout", "/api/nope"):
            c.request("POST", path, body=json.dumps({"x": 1}), headers=h)   # без X-NMail → 403
            r = c.getresponse()
            r.read()
            self.assertEqual(r.status, 403)
            c.request("GET", "/healthz", headers={"Host": h["Host"]})
            r = c.getresponse()
            self.assertEqual((r.status, r.read()), (200, b"ok"))
        c.close()

    def test_backend_down(self):
        self.login()
        self.env.imap.shutdown()
        self.env.imap.server_close()
        s, d, _ = self.req("GET", "/api/folders")
        self.assertIn(s, (400, 502))
        self.assertIn("error", d)


class SharedConfigTests(unittest.TestCase):
    """Общий конфиг набора задаёт домен и администратора по умолчанию; свой конфиг n.mail сильнее."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp(prefix="nmail-suite-")
        self._env = dict(os.environ)
        self._sys, self._user = config.SYSTEM_CONFIG, config.USER_CONFIG
        os.environ["NSUITE_ETC"] = self.tmp
        config.SYSTEM_CONFIG = os.path.join(self.tmp, "none.json")
        config.USER_CONFIG = os.path.join(self.tmp, "none.toml")

    def tearDown(self):
        import shutil
        os.environ.clear(); os.environ.update(self._env)
        config.SYSTEM_CONFIG, config.USER_CONFIG = self._sys, self._user
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, path, data):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)

    def test_without_shared_config_defaults_stay(self):
        c = config.load(web=True)
        self.assertEqual((c["domain"], c["allowed_users"]), ("example.com", []))

    def test_shared_config_overrides_defaults(self):
        self.write(os.path.join(self.tmp, "config.json"), {"domain": "example.org", "admin": "alice"})
        c = config.load(web=True)
        self.assertEqual((c["domain"], c["allowed_users"]), ("example.org", ["alice"]))

    def test_own_config_wins_over_shared(self):
        self.write(os.path.join(self.tmp, "config.json"), {"domain": "example.org", "admin": "alice"})
        own = os.path.join(self.tmp, "own.json")
        self.write(own, {"domain": "mail.example.net"})
        config.SYSTEM_CONFIG = own
        c = config.load(web=True)
        self.assertEqual(c["domain"], "mail.example.net")        # свой конфиг сильнее
        self.assertEqual(c["allowed_users"], ["alice"])           # а то, что не задано, берётся из общего

    def test_garbage_shared_values_are_ignored(self):
        self.write(os.path.join(self.tmp, "config.json"), {"domain": 5, "admin": ["x"]})
        c = config.load(web=True)
        self.assertEqual((c["domain"], c["allowed_users"]), ("example.com", []))


class HardeningTests(unittest.TestCase):
    def test_sanitize_self_closed_iframe_keeps_rest(self):
        from nmail import sanitize
        out = sanitize.render('<p>a</p><iframe src="x" /><embed src="y"><p>end</p>', {})
        self.assertIn("end", out)
        self.assertNotIn("<iframe", out)
        self.assertNotIn("<embed", out)

    def test_sanitize_css_escape_bypass(self):
        from nmail import sanitize
        out = sanitize.render('<p style="background:u\\72l(http://x/)">a</p><style>a{b:\\75rl(http://x/)}</style>', {})
        body = out.split("<body>")[1]
        self.assertNotIn("style=", body)         # атрибут с escape-последовательностью отброшен
        self.assertNotIn("\\", body)
        self.assertNotIn("url(", body)

    def test_recipient_limits_and_garbage(self):
        many = ",".join(f"u{i}@example.com" for i in range(101))
        with self.assertRaises(MailError):
            mailcore.parse_recipients(many)
        with self.assertRaises(MailError):
            mailcore.parse_recipients('"a b"@example.com')

    def test_attachment_name_control_chars(self):
        cfg = json.loads(json.dumps(config.DEFAULTS))
        att = mailcore.Attachment("a\r\nBcc: x@y.z.txt", "text/plain", b"x")
        msg, _ = mailcore.build_message(cfg, "u", "a@example.com", "s", "b", attachments=[att])
        self.assertNotIn("Bcc", [k for k, _v in msg.items()])
        bad = mailcore.Attachment("f", "bad type/x y", b"x")
        mailcore.build_message(cfg, "u", "a@example.com", "s", "b", attachments=[bad])

    def test_net_reason_is_russian(self):
        self.assertIn("не запущена", mailcore.net_reason(ConnectionRefusedError()))
        cfg = dict(config.DEFAULTS, imap_ssl=False, imap_port=1)
        with self.assertRaises(MailError) as cm:
            Mail(cfg, "u", "p").open()
        self.assertIn("Dovecot", str(cm.exception))

    def test_smtp_unreachable_mentions_postfix(self):
        cfg = dict(config.DEFAULTS, smtp_port=1, smtp_starttls=False)
        msg, rc = mailcore.build_message(cfg, "u", "a@example.com", "s", "b")
        with self.assertRaises(MailError) as cm:
            mailcore.send(cfg, "u", "p", msg, rc)
        self.assertIn("Postfix", str(cm.exception))


class SetupTests(unittest.TestCase):
    def test_setup_writes_config_644_without_secrets(self):
        import io, contextlib, stat, tempfile
        from nmail import setup
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "config.json")
            with open(path, "w") as f:
                json.dump({"password": "leak", "page_size": 10}, f)
            with contextlib.redirect_stdout(io.StringIO()):
                rc = setup.run(["--domain", "Mail.Example.org", "--users", "ivanov, petrov", "--config", path])
            self.assertEqual(rc, 0)
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o644)
            data = json.load(open(path))
            self.assertEqual((data["domain"], data["allowed_users"], data["page_size"]), ("mail.example.org", ["ivanov", "petrov"], 10))
            self.assertNotIn("password", data)

    def test_setup_rejects_placeholder_and_bad_user(self):
        import io, contextlib, tempfile
        from nmail import setup
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "c.json")
            with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(setup.run(["--domain", "example.com", "--users", "a", "--config", path]), 2)
                self.assertEqual(setup.run(["--domain", "mail.example.org", "--users", "a b;c/d", "--config", path]), 2)
            self.assertFalse(os.path.exists(path))

    def test_is_configured(self):
        self.assertFalse(config.is_configured(config.DEFAULTS))
        self.assertTrue(config.is_configured({"domain": "mail.example.org"}))


class WebHardeningTests(unittest.TestCase):
    def test_negative_attachment_index_rejected_and_empty_allowed_users(self):
        env = Env()
        env.start()
        try:
            srv = web.make_server(env.cfg, "127.0.0.1", 0)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            port = srv.server_address[1]

            def call(method, path, body=None, cookie=""):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                h = {"X-NMail": "1", "Cookie": cookie}
                if body is not None:
                    h["Content-Type"] = "application/json"
                c.request(method, path, json.dumps(body) if body is not None else None, h)
                r = c.getresponse()
                return r.status, r.getheader("Set-Cookie"), r.read()
            s, ck, _ = call("POST", "/api/login", {"user": "testuser", "password": "secret"})
            self.assertEqual(s, 200)
            cookie = ck.split(";")[0]
            uid = Mail(env.cfg, "testuser", "secret").open().list_messages("INBOX", 0, 10, previews=False)[0]
            att_uid = [m["uid"] for m in uid if m["subject"] == "Report"][0]
            self.assertEqual(call("GET", f"/api/att?folder=inbox&uid={att_uid}&i=-1", cookie=cookie)[0], 400)
            self.assertEqual(call("GET", f"/api/att?folder=inbox&uid={att_uid}&i=0", cookie=cookie)[0], 200)
            srv.shutdown()
            srv.server_close()
            env.cfg["allowed_users"] = []
            srv2 = web.make_server(env.cfg, "127.0.0.1", 0)
            threading.Thread(target=srv2.serve_forever, daemon=True).start()
            port = srv2.server_address[1]
            self.assertEqual(call("POST", "/api/login", {"user": "x", "password": "y"})[0], 503)
            srv2.shutdown()
            srv2.server_close()
        finally:
            env.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
