import os
import shutil
import sys
import tarfile
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "n.ui"))

from nexp import fs  # noqa: E402


class FsTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.environ["NEXP_TRASH"] = os.path.join(self.d, "_trash")
        self.root = os.path.join(self.d, "w")
        os.mkdir(self.root)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def w(self, name, text="x"):
        p = os.path.join(self.root, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
        return p

    def test_list_sorting_and_hidden(self):
        self.w("b.txt", "12345"); self.w("a.txt"); self.w(".hid"); os.mkdir(os.path.join(self.root, "zdir"))
        self.assertEqual([e.name for e in fs.list_dir(self.root)], ["zdir", "a.txt", "b.txt"])
        self.assertIn(".hid", [e.name for e in fs.list_dir(self.root, hidden=True)])
        self.assertEqual([e.name for e in fs.list_dir(self.root, sort="size", reverse=True)][1], "b.txt")

    def test_missing_dir_gives_russian_error(self):
        with self.assertRaises(fs.FsError) as cm:
            fs.list_dir(os.path.join(self.root, "нет"))
        self.assertIn("Не найдено", str(cm.exception))

    def test_names_validation(self):
        for bad in ("", " ", ".", "..", "a/b", "x" * 300):
            with self.assertRaises(fs.FsError, msg=bad):
                fs.validate_name(bad)
        self.assertEqual(fs.validate_name(" ok "), "ok")

    def test_copy_does_not_overwrite(self):
        a = self.w("a.txt", "A")
        dst = fs.copy(a, self.root)
        self.assertEqual(os.path.basename(dst), "a (копия).txt")
        self.assertEqual(os.path.basename(fs.copy(a, self.root)), "a (копия 2).txt")
        with open(a) as f:
            self.assertEqual(f.read(), "A")

    def test_copy_dir_into_itself_refused(self):
        os.mkdir(os.path.join(self.root, "p")); sub = os.path.join(self.root, "p", "q"); os.mkdir(sub)
        with self.assertRaises(fs.FsError):
            fs.copy(os.path.join(self.root, "p"), sub)
        with self.assertRaises(fs.FsError):
            fs.move(os.path.join(self.root, "p"), sub)

    def test_move_and_rename(self):
        a = self.w("a.txt"); os.mkdir(os.path.join(self.root, "d"))
        m = fs.move(a, os.path.join(self.root, "d"))
        self.assertTrue(os.path.isfile(m) and not os.path.exists(a))
        r = fs.rename(m, "z.txt")
        self.assertTrue(r.endswith("z.txt"))
        self.w("d/q.txt")
        with self.assertRaises(fs.FsError):
            fs.rename(r, "q.txt")

    def test_protected_paths(self):
        for p in ("/", "/etc", "/usr", os.path.expanduser("~")):
            with self.assertRaises(fs.FsError, msg=p):
                fs.delete_forever(p)
            with self.assertRaises(fs.FsError, msg=p):
                fs.to_trash(p)
            with self.assertRaises(fs.FsError, msg=p):
                fs.rename(p, "x")

    def test_trash_roundtrip(self):
        a = self.w("a.txt", "keep")
        fs.to_trash(a)
        self.assertFalse(os.path.exists(a))
        items = fs.trash_list()
        self.assertEqual(len(items), 1)
        back = fs.restore(items[0])
        self.assertEqual(back, a)
        with open(a) as f:
            self.assertEqual(f.read(), "keep")
        self.assertEqual(fs.trash_list(), [])

    def test_trash_restore_conflict_keeps_both(self):
        a = self.w("a.txt", "old")
        fs.to_trash(a)
        self.w("a.txt", "new")
        back = fs.restore(fs.trash_list()[0])
        self.assertNotEqual(back, a)
        with open(a) as f:
            self.assertEqual(f.read(), "new")

    def test_empty_trash(self):
        fs.to_trash(self.w("a.txt")); fs.to_trash(self.w("b.txt"))
        self.assertEqual(fs.empty_trash(), 2)
        self.assertEqual(fs.trash_list(), [])

    def test_zip_roundtrip_and_traversal(self):
        self.w("docs/a.txt", "A"); self.w("docs/sub/b.txt", "B")
        z = fs.make_archive([os.path.join(self.root, "docs")], self.root, "docs", "zip")
        self.assertTrue(z.endswith(".zip"))
        out = fs.extract(z, self.root)
        with open(os.path.join(out, "docs", "sub", "b.txt")) as f:
            self.assertEqual(f.read(), "B")
        evil = os.path.join(self.root, "evil.zip")
        with zipfile.ZipFile(evil, "w") as zf:
            zf.writestr("../outside.txt", "x")
        with self.assertRaises(fs.FsError):
            fs.extract(evil, self.root)
        self.assertFalse(os.path.exists(os.path.join(self.d, "outside.txt")))
        self.assertFalse(os.path.exists(os.path.join(self.root, "evil")), "пустая папка после отказа должна убираться")

    def test_tar_roundtrip_and_traversal(self):
        self.w("t/a.txt", "A")
        t = fs.make_archive([os.path.join(self.root, "t")], self.root, "t", "tgz")
        self.assertTrue(t.endswith(".tar.gz"))
        out = fs.extract(t, self.root)
        self.assertTrue(os.path.isfile(os.path.join(out, "t", "a.txt")))
        evil = os.path.join(self.root, "evil.tar")
        with tarfile.open(evil, "w") as tf:
            info = tarfile.TarInfo("../../escape.txt"); info.size = 0
            import io
            tf.addfile(info, io.BytesIO(b""))
        with self.assertRaises(fs.FsError):
            fs.extract(evil, self.root)

    def test_presets(self):
        d = os.path.join(self.root, "site"); os.mkdir(d); f = self.w("site/i.html")
        self.assertEqual(fs.apply_preset(d, "private", True), 2)
        self.assertEqual(os.stat(d).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(f).st_mode & 0o777, 0o600)
        fs.apply_preset(d, "shared", True)
        self.assertEqual(os.stat(f).st_mode & 0o777, 0o644)
        with self.assertRaises(fs.FsError):
            fs.apply_preset(d, "nope", False)

    def test_read_text_binary_and_big(self):
        self.assertIsNone(fs.read_text(self.w("b.bin", "a\0b")))
        big = fs.read_text(self.w("big.txt", "строка\n" * 200000), limit=1000)
        self.assertIn("файл больше", big[-1])

    def test_human_size(self):
        self.assertEqual(fs.human_size(0), "0 Б")
        self.assertEqual(fs.human_size(1536), "1.5 КБ")
        self.assertEqual(fs.human_size(1024 ** 2), "1 МБ")

    def test_info_and_tree_size(self):
        self.w("d/a", "12345"); self.w("d/s/b", "123")
        size, files, full = fs.tree_size(os.path.join(self.root, "d"))
        self.assertEqual((size, files, full), (8, 2, True))
        lines = fs.info_lines(fs.entry_of(os.path.join(self.root, "d")))
        self.assertTrue(any("файлов: 2" in x for x in lines))

    def test_symlink_entries(self):
        a = self.w("a.txt")
        os.symlink(a, os.path.join(self.root, "ln")); os.symlink("/nonexistent", os.path.join(self.root, "bad"))
        es = {e.name: e for e in fs.list_dir(self.root)}
        self.assertTrue(es["ln"].is_link and not es["ln"].broken)
        self.assertTrue(es["bad"].broken)
        self.assertEqual(es["ln"].kind, "link")


if __name__ == "__main__":
    unittest.main()
