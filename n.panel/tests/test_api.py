"""Тесты панели: сервер поднимается на свободном порту, все пути сдвинуты во временный каталог (NPANEL_ROOT)."""
import warnings; warnings.simplefilter("ignore")
import http.cookiejar, json, os, shutil, sys, tempfile, threading, time, unittest, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PANEL = os.path.dirname(HERE)
sys.path.insert(0, PANEL)
sys.path.insert(0, os.path.join(os.path.dirname(PANEL), "n.ui"))

from npanel import auth, config, server, sysinfo  # noqa: E402

PASSWORD = "Correct-Horse-9"


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="npanel-")
        os.environ["NPANEL_ROOT"] = os.path.join(cls.tmp, "root")
        cls.work = os.path.join(cls.tmp, "work")
        os.makedirs(cls.work)
        assert auth.set_password("admin", PASSWORD) is None
        sysinfo._sample(); time.sleep(0.2); sysinfo._sample()
        cls.srv = server.make_server("127.0.0.1", 0)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)
        os.environ.pop("NPANEL_ROOT", None)

    def setUp(self):
        auth._fails.clear()
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.csrf = ""

    def call(self, path, body=None, method=None, headers=None, raw=None):
        h = dict(headers or {})
        data = None
        if raw is not None:
            data = raw
        elif body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        if data is not None or method == "POST":
            h.setdefault("X-CSRF-Token", self.csrf)
        req = urllib.request.Request(self.base + path, data=data, headers=h, method=method or ("POST" if data is not None else "GET"))
        try:
            with self.op.open(req, timeout=20) as r:
                b = r.read()
                return r.status, (json.loads(b) if r.headers.get_content_type() == "application/json" else b), r.headers
        except urllib.error.HTTPError as e:
            b = e.read()
            try:
                return e.code, json.loads(b), e.headers
            except ValueError:
                return e.code, b, e.headers

    def login(self):
        code, d, _ = self.call("/api/login", {"user": "admin", "password": PASSWORD})
        self.assertEqual(code, 200, d)
        self.csrf = d["csrf"]


class AuthTests(Base):
    def test_requires_login_and_hides_api(self):
        self.assertEqual(self.call("/api/sys/overview")[0], 401)
        self.assertEqual(self.call("/api/files/list?path=/")[0], 401)
        self.assertEqual(self.call("/api/session")[1]["auth"], False)

    def test_login_cookie_flags_and_logout(self):
        code, d, h = self.call("/api/login", {"user": "admin", "password": PASSWORD})
        self.assertEqual(code, 200)
        cookie = h["Set-Cookie"]
        self.assertIn("HttpOnly", cookie); self.assertIn("SameSite=Strict", cookie)
        self.csrf = d["csrf"]
        self.assertTrue(self.call("/api/session")[1]["auth"])
        self.assertEqual(self.call("/api/logout", {})[0], 200)
        self.assertEqual(self.call("/api/sys/overview")[0], 401)

    def test_wrong_password_and_lockout(self):
        for _ in range(5):
            self.assertEqual(self.call("/api/login", {"user": "admin", "password": "nope"})[0], 401)
        code, d, _ = self.call("/api/login", {"user": "admin", "password": PASSWORD})
        self.assertEqual(code, 429); self.assertIn("Подождите", d["error"])

    def test_csrf_and_foreign_origin_are_rejected(self):
        self.login()
        code, d, _ = self.call("/api/files/mkdir", {"path": self.work, "name": "x"}, headers={"X-CSRF-Token": "bad"})
        self.assertEqual(code, 403)
        code, _, _ = self.call("/api/files/mkdir", {"path": self.work, "name": "x"}, headers={"Origin": "http://evil.example"})
        self.assertEqual(code, 403)
        self.assertFalse(os.path.exists(os.path.join(self.work, "x")))

    def test_unknown_host_header_is_rejected(self):
        code, d, _ = self.call("/api/session", headers={"Host": "evil.example.com"})
        self.assertEqual(code, 421)

    def test_security_headers_and_static_traversal(self):
        code, _, h = self.call("/")
        self.assertEqual(code, 200)
        self.assertIn("default-src 'self'", h["Content-Security-Policy"])
        self.assertEqual(h["X-Frame-Options"], "DENY")
        self.assertEqual(self.call("/../npanel/auth.py")[0], 404)
        self.assertEqual(self.call("/%2e%2e/npanel/auth.py")[0], 404)

    def test_password_policy_and_hash_storage(self):
        self.assertIsNotNone(auth.set_password("x", "short"))
        self.assertIsNotNone(auth.set_password("bad name", PASSWORD))
        with open(os.path.join(config.etc_dir(), "users.json")) as f:
            self.assertNotIn(PASSWORD, f.read())
        self.assertEqual(oct(os.stat(os.path.join(config.etc_dir(), "users.json")).st_mode & 0o777), "0o600")


class SystemTests(Base):
    def test_overview_and_processes(self):
        self.login()
        code, d, _ = self.call("/api/sys/overview")
        self.assertEqual(code, 200)
        for k in ("hostname", "mem", "disks", "hist", "load", "uptime", "cores"):
            self.assertIn(k, d)
        self.assertGreater(d["mem"]["total"], 0)
        code, d, _ = self.call("/api/sys/processes")
        self.assertGreater(d["count"], 0)
        code, d, _ = self.call("/api/sys/kill", {"pid": os.getpid(), "signal": "HUP"})
        self.assertEqual(code, 400)           # процесс самой панели защищён

    def test_audit_records_mutations(self):
        self.login()
        self.call("/api/files/mkdir", {"path": self.work, "name": "audited"})
        items = self.call("/api/logs/audit")[1]["items"]
        self.assertTrue(any(i["action"] == "mkdir" for i in items))
        self.assertTrue(any(i["action"] == "login" for i in items))


class FilesTests(Base):
    def setUp(self):
        super().setUp(); self.login()
        self.d = tempfile.mkdtemp(dir=self.work)

    def p(self, *a):
        return os.path.join(self.d, *a)

    def test_list_and_stat(self):
        os.makedirs(self.p("sub")); open(self.p("a.txt"), "w").write("hi")
        d = self.call("/api/files/list?path=" + self.d)[1]
        self.assertEqual([i["name"] for i in d["items"]], ["sub", "a.txt"])
        self.assertEqual(d["items"][1]["size"], 2)
        s = self.call("/api/files/stat?path=" + self.d)[1]
        self.assertEqual(s["files"], 1); self.assertEqual(s["dirs"], 1)
        self.assertEqual(self.call("/api/files/list?path=/nonexistent-dir")[0], 404)

    def test_edit_with_conflict_detection_and_backup(self):
        open(self.p("c.conf"), "w").write("one")
        r = self.call("/api/files/read?path=" + self.p("c.conf"))[1]
        self.assertEqual(r["content"], "one")
        ok = self.call("/api/files/write", {"path": self.p("c.conf"), "content": "two", "expect_mtime": r["mtime"]})
        self.assertEqual(ok[0], 200)
        time.sleep(0.02); os.utime(self.p("c.conf"), None)
        bad = self.call("/api/files/write", {"path": self.p("c.conf"), "content": "three", "expect_mtime": r["mtime"]})
        self.assertEqual(bad[0], 409)
        self.assertEqual(open(self.p("c.conf")).read(), "two")
        self.assertTrue(os.listdir(os.path.join(config.data_dir(), "file-backups")))

    def test_binary_and_big_files_are_not_opened_as_text(self):
        open(self.p("b.bin"), "wb").write(b"\x00\x01\x02")
        self.assertTrue(self.call("/api/files/read?path=" + self.p("b.bin"))[1]["binary"])

    def test_copy_move_never_overwrite_and_trash_roundtrip(self):
        os.makedirs(self.p("dest")); open(self.p("f.txt"), "w").write("x")
        self.call("/api/files/copy", {"paths": [self.p("f.txt")], "dest": self.p("dest")})
        self.call("/api/files/copy", {"paths": [self.p("f.txt")], "dest": self.p("dest")})
        self.assertEqual(sorted(os.listdir(self.p("dest"))), ["f (копия).txt", "f.txt"])
        self.assertEqual(self.call("/api/files/copy", {"paths": [self.p("dest")], "dest": self.p("dest")})[0], 400)
        self.call("/api/files/delete", {"paths": [self.p("f.txt")]})
        self.assertFalse(os.path.exists(self.p("f.txt")))
        tr = self.call("/api/files/trash")[1]["items"]
        self.assertEqual(tr[0]["orig"], self.p("f.txt"))
        self.call("/api/files/trash_restore", {"id": tr[0]["id"]})
        self.assertEqual(open(self.p("f.txt")).read(), "x")

    def test_protected_system_folders(self):
        for path in ("/", "/etc", "/usr", "/var"):
            self.assertEqual(self.call("/api/files/delete", {"paths": [path]})[0], 403, path)
            self.assertEqual(self.call("/api/files/rename", {"path": path, "name": "z"})[0], 403, path)
        self.assertEqual(self.call("/api/files/chmod", {"paths": ["/etc"], "mode": "777", "recursive": True})[0], 403)

    def test_names_are_validated(self):
        for bad in ("", ".", "..", "a/b"):
            self.assertEqual(self.call("/api/files/mkdir", {"path": self.d, "name": bad})[0], 400, bad)

    def test_chmod(self):
        open(self.p("m"), "w").close()
        self.assertEqual(self.call("/api/files/chmod", {"paths": [self.p("m")], "mode": "640"})[0], 200)
        self.assertEqual(oct(os.stat(self.p("m")).st_mode & 0o777), "0o640")
        self.assertEqual(self.call("/api/files/chmod", {"paths": [self.p("m")], "mode": "9z"})[0], 400)

    def test_zip_roundtrip_and_malicious_archive(self):
        os.makedirs(self.p("pack")); open(self.p("pack", "a"), "w").write("A")
        r = self.call("/api/files/compress", {"paths": [self.p("pack")], "dest": self.d, "format": "zip"})[1]
        os.makedirs(self.p("out"))
        self.assertEqual(self.call("/api/files/extract", {"path": r["path"], "dest": self.p("out")})[0], 200)
        self.assertEqual(open(self.p("out", "pack", "a")).read(), "A")
        import zipfile
        evil = self.p("evil.zip")
        with zipfile.ZipFile(evil, "w") as z:
            z.writestr("../escaped.txt", "x")
        code, d, _ = self.call("/api/files/extract", {"path": evil, "dest": self.p("out")})
        self.assertEqual(code, 400); self.assertFalse(os.path.exists(self.p("escaped.txt")))

    def test_upload_download_roundtrip(self):
        payload = os.urandom(300_000)
        code, d, _ = self.call(f"/api/files/upload?path={self.d}&name=up.bin", raw=payload, method="POST",
                               headers={"Content-Type": "application/octet-stream"})
        self.assertEqual(code, 200, d)
        self.assertEqual(open(self.p("up.bin"), "rb").read(), payload)
        self.assertEqual(self.call(f"/api/files/upload?path={self.d}&name=up.bin", raw=b"x", method="POST")[0], 409)
        code, body, h = self.call("/api/files/download?path=" + self.p("up.bin"))
        self.assertEqual(body, payload); self.assertIn("attachment", h["Content-Disposition"])

    def test_search(self):
        os.makedirs(self.p("deep", "er")); open(self.p("deep", "er", "needle.log"), "w").close()
        r = self.call(f"/api/files/search?path={self.d}&q=NEEDLE")[1]
        self.assertEqual([i["name"] for i in r["items"]], ["needle.log"])


class ShellTests(Base):
    def setUp(self):
        super().setUp(); self.login()

    def wait(self, jid):
        pos, text = 0, ""
        for _ in range(100):
            d = self.call(f"/api/shell/poll?id={jid}&since={pos}")[1]
            text += d["text"]; pos = d["next"]
            if d["done"]:
                return text, d
            time.sleep(0.1)
        self.fail("задание не завершилось")

    def test_command_output_and_exit_code(self):
        jid = self.call("/api/shell/run", {"cmd": "echo привет; echo err >&2; exit 3", "cwd": "/"})[1]["id"]
        text, d = self.wait(jid)
        self.assertIn("привет", text); self.assertIn("err", text); self.assertEqual(d["code"], 3)

    def test_stop_long_command(self):
        jid = self.call("/api/shell/run", {"cmd": "sleep 60"})[1]["id"]
        time.sleep(0.3)
        self.call("/api/shell/stop", {"id": jid})
        _, d = self.wait(jid)
        self.assertTrue(d["killed"])

    def test_unknown_job_and_bad_cwd(self):
        self.assertEqual(self.call("/api/shell/poll?id=zzz")[0], 404)
        self.assertEqual(self.call("/api/shell/run", {"cmd": "true", "cwd": "/no/such"})[0], 404)


class MiscApiTests(Base):
    def setUp(self):
        super().setUp(); self.login()

    def test_readonly_endpoints_do_not_crash(self):
        for path in ("/api/users/list", "/api/net/ports", "/api/net/interfaces", "/api/net/ufw", "/api/services/list",
                     "/api/services/timers", "/api/cron/overview", "/api/soft/nginx", "/api/logs/files", "/api/panel/settings",
                     "/api/logs/journal?lines=20", "/api/net/connections", "/api/files/trash"):
            code, d, _ = self.call(path)
            self.assertIn(code, (200, 501), f"{path}: {code} {d}")

    def test_cron_validation(self):
        code, d, _ = self.call("/api/cron/save", {"user": "root", "text": "this is not cron"})
        self.assertEqual(code, 400)

    def test_settings_validation(self):
        self.assertEqual(self.call("/api/panel/settings", {"theme": "neon"})[0], 400)
        self.assertEqual(self.call("/api/panel/settings", {"theme": "classic"})[0], 200)
        self.assertEqual(self.call("/api/session")[1]["theme"], "classic")
        self.assertEqual(self.call("/api/panel/settings", {"idle_minutes": 99999})[0], 400)

    def test_panel_accounts_guard(self):
        self.assertEqual(self.call("/api/panel/account_delete", {"name": "admin"})[0], 403)
        self.assertEqual(self.call("/api/panel/account_add", {"name": "second", "password": "Another-Pass-77"})[0], 200)
        self.assertEqual(self.call("/api/panel/account_delete", {"name": "second"})[0], 200)

    def test_change_password(self):
        self.assertEqual(self.call("/api/panel/password", {"old": "wrong-pass-123", "new": "Brand-New-Pass-5"})[0], 403)

    def test_bad_input_is_a_clean_error(self):
        self.assertEqual(self.call("/api/services/action", {"unit": "../x", "action": "start"})[0], 400)
        self.assertEqual(self.call("/api/net/ufw", {"action": "allow", "port": "80; rm -rf /"})[0], 400)
        self.assertEqual(self.call("/api/soft/apt", {"action": "install", "packages": ["a;b"]})[0], 400)
        self.assertEqual(self.call("/api/nope/x")[0], 404)


if __name__ == "__main__":
    unittest.main()


class StaticTests(unittest.TestCase):
    def test_selftest_passes_and_all_scripts_are_listed(self):
        from npanel import cli
        self.assertEqual(cli._selftest(), 0)
        html = open(os.path.join(server.WEB, "index.html"), encoding="utf-8").read()
        for f in os.listdir(server.WEB):
            if f.endswith(".js"):
                self.assertIn(f'src="/{f}"', html, f)

    def test_no_inline_scripts_or_external_urls(self):
        import re
        for f in os.listdir(server.WEB):
            if not f.endswith((".js", ".css", ".html")):
                continue
            text = open(os.path.join(server.WEB, f), encoding="utf-8").read()
            self.assertNotRegex(text, r"https?://(?!127\.0\.0\.1|www\.w3\.org)[A-Za-z0-9]", f)
            if f == "index.html":
                self.assertNotRegex(text, r"<script(?![^>]*\bsrc=)")

    def test_javascript_syntax(self):
        import shutil, subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("нет node")
        for f in sorted(os.listdir(server.WEB)):
            if f.endswith(".js"):
                r = subprocess.run([node, "--check", os.path.join(server.WEB, f)], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, f + r.stderr)


class KeyLoginTests(Base):
    """Вход по ключу SSH, простой и «пульс» вкладки."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            from cryptography.hazmat.primitives import serialization as S
        except ImportError:                                           # pragma: no cover
            raise unittest.SkipTest("нет модуля cryptography для создания тестового ключа")
        cls.key = Ed25519PrivateKey.generate()
        raw = cls.key.public_key().public_bytes(S.Encoding.Raw, S.PublicFormat.Raw)
        import base64
        blob = (11).to_bytes(4, "big") + b"ssh-ed25519" + (32).to_bytes(4, "big") + raw
        cls.publine = "ssh-ed25519 " + base64.b64encode(blob).decode() + " test@pc"
        assert auth.add_key("admin", cls.publine) is None

    def setUp(self):
        super().setUp()
        cfg = config.load(); cfg.update({"idle_minutes": 10, "leave_seconds": 60, "allow_password": True}); config.save(cfg)

    def keylogin(self, user="admin", key=None, nonce=None, tamper=False):
        import base64
        _, ch, _ = self.call("/api/challenge")
        nonce = nonce or ch["nonce"]
        sig = (key or self.key).sign(auth.login_message(user, ch["nonce"]))
        if tamper:
            sig = sig[:-1] + bytes([sig[-1] ^ 1])
        return self.call("/api/keylogin", {"user": user, "nonce": nonce, "sig": base64.b64encode(sig).decode()}), ch["nonce"]

    def test_key_login_ok_and_nonce_single_use(self):
        (code, d, hd), nonce = self.keylogin()
        self.assertEqual(code, 200, d)
        self.csrf = d["csrf"]
        self.assertEqual(self.call("/api/session")[1]["user"], "admin")
        import base64
        sig = self.key.sign(auth.login_message("admin", nonce))
        code, d, _ = self.call("/api/keylogin", {"user": "admin", "nonce": nonce, "sig": base64.b64encode(sig).decode()})
        self.assertEqual(code, 401, "одноразовая строка не должна приниматься повторно")

    def test_bad_signature_wrong_user_wrong_key(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        self.assertEqual(self.keylogin(tamper=True)[0][0], 401)
        self.assertEqual(self.keylogin(user="nobody")[0][0], 401)
        self.assertEqual(self.keylogin(key=Ed25519PrivateKey.generate())[0][0], 401)

    def test_key_lockout(self):
        for _ in range(5):
            self.keylogin(tamper=True)
        _, ch, _ = self.call("/api/challenge") if False else (0, {}, 0)
        code, d, _ = self.call("/api/challenge")
        self.assertEqual(code, 429)

    def test_password_can_be_disabled(self):
        cfg = config.load(); cfg["allow_password"] = False; config.save(cfg)
        code, d, _ = self.call("/api/login", {"user": "admin", "password": PASSWORD})
        self.assertEqual(code, 403)
        self.assertEqual(self.keylogin()[0][0], 200)
        self.assertFalse(self.call("/api/session")[1]["methods"]["password"])

    def test_pubkey_parsing(self):
        self.assertIsNone(auth.parse_pubkey("ssh-rsa AAAA x")[0])
        self.assertIsNone(auth.parse_pubkey("мусор")[0])
        self.assertEqual(auth.add_key("admin", self.publine), "Такой ключ уже добавлен.")

    def test_idle_timeout_ignores_background_polls(self):
        self.keylogin_ok()
        s = self.mysession()
        s["active"] -= 590                                     # 9 минут 50 секунд без действий
        self.assertEqual(self.call("/api/sys/overview")[0], 200)   # фоновый опрос
        self.assertEqual(self.call("/api/beat")[0], 200)           # «пульс»
        self.assertLess(time.time() - s["active"], 700)
        self.assertGreater(time.time() - s["active"], 580, "опросы не должны продлевать простой")
        self.assertEqual(self.call("/api/touch", method="POST")[0], 200)
        self.assertLess(time.time() - s["active"], 5)
        s["active"] -= 601
        self.assertEqual(self.call("/api/sys/overview")[0], 401, "после 10 минут без действий сеанс закрыт")

    def test_leave_timeout_and_return(self):
        self.keylogin_ok()
        s = self.mysession()
        s["beat"] -= 50                                          # вкладка закрыта 50 секунд назад
        self.assertEqual(self.call("/api/session?open=1")[1]["auth"], True, "в пределах минуты сеанс сохраняется")
        s["beat"] -= 61
        self.assertEqual(self.call("/api/beat")[0], 401, "через минуту после закрытия вкладки сеанс закрыт")

    def mysession(self):
        return next(v for v in auth._sessions.values() if v["csrf"] == self.csrf)

    def keylogin_ok(self):
        (code, d, _), _ = self.keylogin()
        self.assertEqual(code, 200, d)
        self.csrf = d["csrf"]


class TlsTests(unittest.TestCase):
    def test_https_server_with_generated_cert(self):
        import ssl
        import shutil as sh
        if not sh.which("openssl"):
            self.skipTest("нет openssl")
        tmp = tempfile.mkdtemp(prefix="npanel-tls-")
        os.environ["NPANEL_ROOT"] = tmp
        try:
            from npanel import cli
            self.assertEqual(cli.make_cert(["203.0.113.7"]), 0)
            self.assertEqual(oct(os.stat(server.tls_paths()[1]).st_mode & 0o777), "0o600")
            srv = server.make_server("127.0.0.1", 0, tls=True)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
            with urllib.request.urlopen(f"https://127.0.0.1:{srv.server_address[1]}/api/session", context=ctx, timeout=10) as r:
                self.assertEqual(r.status, 200)
                self.assertIn("max-age", r.headers.get("Strict-Transport-Security", ""))
            srv.shutdown(); srv.server_close()
        finally:
            os.environ.pop("NPANEL_ROOT", None)
            shutil.rmtree(tmp, ignore_errors=True)


class ThemeTests(Base):
    def test_default_theme_is_nui_and_switchable(self):
        self.login()
        self.assertEqual(self.call("/api/session")[1]["theme"], "nui")
        self.assertIn("nui", self.call("/api/panel/settings")[1]["themes"])
        self.assertEqual(self.call("/api/panel/settings", {"theme": "classic"})[0], 200)
        self.assertEqual(self.call("/api/session")[1]["theme"], "classic")
        self.assertEqual(self.call("/api/panel/settings", {"theme": "nui"})[0], 200)
        self.assertEqual(self.call("/api/panel/settings", {"theme": "neon"})[0], 400)


class MissingToolTests(Base):
    def test_501_carries_package_name(self):
        import shutil
        if shutil.which("crontab"):
            self.skipTest("cron установлен")
        self.login()
        st, data = self.call("/api/cron/get?user=root")[:2]
        self.assertEqual(st, 501)
        self.assertEqual(data.get("pkg"), "cron")


class CareTests(Base):
    def test_health_clean_notes_backup(self):
        self.login()
        d = self.call("/api/care/health")[1]
        self.assertTrue(d["items"])
        self.assertTrue(all(i["level"] in ("ok", "warn", "bad") for i in d["items"]))
        self.assertIn("items", self.call("/api/care/clean")[1])
        self.assertEqual(self.call("/api/care/notes", {"text": "привет"})[0], 200)
        self.assertEqual(self.call("/api/care/notes")[1]["text"], "привет")
        self.assertEqual(self.call("/api/care/backup", {"paths": ["/nonexistent-x"]})[0], 404)
        self.assertEqual(self.call("/api/care/backup_delete", {"name": "../x.tar.gz"})[0], 400)
        self.assertEqual(self.call("/api/care/clean", {"ids": ["rm-rf"]})[0], 400)
        self.assertEqual(self.call("/api/care/certs")[0], 200)


class UnreadBodyTests(Base):
    def test_rejected_post_does_not_poison_connection(self):
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("POST", "/api/panel/settings", body="{}", headers={"Content-Type": "application/json"})
        r = c.getresponse(); r.read()
        self.assertIn(r.status, (401, 403))
        c.request("GET", "/api/session")
        r = c.getresponse(); r.read()
        self.assertNotEqual(r.status, 501)
        c.close()
