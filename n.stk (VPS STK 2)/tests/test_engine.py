"""Автотесты движка dummy-nginx в изолированном корне с фейковым nginx.
Запуск:  python3 -m unittest discover -s tests -v   (из каталога проекта)
"""
import os, sys, tempfile, unittest, shutil

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix="stk-test-")
os.environ["STK_ROOT"] = TMP
os.environ["STK_NO_SUDO"] = "1"
os.environ["PATH"] = os.path.join(HERE, "fakebin") + os.pathsep + os.environ["PATH"]

from stk import core                      # noqa: E402
from stk.nginx import engine as E         # noqa: E402


class EngineTests(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(TMP, ignore_errors=True)
        for d in ("etc/nginx/sites-available", "etc/nginx/sites-enabled", "var/log/nginx", "var/www"):
            os.makedirs(os.path.join(TMP, d))
        open(os.path.join(TMP, ".nginx-active"), "w").close()
        open(os.path.join(TMP, ".ss"), "w").write(
            'tcp LISTEN 0 511 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=1,fd=3))\n')

    def site(self, **kw):
        base = dict(name="demo", file="", managed=True, type="static", domains=["demo.example.com"], port=80,
                    root="/var/www/demo")
        base.update(kw)
        return E.Site(**base)

    def test_validators(self):
        self.assertIsNone(E.validate_name("blog"))
        self.assertIsNotNone(E.validate_name("Bad Name"))
        self.assertIsNotNone(E.validate_domains("exa mple;.com"))
        self.assertIsNotNone(E.validate_path("/etc"))
        self.assertIsNotNone(E.validate_path("/var/www/a b"))
        self.assertIsNone(E.validate_path("/var/www/site"))
        self.assertIsNotNone(E.validate_port("70000"))

    def test_create_start_stop_delete(self):
        out = E.save_site(self.site(), start=True, creating=True)
        self.assertTrue(out.ok, out.detail)
        s = E.get_site("demo")
        self.assertTrue(s.managed and s.enabled and not s.custom)
        self.assertTrue(os.path.exists(os.path.join(TMP, "var/www/demo/index.html")))
        self.assertTrue(E.set_enabled("demo", False).ok)
        self.assertFalse(E.get_site("demo").enabled)
        self.assertTrue(E.set_enabled("demo", True).ok)
        self.assertTrue(E.delete_site("demo").ok)
        self.assertIsNone(E.get_site("demo"))
        self.assertTrue(E.list_backups("demo"))

    def test_domain_and_port_conflicts(self):
        self.assertTrue(E.save_site(self.site(), creating=True).ok)
        dup = E.save_site(self.site(name="dup", root="/var/www/dup"), creating=True)
        self.assertFalse(dup.ok)
        busy = E.save_site(self.site(name="ssh", domains=[], port=22, root="/var/www/ssh"), creating=True)
        self.assertFalse(busy.ok)
        loop = E.save_site(self.site(name="loop", type="proxy", port=8080, upstream_port=8080, domains=[]), creating=True)
        self.assertFalse(loop.ok)

    def test_raw_edit_rollback(self):
        E.save_site(self.site(), creating=True)
        s = E.get_site("demo")
        before = core.read_text(s.file)
        out = E.write_raw("demo", before + "\nBROKEN_DIRECTIVE;\n")
        self.assertFalse(out.ok)
        self.assertEqual(core.read_text(s.file), before)
        self.assertTrue(E.write_raw("demo", before + "\n# note\n").ok)
        self.assertTrue(E.get_site("demo").custom)

    def test_stopped_site_validation(self):
        E.save_site(self.site(), start=False, creating=True)
        s = E.get_site("demo")
        self.assertFalse(s.enabled)
        bad = E.write_raw("demo", core.read_text(s.file) + "\nBROKEN_DIRECTIVE;\n")
        self.assertFalse(bad.ok)

    def test_free_port_skips_used(self):
        open(os.path.join(TMP, ".ss"), "a").write('tcp LISTEN 0 1 127.0.0.1:8001 0.0.0.0:* users:(("x",pid=2,fd=3))\n')
        self.assertEqual(E.free_port(), 8002)

    def test_foreign_config_untouched(self):
        p = os.path.join(TMP, "etc/nginx/sites-available/legacy")
        open(p, "w").write("server { listen 8081; server_name _; location / { proxy_pass http://127.0.0.1:3000; } }\n")
        os.symlink("../sites-available/legacy", os.path.join(TMP, "etc/nginx/sites-enabled/legacy"))
        s = E.get_site("legacy")
        self.assertFalse(s.managed)
        self.assertTrue(s.enabled)
        self.assertEqual(s.upstream_port, 3000)
        self.assertFalse(E.save_site(self.site(name="legacy"), creating=False).ok)


if __name__ == "__main__":
    unittest.main()
