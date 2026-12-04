import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nui import term as ui  # noqa: E402


class WrapTests(unittest.TestCase):
    def test_wrap_fits_width_and_keeps_all_text(self):
        for text in ("короткий текст", "слово " * 30, "x" * 100, "\U0001F4DD " + "ы" * 70, "a\nb"):
            for w in (8, 20, 40):
                lines = ui.wrap(text, w)
                self.assertTrue(all(ui.vlen(x) <= w for x in lines), (text, w, lines))
                self.assertEqual("".join(lines).replace(" ", ""), text.replace(" ", "").replace("\n", ""))

    def test_icon_is_not_left_alone_before_long_name(self):
        lines = ui.wrap("\U0001F4DD " + "ы" * 70, 30)
        self.assertGreater(len(lines[0]), 2)

    def test_pack_hints_keeps_every_hint(self):
        hints = [("Enter", "открыть"), ("C", "Копировать"), ("X", "Вырезать"), ("V", "Вставить"), ("D", "В корзину"),
                 ("R", "Переименовать"), ("N", "Создать"), ("Esc", "назад")]
        rows = ui.pack_hints(hints, 36, True)
        self.assertGreater(len(rows), 1)
        self.assertEqual([h for r in rows for h in r], hints)
        for r in rows:
            self.assertLessEqual(sum(len(k) + 2 + 1 + len(lab) for k, lab in r) + 2 * (len(r) - 1), 36)


if __name__ == "__main__":
    unittest.main()


class AutoWidthTests(unittest.TestCase):
    def test_menu_grows_instead_of_wrapping(self):
        import re
        from nui import term as T

        class F:
            out = None
            crumbs = []
            title = "x"
            def size(self): return (120, 30)
            def render(self, x): F.out = x; raise KeyboardInterrupt
            def key(self, timeout=1): return "esc"
            def __getattr__(self, n): return lambda *a, **k: None
        items = [("u", "Обновить из GitHub", "подтянуть новые файлы сайта (Обновить / Принудительно / Отменить)")]
        try:
            T.menu(F(), "Действия", items, width=70)
        except KeyboardInterrupt:
            pass
        txt = re.sub(r"\x1b\[[0-9;?]*[a-zA-Z]", "", "\n".join(F.out) if isinstance(F.out, list) else str(F.out))
        self.assertIn("Обновить из GitHub  подтянуть новые файлы сайта (Обновить / Принудительно / Отменить)", txt)
