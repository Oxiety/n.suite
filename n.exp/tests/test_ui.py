import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from ptydrive import drive  # noqa: E402

ROOT = os.path.normpath(os.path.join(HERE, "..", ".."))


DOWN, ENTER, ESC = "\x1b[B", "\r", "\x1b"


class UiTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.d, "docs"))
        with open(os.path.join(self.d, "readme.txt"), "w") as f:
            f.write("привет\n")
        with open(os.path.join(self.d, "длинное_имя_" + "ы" * 60 + ".log"), "w") as f:
            f.write("x")
        self.env = {"PYTHONPATH": f"{ROOT}/n.exp:{ROOT}/n.ui", "NEXP_TRASH": os.path.join(self.d, "_t")}

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def run_keys(self, keys, cols=100, rows=30):
        scr, _st, _ = drive(["python3", "-B", "-m", "nexp", self.d], keys, env=self.env, rows=rows, cols=cols)
        return scr

    def test_desktop_list(self):
        s = self.run_keys([])
        self.assertIn("docs", s); self.assertIn("readme.txt", s); self.assertIn("ПРАВА", s)

    def test_phone_shows_full_long_name(self):
        s = self.run_keys([], cols=36, rows=34).replace("\r", "").replace("\n", "").replace(" ", "")
        self.assertIn("ы" * 60, s)                      # длинное имя не обрезается
        self.assertIn("Ещё", self.run_keys([], cols=36, rows=34))   # все подсказки внизу видны

    def test_open_text_file_and_back(self):
        s = self.run_keys([DOWN, DOWN, ENTER])
        self.assertIn("привет", s)

    def test_help(self):
        self.assertIn("корзину", self.run_keys(["?"]))

    def test_delete_goes_to_trash(self):
        self.run_keys([DOWN, DOWN, "d", "y"])
        self.assertFalse(os.path.exists(os.path.join(self.d, "readme.txt")))
        self.assertTrue(os.path.isdir(os.path.join(self.d, "_t")))

    def test_make_dir(self):
        self.run_keys(["n", "d", "тест", ENTER])
        self.assertTrue(os.path.isdir(os.path.join(self.d, "тест")))


if __name__ == "__main__":
    unittest.main()
