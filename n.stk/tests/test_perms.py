"""Тесты раздела «Права»: объяснения, планы, защита системных папок, снимки и откат, дерево."""
import os, shutil, stat, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix="stk-perms-")

from stk import perms                                    # noqa: E402
perms.SNAP_DIR = os.path.join(TMP, "undo")               # свой каталог снимков — не трогаем окружение других тестов


def mode(p):
    return stat.S_IMODE(os.stat(p).st_mode)


class PermsTests(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(TMP, ignore_errors=True)
        self.d = os.path.join(TMP, "work", "proj")
        os.makedirs(os.path.join(self.d, "sub"))
        for f in ("a.txt", "sub/b.txt"):
            open(os.path.join(self.d, f), "w").write("x")
        os.chmod(os.path.join(self.d, "a.txt"), 0o644)
        os.chmod(os.path.join(self.d, "sub", "b.txt"), 0o755)       # этот был запускаемым
        os.chmod(self.d, 0o755)

    def test_explain_uses_words_not_only_digits(self):
        t = "\n".join(perms.explain(perms.Info(self.d)))
        self.assertIn("Хозяин", t); self.assertIn("Гости", t); self.assertIn("заходить внутрь", t); self.assertIn("rwxr-xr-x", t)

    def test_dir_read_without_enter_is_explained(self):
        self.assertIn("зайти не может", perms.bit_words("r", True))
        self.assertIn("запускать", perms.bit_words("rwx", False))

    def test_private_preset_recursive_keeps_files_non_exec_unless_they_were(self):
        plan = perms.plan_mode(self.d, 0o700, 0o600, True, "Только хозяин")
        self.assertIn("chmod -R u=rwX,g=,o=", plan.cmds[0])
        ok, msgs, snap = perms.execute(plan)
        self.assertTrue(ok, msgs); self.assertTrue(snap)
        self.assertEqual(mode(self.d), 0o700); self.assertEqual(mode(os.path.join(self.d, "sub")), 0o700)
        self.assertEqual(mode(os.path.join(self.d, "a.txt")), 0o600)               # не был запускаемым — не стал
        self.assertEqual(mode(os.path.join(self.d, "sub", "b.txt")), 0o700)        # был — остался (только хозяину)

    def test_undo_restores_everything(self):
        before = {p: mode(p) for p in perms.walk(self.d, True)}
        ok, _m, snap = perms.execute(perms.plan_mode(self.d, 0o700, 0o600, True, "x"))
        self.assertTrue(ok)
        ok2, msg = perms.undo(snap)
        self.assertTrue(ok2, msg)
        self.assertEqual({p: mode(p) for p in perms.walk(self.d, True)}, before)
        self.assertEqual(perms.snapshots()[0]["id"], snap)

    def test_non_recursive_touches_only_target(self):
        perms.execute(perms.plan_mode(self.d, 0o750, 0o640, False, "x"))
        self.assertEqual(mode(self.d), 0o750); self.assertEqual(mode(os.path.join(self.d, "a.txt")), 0o644)

    def test_special_bits_preserved(self):
        os.chmod(self.d, 0o1755)
        perms.execute(perms.plan_mode(self.d, 0o700, 0o600, False, "x"))
        self.assertEqual(mode(self.d), 0o1700)

    def test_symlinks_are_not_followed(self):
        outside = os.path.join(TMP, "outside.txt"); open(outside, "w").write("x"); os.chmod(outside, 0o644)
        os.symlink(outside, os.path.join(self.d, "link"))
        perms.execute(perms.plan_mode(self.d, 0o700, 0o600, True, "x"))
        self.assertEqual(mode(outside), 0o644)

    def test_guard_blocks_system_places(self):
        self.assertEqual(perms.guard("/", False)[0], "block")
        self.assertEqual(perms.guard("/etc", False)[0], "block")
        self.assertEqual(perms.guard("/usr/bin", True)[0], "block")
        self.assertEqual(perms.guard("/home", False)[0], "block")
        self.assertEqual(perms.guard("/etc/nginx", False)[0], "danger")
        self.assertEqual(perms.guard("/var/www/site", True)[0], "ok")
        ok, msgs, snap = perms.execute(perms.plan_mode("/usr", 0o777, 0o666, True, "x"))
        self.assertFalse(ok); self.assertIsNone(snap)

    def test_open_preset_warns(self):
        p = perms.plan_mode(self.d, 0o777, 0o666, False, "x")
        self.assertTrue(p.warn)
        self.assertFalse(perms.plan_mode(self.d, 0o700, 0o600, False, "x").warn)

    def test_acl_plan_shows_commands_and_levels(self):
        p = perms.plan_acl(self.d, "vasya", "user", "rwX", True)
        self.assertEqual(p.cmds[0], f"setfacl -R -m u:vasya:rwX {self.d}")
        self.assertIn("-d -m u:vasya:rwX", p.cmds[1])
        self.assertIn("смотреть и менять", p.words[0])

    def test_owner_plan_text(self):
        p = perms.plan_owner(self.d, "bob", "staff", True)
        self.assertEqual(p.cmds[0], f"chown -R bob:staff {self.d}")

    def test_paths_with_spaces_are_quoted(self):
        sp = os.path.join(TMP, "my dir"); os.makedirs(sp)
        self.assertIn("'" + sp + "'", perms.plan_mode(sp, 0o700, 0o600, False, "x").cmds[0])

    def test_snapshot_limit_disables_undo(self):
        old = perms.SNAP_LIMIT; perms.SNAP_LIMIT = 2
        try:
            ok, _m, snap = perms.execute(perms.plan_mode(self.d, 0o700, 0o600, True, "x"))
            self.assertTrue(ok); self.assertIsNone(snap)
        finally:
            perms.SNAP_LIMIT = old

    def test_undo_rejects_path_tricks(self):
        self.assertFalse(perms.undo("../../etc/passwd")[0])

    def test_tree_expands_to_target_and_hides_dotfiles(self):
        open(os.path.join(self.d, ".hidden"), "w").close()
        root = perms.Node(TMP, 0)
        perms.ancestors_open(root, self.d, False)
        names = [n.name for n in perms.flatten(root)]
        self.assertIn("proj", names); self.assertIn("a.txt", names); self.assertNotIn(".hidden", names)
        perms.ancestors_open(root, self.d, True)
        perms.load_kids(next(n for n in perms.flatten(root) if n.name == "proj"), True)
        self.assertIn(".hidden", [n.name for n in perms.flatten(root)])

    def test_tree_marks_unreadable_dir(self):
        if os.geteuid() == 0:
            self.skipTest("root читает всё")
        sec = os.path.join(self.d, "secret"); os.makedirs(sec); os.chmod(sec, 0)
        try:
            n = perms.Node(sec, 1); perms.load_kids(n, False)
            self.assertIn("нет доступа", n.err)
        finally:
            os.chmod(sec, 0o700)

    def test_plain_show(self):
        self.assertEqual(perms.plain(self.d), 0)
        self.assertEqual(perms.plain("/нет/такого"), 1)


if __name__ == "__main__":
    unittest.main()
