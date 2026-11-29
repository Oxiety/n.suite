"""Тесты интерфейса: мобильный режим (узкий экран), тапы, файрвол. Запуск: python3 -m unittest discover -s tests -v"""
import json, os, shutil, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, BASE)
from ptydrive import drive  # noqa: E402

TMP = tempfile.mkdtemp(prefix="stk-ui-")


def env():
    return {"STK_ROOT": TMP, "STK_NO_SUDO": "1", "PATH": HERE + "/fakebin:" + os.environ["PATH"], "PYTHONPATH": BASE}


def setup_root():
    shutil.rmtree(TMP, ignore_errors=True)
    for d in ("etc/nginx/sites-available", "etc/nginx/sites-enabled", "var/log/nginx"):
        os.makedirs(os.path.join(TMP, d))
    open(os.path.join(TMP, ".nginx-active"), "w").close()
    open(os.path.join(TMP, ".ss"), "w").write('tcp LISTEN 0 128 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=1,fd=3))\n')


def lines(screen):
    return [l for l in screen.split("\n")]


class MobileTests(unittest.TestCase):
    def setUp(self):
        setup_root()

    def test_narrow_menu_fits(self):
        s, st, raw = drive(["python3", "-B", "-m", "stk"], [], env(), rows=22, cols=40)
        self.assertNotIn("Traceback", raw)
        self.assertIn("\x1b[?1000h", raw)                      # тапы включены на узком экране
        for l in lines(s):
            self.assertLessEqual(len(l.rstrip("\r")), 40, l)
        self.assertIn("Меню", s)

    def test_desktop_has_no_mouse(self):
        s, st, raw = drive(["python3", "-B", "-m", "stk"], [], env(), rows=30, cols=110)
        self.assertNotIn("\x1b[?1000h", raw)
        self.assertIn("Simple ToolKit", s)

    def test_forced_mobile_flag_on_wide_screen(self):
        s, st, raw = drive(["python3", "-B", "-m", "stk", "--mobile"], [], env(), rows=30, cols=110)
        self.assertNotIn("Simple ToolKit", s)

    def test_tap_opens_menu_item(self):
        # баннер(1) + пустая(1) + рамка(1): первый пункт на y=6, второй (Сайты) на y=7
        s, st, raw = drive(["python3", "-B", "-m", "stk"], ["\x1b[<0;10;7M", 1.0], env(), rows=24, cols=44)
        self.assertIn("Сайты", s.split("\n")[0])

    def test_footer_tap_is_keypress(self):
        s, st, raw = drive(["python3", "-B", "-m", "stk.nginx"], [1.0, "\x1b[<0;18;24M", 0.8], env(), rows=24, cols=44)
        self.assertIn("Новый сайт", s)                           # тап по «N Новый сайт» открыл мастер


class FirewallTests(unittest.TestCase):
    def setUp(self):
        setup_root()
        os.environ.update(env())
        for m in [m for m in sys.modules if m.startswith("stk")]:
            del sys.modules[m]

    def test_ssh_protection_and_rules(self):
        from stk import firewall as F
        self.assertEqual(F.ssh_ports(), [22])
        self.assertIsNone(F.port_allowed(80))                    # ufw выключен — ограничений нет
        self.assertFalse(F.add_rule("deny", "22", "tcp", "").ok)  # блокировка SSH запрещена
        self.assertTrue(F.add_rule("allow", "22", "tcp", "").ok)
        self.assertTrue(F.set_enabled(True).ok)
        self.assertTrue(F.port_allowed(22))
        self.assertFalse(F.port_allowed(8080))
        self.assertTrue(F.add_rule("allow", "8080", "tcp", "203.0.113.5").ok)
        rules = F.status()["rules"]
        self.assertTrue(any(r["from"] == "203.0.113.5" for r in rules))

    def test_validators(self):
        from stk import firewall as F
        self.assertIsNone(F.validate_port("8080"))
        self.assertIsNone(F.validate_port("6000:6010"))
        self.assertIsNotNone(F.validate_port("70000"))
        self.assertIsNotNone(F.validate_port("80; rm -rf /"))
        self.assertIsNone(F.validate_source("203.0.113.0/24"))
        self.assertIsNotNone(F.validate_source("not-an-ip"))
        self.assertEqual(F.build_rule_cmd("allow", "80", "tcp", ""), ["ufw", "allow", "80/tcp"])


if __name__ == "__main__":
    unittest.main()


class PermsUiTests(unittest.TestCase):
    def setUp(self):
        setup_root()
        self.proj = os.path.join(TMP, "work", "proj")
        os.makedirs(os.path.join(self.proj, "sub"))

    def test_tree_opens_at_path_and_shows_owner_and_mode(self):
        s, st, raw = drive(["python3", "-B", "-m", "stk", "perms", self.proj], [], env(), rows=30, cols=110)
        self.assertNotIn("Traceback", raw)
        self.assertIn("proj", s); self.assertIn("sub", s); self.assertIn("rwx", s)

    def test_tree_fits_phone_screen(self):
        s, st, raw = drive(["python3", "-B", "-m", "stk", "perms", self.proj], [], env(), rows=22, cols=40)
        self.assertNotIn("Traceback", raw)
        for l in lines(s):
            self.assertLessEqual(len(l.rstrip("\r")), 40, l)

    def test_enter_opens_editor_or_asks_for_root(self):
        s, st, raw = drive(["python3", "-B", "-m", "stk", "perms", self.proj], ["\r"], env(), rows=30, cols=110)
        self.assertNotIn("Traceback", raw)
        self.assertTrue("Дать доступ человеку" in s or "администратора" in s)

    def test_main_menu_has_perms_item(self):
        s, st, raw = drive(["python3", "-B", "-m", "stk"], ["p"], env(), rows=30, cols=110)
        self.assertNotIn("Traceback", raw)
        self.assertIn("Куда нужен доступ", s)

    @unittest.skipUnless(os.geteuid() == 0, "мастер прав доступен только root")
    def test_preset_flow_changes_mode_end_to_end(self):
        os.chmod(self.proj, 0o755)
        keys = ["\r", "p", "\r", "\r", "y", 1.5, "\r"]     # правка → «Готовый режим» → «Только хозяин» → «Только эту папку» → подтвердить
        s, st, raw = drive(["python3", "-B", "-m", "stk", "perms", self.proj], keys, env(), rows=40, cols=120)
        self.assertNotIn("Traceback", raw)
        self.assertEqual(oct(os.stat(self.proj).st_mode & 0o777), "0o700", s)
