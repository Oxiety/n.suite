"""Тесты менеджера набора. Запуск: python3 -m unittest discover -s tests
Ничего не ставят в систему: все пути сдвинуты в временный каталог (NSUITE_ROOT / NSUITE_ETC)."""
import io, json, os, re, shutil, subprocess, sys, tempfile, unittest
from contextlib import redirect_stdout, redirect_stderr

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(HERE)
REPO = os.path.dirname(CORE)
sys.path.insert(0, CORE)
sys.path.insert(0, os.path.join(REPO, "n.ui"))
sys.path.insert(0, HERE)

from nui import suite                      # noqa: E402
from nsuite import cli, installer, sources  # noqa: E402
from ptydrive import drive                 # noqa: E402


def make_fake_repo(root, fail=()):
    """Мини-репозиторий по манифесту: у каждой программы install.sh, который пишет своё имя в журнал."""
    log = os.path.join(root, "calls.log")
    for cid, c in suite.components().items():
        pkg = os.path.join(root, c["pkgpath"])
        os.makedirs(pkg, exist_ok=True)
        with open(os.path.join(pkg, "__init__.py"), "w") as f:
            f.write('__version__ = "9.9.9"\n')
        if c.get("kind") == "lib":
            continue
        for name in ("install.sh", "uninstall.sh"):
            with open(os.path.join(root, c["dir"], name), "w") as f:
                code = 3 if (name == "install.sh" and cid in fail) else 0
                f.write(f'#!/usr/bin/env bash\necho "{cid} {name} $*" >> "{log}"\nexit {code}\n')
    return log


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nsuite-")
        self._old = dict(os.environ)
        os.environ["NSUITE_ROOT"] = os.path.join(self.tmp, "root")
        os.environ.pop("NSUITE_ETC", None)
        os.environ.pop("NSUITE_REPO", None)

    def tearDown(self):
        os.environ.clear(); os.environ.update(self._old)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()


class ManifestTests(Env):
    def test_resolve_puts_dependencies_first_and_dedupes(self):
        self.assertEqual(suite.resolve(["mail", "bots"]), ["ui", "mail", "proxy", "bots"])
        self.assertEqual(suite.resolve(["mail", "mail"]), ["ui", "mail"])
        with self.assertRaises(KeyError):
            suite.resolve(["nope"])

    def test_manifest_matches_the_repository(self):
        """Манифест не должен расходиться с реальными папками, версиями и установщиками."""
        for cid, c in suite.components().items():
            self.assertTrue(os.path.isdir(os.path.join(REPO, c["dir"])), cid)
            self.assertRegex(suite.source_version(REPO, cid), r"^\d+\.\d+\.\d+$", cid)
            if c.get("kind") == "lib":
                continue
            for name in ("install.sh", "uninstall.sh"):
                path = os.path.join(REPO, c["dir"], name)
                self.assertTrue(os.access(path, os.X_OK), f"{path} без права на исполнение")
            with open(os.path.join(REPO, c["dir"], "install.sh"), encoding="utf-8") as f:
                text = f.read()
            self.assertIn(c["base"], text, f"{cid}: base {c['base']} не совпал с install.sh")
            for b in c["bins"]:
                self.assertIn(b, text, f"{cid}: лаунчер {b} не найден в install.sh")
            self.assertIn("NUI_SRC", text, f"{cid}: установщик не кладёт n.ui в релиз")
            self.assertNotRegex(text, r'(?m)^VERSION="\d', f"{cid}: версия зашита в install.sh, а не читается из пакета")

    def test_every_app_version_is_single_sourced(self):
        for cid, c in suite.components().items():
            with open(os.path.join(REPO, c["pkgpath"], "__init__.py"), encoding="utf-8") as f:
                init = f.read()
            self.assertEqual(len(re.findall(r'^__version__\s*=', init, re.M)), 1, cid)


class PlanTests(Env):
    def setUp(self):
        super().setUp()
        self.repo = os.path.join(self.tmp, "repo"); os.makedirs(self.repo)
        self.log = make_fake_repo(self.repo)

    def test_plan_install_vs_update(self):
        plan = installer.make_plan(["mail"], repo=self.repo)
        self.assertEqual([(s.id, s.action) for s in plan], [("ui", "bundled"), ("mail", "install")])
        base = os.path.join(os.environ["NSUITE_ROOT"], "opt/n-mail/current/nmail")
        os.makedirs(base)
        with open(os.path.join(base, "__init__.py"), "w") as f:
            f.write('__version__ = "1.0.0"\n')
        plan = installer.make_plan(["mail"], repo=self.repo)
        self.assertEqual(plan[-1].action, "update")
        self.assertEqual(plan[-1].cur_version, "1.0.0")
        self.assertEqual(plan[-1].src_version, "9.9.9")

    def test_only_changed_skips_current_versions(self):
        base = os.path.join(os.environ["NSUITE_ROOT"], "opt/n-mail/current/nmail")
        os.makedirs(base)
        with open(os.path.join(base, "__init__.py"), "w") as f:
            f.write('__version__ = "9.9.9"\n')
        plan = installer.make_plan(["mail"], repo=self.repo, only_changed=True)
        self.assertFalse(any(s.runs for s in plan))

    def test_options_and_errors(self):
        plan = installer.make_plan(["mail"], ["mail:no-service"], repo=self.repo)
        self.assertEqual(plan[-1].args, ["--no-service"])
        with self.assertRaises(installer.PlanError):
            installer.make_plan(["mail"], ["mail:nope"], repo=self.repo)
        with self.assertRaises(installer.PlanError):
            installer.make_plan(["mail"], ["mail"], repo=self.repo)
        with self.assertRaises(installer.PlanError):
            installer.make_plan(["wat"], repo=self.repo)

    def test_needed_dirs_for_partial_download(self):
        self.assertEqual(installer.needed_dirs(["mail"]), ["n.ui", "n.core", "n.mail"])
        self.assertEqual(installer.needed_dirs(["bots", "stk"]), ["n.ui", "n.core", "n.proxy", "n.bots", "n.stk"])


class RunTests(Env):
    def setUp(self):
        super().setUp()
        self.repo = os.path.join(self.tmp, "repo"); os.makedirs(self.repo)

    def test_installs_in_order_and_registers(self):
        log = make_fake_repo(self.repo)
        plan = installer.make_plan(["mail", "bots"], ["mail:no-service"], repo=self.repo)
        self.assertTrue(installer.run_plan(plan, repo=self.repo, log=lambda s: None))
        with open(log) as f:
            self.assertEqual(f.read().split("\n")[:-1], ["mail install.sh --no-service", "bots install.sh "])
        self.assertEqual(set(suite.registry()), {"mail", "bots"})
        self.assertEqual(suite.registry()["mail"]["version"], "9.9.9")

    def test_stops_at_first_failure(self):
        log = make_fake_repo(self.repo, fail=("mail",))
        plan = installer.make_plan(["mail", "bots"], repo=self.repo)
        msgs = []
        self.assertFalse(installer.run_plan(plan, repo=self.repo, log=msgs.append))
        with open(log) as f:
            self.assertEqual(f.read().split("\n")[:-1], ["mail install.sh "])   # bots даже не запускался
        self.assertEqual(suite.registry(), {})
        self.assertTrue(any("ошибк" in m for m in msgs))

    def test_missing_sources_fail_before_anything_runs(self):
        log = make_fake_repo(self.repo)
        shutil.rmtree(os.path.join(self.repo, "n.bots"))
        plan = installer.make_plan(["mail", "bots"], repo=self.repo)
        self.assertFalse(installer.run_plan(plan, repo=self.repo, log=lambda s: None))
        self.assertFalse(os.path.exists(log))

    def test_remove_unregisters(self):
        log = make_fake_repo(self.repo)
        suite.register("mail", "9.9.9")
        self.assertTrue(installer.remove(["mail", "ui"], purge=True, repo=self.repo, log=lambda s: None))
        with open(log) as f:
            self.assertIn("mail uninstall.sh --purge", f.read())
        self.assertEqual(suite.registry(), {})


class DetectAndConfigTests(Env):
    def test_finds_hand_installed_programs_without_registry(self):
        root = os.environ["NSUITE_ROOT"]
        for base, pkg, ver in (("opt/n-mail", "nmail", "1.0.0"), ("opt/n-vps-stk", "stk", "2.0.1")):
            d = os.path.join(root, base, "current", pkg); os.makedirs(d)
            with open(os.path.join(d, "__init__.py"), "w") as f:
                f.write(f'__version__ = "{ver}"\n')
        st = suite.detect()
        self.assertEqual((st["mail"].installed, st["mail"].version), (True, "1.0.0"))
        self.assertEqual((st["stk"].installed, st["stk"].version), (True, "2.0.1"))
        self.assertFalse(st["bots"].installed)
        self.assertTrue(st["ui"].installed)

    def test_shared_config_roundtrip_and_garbage(self):
        self.assertEqual(suite.config(), {})
        suite.save_config({"domain": "example.com", "admin": "admin"})
        self.assertEqual(suite.config()["domain"], "example.com")
        with open(suite.config_path(), "w") as f:
            f.write("{не json")
        self.assertEqual(suite.config(), {})


class CliTests(Env):
    def test_dry_run_prints_plan_and_changes_nothing(self):
        code, out, _ = self.run_cli("install", "mail", "bots", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("n. mail", out); self.assertIn("n.bots", out); self.assertIn("встраивается", out)
        self.assertEqual(suite.registry(), {})

    def test_install_all_lists_every_app(self):
        _, out, _ = self.run_cli("install", "--all", "--dry-run")
        for t in ("n.suite", "n. VPS STK", "n.exp", "n. mail", "n.bots"):
            self.assertIn(t, out)

    def test_unknown_program_and_missing_args(self):
        code, _, err = self.run_cli("install", "wat", "--dry-run")
        self.assertEqual(code, 2); self.assertIn("Неизвестная программа", err)
        self.assertEqual(self.run_cli("install")[0], 2)
        self.assertEqual(self.run_cli("bogus")[0], 2)

    def test_status_and_dirs_and_selftest(self):
        code, out, _ = self.run_cli("status")
        self.assertEqual(code, 0); self.assertIn("n.ui", out)
        self.assertEqual(self.run_cli("dirs", "mail")[1].split(), ["n.ui", "n.core", "n.mail"])
        code, out, _ = self.run_cli("--selftest")
        self.assertEqual(code, 0); self.assertIn("самопроверка пройдена", out)


@unittest.skipUnless(shutil.which("git"), "нет git")
class SourcesTests(Env):
    def test_partial_download_fetches_only_selected_dirs(self):
        src = os.path.join(self.tmp, "origin"); os.makedirs(src)
        for d in ("n.ui/nui", "n.core/nsuite", "n.mail/nmail", "n.bots/nbots", "n.stk/stk"):
            os.makedirs(os.path.join(src, d))
            with open(os.path.join(src, d, "f.txt"), "w") as f:
                f.write(d)
        genv = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "x"]):
            subprocess.run(["git"] + args, cwd=src, check=True, env=genv, capture_output=True)
        os.environ["NSUITE_URL"] = src
        old = sources.local_checkout
        sources.local_checkout = lambda: None          # притворяемся, что клона рядом нет
        try:
            cache = sources.ensure(["n.ui", "n.core", "n.mail"], log=lambda s: None)
            self.assertTrue(os.path.isdir(os.path.join(cache, "n.mail")))
            self.assertFalse(os.path.exists(os.path.join(cache, "n.bots")), "лишнее скачано")
            self.assertFalse(os.path.exists(os.path.join(cache, "n.stk")), "лишнее скачано")
            cache = sources.ensure(["n.ui", "n.core", "n.bots"], log=lambda s: None)   # докачка
            self.assertTrue(os.path.isdir(os.path.join(cache, "n.bots")))
            self.assertTrue(os.path.isdir(os.path.join(cache, "n.mail")))
            with self.assertRaises(sources.SourceError):
                sources.ensure(["n.nonexistent"], log=lambda s: None)
        finally:
            sources.local_checkout = old


class PickerTests(Env):
    def test_interactive_picker_toggles_and_shows_plan(self):
        e = {"PYTHONPATH": os.pathsep.join([CORE, os.path.join(REPO, "n.ui")]),
             "NSUITE_ROOT": os.environ["NSUITE_ROOT"], "NSUITE_REPO": REPO}
        # порядок в списке: 1 n.suite, 2 STK, 3 exp, 4 mail, 5 bots
        screen, status, raw = drive([sys.executable, "-B", "-m", "nsuite"], ["4", "5", "4", "q"], e, rows=30, cols=100)
        plain = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", raw)
        self.assertNotIn("Traceback", plain)
        self.assertIn("Установка n.suite", plain)
        self.assertIn("[x] n. mail", plain)     # цифра 4 отметила mail…
        self.assertIn("[x] n.bots", plain)
        last = plain.rsplit("Установка n.suite", 1)[1]
        self.assertIn("[ ] n. mail", last)      # …а повторное нажатие сняло галочку
        self.assertIn("[x] n.bots", last)
        self.assertEqual(suite.registry(), {})  # выход по q ничего не ставит


if __name__ == "__main__":
    unittest.main()


class HelpAndDepsTests(Env):
    def test_nhelp_lists_every_command_of_manifest(self):
        from nsuite import nhelp
        text = nhelp.render(width=100)
        for c in suite.components().values():
            for cmd in c.get("commands", []):
                self.assertIn(cmd["name"], text)
        self.assertIn("nexp", nhelp.render("exp", 100))
        self.assertIn("Нет такой программы", nhelp.render("wat", 100))
        self.assertNotIn("nexp", nhelp.render("stk", 100))

    def test_nhelp_fits_narrow_screen(self):
        from nsuite import nhelp
        for line in nhelp.render(width=40).splitlines():
            self.assertLessEqual(len(line), 40, line)

    def test_manifest_deps_are_complete(self):
        for cid, c in suite.components().items():
            for d in c.get("deps", []):
                self.assertTrue(d.get("bin") or d.get("py"), (cid, d["id"]))
                for k in ("apt", "need", "why", "title"):
                    self.assertTrue(d.get(k), (cid, d["id"], k))
                self.assertIn(d["need"], ("required", "recommended"))

    def test_doctor_reports_and_fixes(self):
        from nsuite import deps
        pkg = os.path.join(suite.R("/opt/n-vps-stk"), "current", "stk")
        os.makedirs(pkg)
        with open(os.path.join(pkg, "__init__.py"), "w") as f:
            f.write('__version__ = "1.0.0"\n')
        calls = []
        old = deps.apt_install
        deps.apt_install = lambda pk, log=print: calls.append(list(pk)) or True
        old_which = deps.shutil.which
        deps.shutil.which = lambda n: None
        try:
            code, out, _ = self.run_cli("doctor")
            self.assertEqual(code, 1); self.assertIn("acl", out); self.assertIn("doctor --fix", out)
            code, out, _ = self.run_cli("doctor", "--fix", "-y")
        finally:
            deps.apt_install = old; deps.shutil.which = old_which
        self.assertEqual(calls and sorted(calls[0]), ["acl", "git", "nginx"])  # обязательное и «по умолчанию»

    def test_install_passes_yes_to_installers(self):
        repo = os.path.join(self.tmp, "repo"); os.makedirs(repo)
        make_fake_repo(repo)
        for cid, c in suite.components().items():
            if c.get("kind") != "lib":
                with open(os.path.join(repo, c["dir"], "install.sh"), "w") as f:
                    f.write('#!/usr/bin/env bash\necho "yes=${NSUITE_YES:-}" >> "%s/y.log"\n' % repo)
        plan = installer.make_plan(["exp"], repo=repo)
        self.assertTrue(installer.run_plan(plan, repo=repo, log=lambda m: None, yes=True))
        with open(os.path.join(repo, "y.log")) as f:
            self.assertIn("yes=1", f.read())

    def test_no_emoji_outside_explorer_and_perms(self):
        r = subprocess.run([sys.executable, os.path.join(REPO, "tools", "noemoji.py")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
