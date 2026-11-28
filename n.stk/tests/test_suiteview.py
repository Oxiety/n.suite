"""Раздел n.suite и проверки служб набора. Ничего не трогает в системе (NSUITE_ROOT во временный каталог)."""
import os, shutil, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from stk import suiteview, doctor  # noqa: E402  (подтянет n.ui из репозитория)
from nui import suite              # noqa: E402


class SuiteViewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="stk-suite-")
        self._old = dict(os.environ)
        os.environ["NSUITE_ROOT"] = self.tmp
        os.environ.pop("NSUITE_ETC", None)

    def tearDown(self):
        os.environ.clear(); os.environ.update(self._old)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def install(self, base, pkg, ver):
        d = os.path.join(self.tmp, base, "current", pkg); os.makedirs(d)
        with open(os.path.join(d, "__init__.py"), "w") as f:
            f.write(f'__version__ = "{ver}"\n')

    def text(self):
        import re
        return re.sub(r"\x1b\[[0-9;]*m", "", "\n".join(suiteview.lines()))

    def test_lists_installed_and_missing_programs(self):
        self.install("opt/n-mail", "nmail", "1.0.0")
        t = self.text()
        self.assertRegex(t, r"● n\. mail\s+1\.0\.0")
        self.assertRegex(t, r"○ n\.bots\s+не установлена")
        self.assertIn("nsuite install bots", t)       # подсказка, как поставить недостающее
        self.assertNotIn("n.ui", t)                   # библиотека — не программа

    def test_shows_shared_config(self):
        suite.save_config({"domain": "example.org"})
        self.assertIn("domain: example.org", self.text())

    def test_doctor_checks_skip_services_when_sandboxed(self):
        # в песочнице (NSUITE_ROOT) systemctl не опрашивается: ложных тревог быть не должно
        self.install("opt/n-mail", "nmail", "1.0.0")
        self.assertEqual(suiteview.checks(), [])

    def test_doctor_reports_stopped_service(self):
        self.install("opt/n-mail", "nmail", "1.0.0")
        real = suite._unit_active
        suite._unit_active = lambda u: False
        try:
            res = suiteview.checks()
        finally:
            suite._unit_active = real
        self.assertEqual([r[0] for r in res], ["warn"])
        self.assertIn("не запущена", res[0][2])
        suite._unit_active = lambda u: u == "n-mail.service"
        try:
            res = suiteview.checks()
        finally:
            suite._unit_active = real
        self.assertEqual([r[0] for r in res], ["ok"])


if __name__ == "__main__":
    unittest.main()
