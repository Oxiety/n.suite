"""Тесты «сайтов из GitHub»: локальный git-репозиторий вместо GitHub, фейковый nginx, изолированный корень."""
import os, shutil, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("STK_NO_SUDO", "1")
os.environ["STK_ALLOW_LOCAL_REPO"] = "1"
os.environ["PATH"] = os.path.join(HERE, "fakebin") + os.pathsep + os.environ["PATH"]

sys.path.insert(0, HERE)
from ptydrive import drive                 # noqa: E402
from stk import core                       # noqa: E402
from stk.nginx import engine as E          # noqa: E402
from stk.nginx import gitsite as G         # noqa: E402

TMP = tempfile.mkdtemp(prefix="stk-git-")
REPO = tempfile.mkdtemp(prefix="stk-repo-")
GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")


def sh(*a, cwd=REPO):
    subprocess.run(["git", *a], cwd=cwd, env=GIT_ENV, check=True, capture_output=True)


def commit(files, msg, remove=()):
    for k, v in files.items():
        p = os.path.join(REPO, k)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as fh:
            fh.write(v)
    for r in remove:
        os.unlink(os.path.join(REPO, r))
    sh("add", "-A"); sh("commit", "-qm", msg)


class GitSiteTests(unittest.TestCase):
    def setUp(self):
        self._old = (core.ROOT, core.STATE_DIR, core.LOG_DIR, core.CONFIG_PATH)
        shutil.rmtree(TMP, ignore_errors=True); shutil.rmtree(REPO, ignore_errors=True)
        core.ROOT = TMP
        core.STATE_DIR, core.LOG_DIR, core.CONFIG_PATH = TMP + "/var/lib/n-vps-stk", TMP + "/var/log/n-vps-stk", TMP + "/etc/n-vps-stk/config.json"
        os.environ["STK_ROOT"] = TMP
        for d in ("etc/nginx/sites-available", "etc/nginx/sites-enabled", "var/log/nginx", "var/www"):
            os.makedirs(os.path.join(TMP, d))
        open(os.path.join(TMP, ".nginx-active"), "w").close()
        with open(os.path.join(TMP, ".ss"), "w") as fh:
            fh.write('tcp LISTEN 0 511 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=1,fd=3))\n')
        os.makedirs(REPO); sh("init", "-q", "-b", "main")
        commit({"index.html": "<h1>v1</h1>", "css/a.css": "a{}", "old.html": "old", ".github/x.yml": "ci", "README.md": "readme"}, "первый")
        self.root = os.path.join(TMP, "var/www/demo")

    def tearDown(self):
        core.ROOT, core.STATE_DIR, core.LOG_DIR, core.CONFIG_PATH = self._old

    def site(self):
        ok, msg = G.create_site("demo", REPO, "main", ["demo.example.com"])
        self.assertTrue(ok, msg)

    def read(self, rel):
        with open(os.path.join(self.root, rel)) as fh:
            return fh.read()

    def test_repo_validation(self):
        os.environ.pop("STK_ALLOW_LOCAL_REPO")
        try:
            self.assertEqual(G.normalize_repo("Oxiety/northling")[0], "https://github.com/Oxiety/northling.git")
            self.assertEqual(G.normalize_repo("https://github.com/a/b")[0], "https://github.com/a/b.git")
            for bad in ("", "-oops", "ext::sh -c id", "file:///etc", "/etc/passwd", "a b/c", "https://user:pw@github.com/a/b", "a/../b", "https://x/a b"):
                self.assertIsNone(G.normalize_repo(bad)[0], bad)
        finally:
            os.environ["STK_ALLOW_LOCAL_REPO"] = "1"
        self.assertIsNone(G.check_branch("main")); self.assertIsNone(G.check_branch("feature/x"))
        for bad in ("", "-x", "a..b", "a b", "x;y"):
            self.assertTrue(G.check_branch(bad), bad)
        self.assertEqual(G.PRESETS["northling"]["repo"], "Oxiety/northling")
        self.assertEqual(G.PRESETS["northling"]["domains"], ["northling.space"])

    def test_create_site_deploys_copy_without_git_files(self):
        self.site()
        self.assertEqual(self.read("index.html"), "<h1>v1</h1>")
        self.assertEqual(self.read("css/a.css"), "a{}")
        self.assertFalse(os.path.exists(os.path.join(self.root, ".github")))
        self.assertFalse(os.path.exists(os.path.join(self.root, ".git")))
        info = G.describe("demo")
        self.assertEqual(info["branch"], "main"); self.assertTrue(info["deployed"])

    def test_update_is_gentle_force_is_exact(self):
        self.site()
        with open(os.path.join(self.root, "uploads.txt"), "w") as fh:        # файл, созданный на сервере
            fh.write("mine")
        with open(os.path.join(self.root, "index.html"), "w") as fh:         # правка на сервере
            fh.write("hacked")
        commit({"index.html": "<h1>v2</h1>", "new.html": "n"}, "второй", remove=["old.html"])
        p, err = G.make_plan("demo")
        self.assertEqual((p.new, p.changed, p.removed), (["new.html"], ["index.html"], ["old.html"]))
        self.assertTrue(p.commits and "второй" in p.commits[0])
        self.assertEqual(self.read("index.html"), "hacked")                  # план ничего не применяет
        ok, msg = G.apply(p)
        self.assertTrue(ok, msg)
        self.assertEqual(self.read("index.html"), "<h1>v2</h1>"); self.assertEqual(self.read("new.html"), "n")
        self.assertFalse(os.path.exists(os.path.join(self.root, "old.html")))
        self.assertEqual(self.read("uploads.txt"), "mine")                   # чужое не тронуто
        p2, _ = G.make_plan("demo", force=True)
        self.assertEqual(p2.removed, ["uploads.txt"])
        self.assertTrue(G.apply(p2)[0])
        self.assertFalse(os.path.exists(os.path.join(self.root, "uploads.txt")))

    def test_already_up_to_date(self):
        self.site()
        p, _ = G.make_plan("demo")
        self.assertTrue(p.empty)

    def test_undo_restores_everything(self):
        self.site()
        with open(os.path.join(self.root, "uploads.txt"), "w") as fh:
            fh.write("mine")
        before = G.describe("demo")["deployed"]
        commit({"index.html": "<h1>v2</h1>", "new.html": "n"}, "второй", remove=["old.html"])
        self.assertTrue(G.apply(G.make_plan("demo", force=True)[0])[0])
        self.assertFalse(os.path.exists(os.path.join(self.root, "uploads.txt")))
        ok, msg = G.undo("demo")
        self.assertTrue(ok, msg)
        self.assertEqual(self.read("index.html"), "<h1>v1</h1>"); self.assertEqual(self.read("old.html"), "old")
        self.assertEqual(self.read("uploads.txt"), "mine")
        self.assertFalse(os.path.exists(os.path.join(self.root, "new.html")))
        self.assertEqual(G.describe("demo")["deployed"], before)
        self.assertFalse(G.undo("demo")[0])                                   # второй раз откатывать нечего
        p, _ = G.make_plan("demo")                                           # и обновление снова видит новую версию
        self.assertFalse(p.empty)

    def test_symlinks_in_repo_are_not_deployed(self):
        os.symlink("/etc/passwd", os.path.join(REPO, "passwd.txt"))
        sh("add", "-A"); sh("commit", "-qm", "ссылка")
        self.site()
        self.assertFalse(os.path.lexists(os.path.join(self.root, "passwd.txt")))

    def test_server_side_symlink_is_replaced_not_followed(self):
        self.site()
        os.unlink(os.path.join(self.root, "index.html"))
        os.symlink("/etc/passwd", os.path.join(self.root, "index.html"))
        p, _ = G.make_plan("demo")
        self.assertEqual(p.changed, ["index.html"])
        self.assertTrue(G.apply(p)[0])
        self.assertFalse(os.path.islink(os.path.join(self.root, "index.html")))
        self.assertEqual(self.read("index.html"), "<h1>v1</h1>")

    def test_failures_are_explained_and_change_nothing(self):
        self.site()
        before = self.read("index.html")
        ok, msg, _ = G.refresh("demo") if False else (True, "", "")
        G.link("demo", "/nonexistent/repo", "main")
        p, err = G.make_plan("demo")
        self.assertIsNone(p); self.assertTrue(err)
        self.assertEqual(self.read("index.html"), before)
        G.link("demo", REPO, "nope")
        p, err = G.make_plan("demo")
        self.assertIsNone(p); self.assertIn("ветк", err)

    def test_only_safe_static_sites(self):
        E.save_site(E.Site(name="app", file="", managed=True, type="proxy", domains=[], port=8081, upstream_port=3000), creating=True)
        self.assertFalse(G.link("app", REPO, "main")[0])
        self.assertFalse(G.link("ghost", REPO, "main")[0])
        for root in ("/etc/nginx", "/usr/share", "/var/www", "/var"):
            s = E.Site(name="x", file="", managed=True, type="static", root=root)
            self.assertTrue(G.root_error(s), root)

    def test_unlink_removes_state_keeps_site_files(self):
        self.site()
        G.unlink("demo")
        self.assertIsNone(G.describe("demo")); self.assertEqual(self.read("index.html"), "<h1>v1</h1>")
        self.assertFalse(os.path.exists(G._src("demo")))

    def test_executable_bit_and_modes(self):
        p = os.path.join(REPO, "run.sh")
        with open(p, "w") as fh:
            fh.write("#!/bin/sh\n")
        os.chmod(p, 0o755); sh("add", "-A"); sh("commit", "-qm", "x")
        self.site()
        self.assertEqual(oct(os.stat(os.path.join(self.root, "run.sh")).st_mode & 0o777), "0o755")
        self.assertEqual(oct(os.stat(os.path.join(self.root, "index.html")).st_mode & 0o777), "0o644")

    def test_audit_has_entries(self):
        self.site()
        log = open(os.path.join(core.LOG_DIR, "audit.log")).read()
        self.assertIn("сайт привязан к GitHub: demo", log); self.assertIn("обновлён demo", log)

    # — интерфейс и командная строка —
    def pty_env(self):
        return {"STK_ROOT": TMP, "STK_NO_SUDO": "1", "STK_ALLOW_LOCAL_REPO": "1", "PATH": os.environ["PATH"], "PYTHONPATH": os.path.dirname(HERE)}

    def test_cli_add_update_undo(self):
        from stk.nginx import cli as C
        import io, contextlib
        def run(*a):
            buf, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
                rc = C.main(list(a))
            return rc, buf.getvalue() + err.getvalue()
        rc, out = run("git", "add", "demo", REPO, "--domain", "demo.example.com")
        self.assertEqual(rc, 0, out); self.assertEqual(self.read("index.html"), "<h1>v1</h1>")
        commit({"index.html": "<h1>v2</h1>"}, "второй")
        rc, out = run("git", "status", "demo")
        self.assertEqual(rc, 0); self.assertIn("изменится 1", out); self.assertEqual(self.read("index.html"), "<h1>v1</h1>")
        rc, out = run("git", "update", "demo", "--force")
        self.assertEqual(rc, 1); self.assertIn("--yes", out)                   # без --yes принудительное не выполняется
        rc, out = run("git", "update", "demo")
        self.assertEqual(rc, 0, out); self.assertEqual(self.read("index.html"), "<h1>v2</h1>")
        rc, out = run("git", "undo", "demo")
        self.assertEqual(rc, 0, out); self.assertEqual(self.read("index.html"), "<h1>v1</h1>")
        rc, out = run("git", "list")
        self.assertIn("demo", out)

    def test_ui_update_flow(self):
        self.site()
        commit({"index.html": "<h1>v2</h1>"}, "второй")
        s, st, raw = drive(["python3", "-B", "-m", "stk", "sites"], ["u", 2.5], self.pty_env(), rows=34, cols=110)
        self.assertNotIn("Traceback", raw)
        self.assertIn("GitHub · demo", s); self.assertIn("Есть обновление", s); self.assertIn("Принудительно обновить", s)
        s, st, raw = drive(["python3", "-B", "-m", "stk", "sites"], ["u", 2.5, "u", 2.0, "y", 2.5], self.pty_env(), rows=34, cols=110)
        self.assertNotIn("Traceback", raw)
        self.assertEqual(self.read("index.html"), "<h1>v2</h1>", s)
        s, st, raw = drive(["python3", "-B", "-m", "stk", "sites"], ["u", 2.5, "z", 1.0, "y", 2.0], self.pty_env(), rows=34, cols=110)
        self.assertEqual(self.read("index.html"), "<h1>v1</h1>", s)           # «Отменить»

    def test_ui_phone_width(self):
        self.site()
        s, st, raw = drive(["python3", "-B", "-m", "stk", "sites"], ["u", 2.5], self.pty_env(), rows=24, cols=40)
        self.assertNotIn("Traceback", raw)
        for l in s.split("\n"):
            self.assertLessEqual(len(l.rstrip("\r")), 40, l)


if __name__ == "__main__":
    unittest.main()
