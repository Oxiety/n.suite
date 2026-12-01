"""Тесты: пользователи, SSH-мастер, «Что случилось?» — на изолированном корне (STK_ROOT), без изменения системы."""
import base64, os, shutil, struct, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("STK_NO_SUDO", "1")
os.environ["PATH"] = os.path.join(HERE, "fakebin") + os.pathsep + os.environ["PATH"]

from stk import core, people, sshwiz, whatsup  # noqa: E402

TMP = tempfile.mkdtemp(prefix="stk-people-")


def good_key(comment="me@pc"):
    typ = b"ssh-ed25519"
    blob = struct.pack(">I", len(typ)) + typ + struct.pack(">I", 32) + os.urandom(32)
    return f"ssh-ed25519 {base64.b64encode(blob).decode()} {comment}"


class Base(unittest.TestCase):
    def setUp(self):
        self._root = core.ROOT
        core.ROOT = TMP
        core.LOG_DIR = os.path.join(TMP, "var/log/stk"); core.STATE_DIR = os.path.join(TMP, "var/lib/stk")
        shutil.rmtree(TMP, ignore_errors=True)
        for d in ("etc/ssh/sshd_config.d", "home/anna", "home/bob", "root"):
            os.makedirs(os.path.join(TMP, d))
        os.chmod(os.path.join(TMP, "home/anna"), 0o755)
        self.w("etc/passwd", "root:x:0:0:root:/root:/bin/bash\nanna:x:1000:1000::/home/anna:/bin/bash\n"
                             "bob:x:1001:1001::/home/bob:/usr/sbin/nologin\ndaemon:x:1:1::/usr/sbin:/usr/sbin/nologin\n")
        self.w("etc/group", "root:x:0:\nsudo:x:27:anna\ndocker:x:998:\nanna:x:1000:\nbob:x:1001:\ndevs:x:1002:bob\nshadow:x:42:\n")
        self.w("etc/shadow", "root:*:1:::::\nanna:$6$x:1::::::\nbob:!:1::::::\n")
        self.w("etc/ssh/sshd_config", "Include /etc/ssh/sshd_config.d/*.conf\nPort 2222\nPermitRootLogin prohibit-password\nPasswordAuthentication yes\nMatch User x\n  PasswordAuthentication no\n")
        os.environ["STK_INVOKER"] = "anna"

    def tearDown(self):
        core.ROOT = self._root
        os.environ.pop("STK_INVOKER", None)

    def w(self, rel, text):
        p = os.path.join(TMP, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as fh: fh.write(text)


class ManageTests(Base):
    def test_delete_user_plans_and_guards(self):
        plan, err = people.plan_delete("bob", False)
        self.assertEqual(plan, [["userdel", "bob"]], err)
        plan, err = people.plan_delete("bob", True)
        self.assertEqual(plan[-1], ["userdel", "-r", "bob"])
        self.assertEqual(plan[1][:2], ["tar", "-czf"])
        self.assertIn(people.REMOVED_DIR, plan[1][2])
        for user, word in (("anna", "себя"), ("root", "системная"), ("ghost", "нет")):
            plan, err = people.plan_delete(user, False)
            self.assertIsNone(plan); self.assertIn(word, err)

    def test_last_admin_is_protected(self):
        os.environ["STK_INVOKER"] = "bob"
        plan, err = people.plan_delete("anna", False)
        self.assertIsNone(plan); self.assertIn("последний администратор", err)

    def test_home_outside_home_dir_is_refused(self):
        self.w("etc/passwd", "root:x:0:0:root:/root:/bin/bash\nanna:x:1000:1000::/home/anna:/bin/bash\n"
                             "svc:x:1002:1002::/srv/app:/bin/bash\n")
        plan, err = people.plan_delete("svc", True)
        self.assertIsNone(plan); self.assertIn("вне /home", err)
        self.assertEqual(people.plan_delete("svc", False)[0], [["userdel", "svc"]])

    def test_lock_unlock(self):
        self.assertEqual(people.plan_lock("bob", False)[0], [["usermod", "-U", "bob"]])
        self.assertIn("уже", people.plan_lock("bob", True)[1])
        self.assertIn("себя", people.plan_lock("anna", True)[1])
        self.assertIn("root", people.plan_lock("root", True)[1])
        self.assertEqual(people.plan_lock("anna", False)[0], None)

    def test_groups_create_delete(self):
        self.assertEqual(people.plan_group_create("team")[0], [["groupadd", "team"]])
        for bad in ("", "Team", "1a", "devs"):
            self.assertIsNone(people.plan_group_create(bad)[0], bad)
        self.assertEqual(people.plan_group_delete("devs")[0], [["groupdel", "devs"]])
        self.assertIn("основная", people.plan_group_delete("bob")[1])
        self.assertIn("системная", people.plan_group_delete("docker")[1])
        self.assertIn("нет", people.plan_group_delete("ghost")[1])

    def test_groups_info(self):
        names = [g.name for g in people.groups_info()]
        self.assertIn("devs", names); self.assertIn("sudo", names); self.assertNotIn("root", names)
        self.assertIn("root", [g.name for g in people.groups_info(True)])
        devs = next(g for g in people.groups_info() if g.name == "devs")
        self.assertEqual(devs.members, ["bob"])


class PeopleTests(Base):
    def test_accounts_parse(self):
        a = {x.name: x for x in people.accounts()}
        self.assertEqual(set(a), {"root", "anna", "bob"})
        self.assertTrue(a["anna"].can_login and a["anna"].is_sudo and a["anna"].pw_state == "set")
        self.assertFalse(a["bob"].can_login); self.assertEqual(a["bob"].pw_state, "locked")
        self.assertEqual(a["bob"].groups, ["bob", "devs"])
        self.assertEqual(a["anna"].groups, ["anna", "sudo"])

    def test_name_validation_and_plans(self):
        self.assertIsNone(people.check_name("new-user_1"))
        for bad in ("", "Anna", "1abc", "a b", "x;rm", "a" * 40):
            self.assertTrue(people.check_name(bad), bad)
        self.assertTrue(people.check_name("anna", ["anna"]))
        plan, err = people.plan_create("carl", ["docker"])
        self.assertEqual(plan, [["useradd", "-m", "-s", "/bin/bash", "-G", "docker", "carl"]])
        plan, err = people.plan_create("carl", ["shadow"])
        self.assertIsNone(plan); self.assertIn("нельзя", err)

    def test_group_plans_and_lockout_protection(self):
        self.assertEqual(people.plan_group("bob", "docker", True)[0], [["usermod", "-aG", "docker", "bob"]])
        self.assertIsNone(people.plan_group("bob", "root", True)[0])
        self.assertIn("уже", people.plan_group("bob", "devs", True)[1])
        self.assertEqual(people.plan_group("bob", "devs", False)[0], [["gpasswd", "-d", "bob", "devs"]])
        plan, err = people.plan_group("anna", "sudo", False)       # анна — это вы и единственный админ
        self.assertIsNone(plan); self.assertIn("sudo", err)
        self.assertIn("администратор", people.group_warning("root"))
        self.assertTrue(people.group_warning("docker"))

    def test_parse_pubkey(self):
        ok, _ = people.parse_pubkey(good_key())
        self.assertEqual(ok[0], "ssh-ed25519")
        self.assertIn("ПРИВАТНЫЙ", people.parse_pubkey("-----BEGIN OPENSSH PRIVATE KEY-----\nabc")[1])
        self.assertTrue(people.parse_pubkey("hello")[1])
        self.assertTrue(people.parse_pubkey("ssh-ed25519 !!!notbase64")[1])
        self.assertTrue(people.parse_pubkey("command=\"rm -rf /\" " + good_key())[1])   # опции в начале строки не принимаем
        self.assertTrue(people.parse_pubkey(good_key() + "\nssh-rsa AAAA")[1])

    def test_install_key_idempotent_and_modes(self):
        k = good_key()
        ok, msg = people.install_key("anna", k)
        self.assertTrue(ok, msg)
        ak = os.path.join(TMP, "home/anna/.ssh/authorized_keys")
        self.assertEqual(oct(os.stat(ak).st_mode & 0o777), "0o600")
        self.assertEqual(oct(os.stat(os.path.dirname(ak)).st_mode & 0o777), "0o700")
        ok, msg = people.install_key("anna", k)
        self.assertIn("уже", msg); self.assertEqual(people.count_keys("/home/anna"), 1)
        self.assertTrue(people.install_key("anna", good_key("second"))[0]); self.assertEqual(people.count_keys("/home/anna"), 2)
        self.assertFalse(people.install_key("bob", k)[0])           # nologin
        self.assertFalse(people.install_key("ghost", k)[0])
        self.assertFalse(people.install_key("anna", "ssh-rsa junk")[0])
        ok, msg = people.remove_key("anna", 0)
        self.assertTrue(ok); self.assertEqual(people.count_keys("/home/anna"), 1)
        self.assertNotIn(k.split()[1], open(ak).read())

    def test_audit_never_contains_whole_key(self):
        k = good_key(); people.install_key("anna", k)
        log = open(os.path.join(core.LOG_DIR, "audit.log")).read()
        self.assertNotIn(k.split()[1], log)


class SshTests(Base):
    def test_effective_first_value_wins_and_match_ignored(self):
        e = sshwiz.effective()
        self.assertEqual((e["port"], e["passwordauthentication"], e["permitrootlogin"]), ("2222", "yes", "prohibit-password"))
        self.w("etc/ssh/sshd_config.d/10-x.conf", "PasswordAuthentication no\n")
        self.assertFalse(sshwiz.password_login_on())                # Include стоит первым — его значение главнее

    def test_perm_check_and_fix(self):
        people.install_key("anna", good_key())
        ssh = os.path.join(TMP, "home/anna/.ssh"); os.chmod(ssh, 0o755)
        os.chmod(os.path.join(ssh, "authorized_keys"), 0o666)
        probs = sshwiz.check_ssh("anna")
        paths = {p.path for p in probs}
        self.assertTrue({ssh, os.path.join(ssh, "authorized_keys"), os.path.join(TMP, "home/anna")} <= paths or {ssh, os.path.join(ssh, "authorized_keys")} <= paths)
        os.chmod(os.path.join(TMP, "home/anna"), 0o775)
        self.assertTrue(any("домашняя" in p.text for p in sshwiz.check_ssh("anna")))
        sshwiz.fix_ssh("anna")
        self.assertEqual(sshwiz.check_ssh("anna"), [])
        self.assertEqual(oct(os.stat(ssh).st_mode & 0o777), "0o700")

    def test_cannot_disable_password_without_own_key(self):
        ok, msg = sshwiz.disable_password()
        self.assertFalse(ok); self.assertIn("нет ни одного SSH-ключа", msg)
        self.assertFalse(os.path.exists(os.path.join(TMP, sshwiz.DROPIN.lstrip("/"))))
        self.assertTrue(sshwiz.password_login_on())

    def test_cannot_disable_if_key_unusable(self):
        people.install_key("anna", good_key())
        os.chmod(os.path.join(TMP, "home/anna/.ssh"), 0o777)
        self.assertFalse(sshwiz.disable_password()[0])

    def test_disable_and_enable_password(self):
        people.install_key("anna", good_key())
        ok, msg = sshwiz.disable_password()
        self.assertTrue(ok, msg)
        self.assertFalse(sshwiz.password_login_on())
        self.assertTrue(os.path.exists(os.path.join(TMP, sshwiz.DROPIN.lstrip("/"))))
        ok, msg = sshwiz.enable_password()
        self.assertTrue(ok); self.assertTrue(sshwiz.password_login_on())

    def test_disable_rolls_back_without_include(self):
        people.install_key("anna", good_key())
        self.w("etc/ssh/sshd_config", "Port 22\nPasswordAuthentication yes\n")     # нет Include — drop-in не подействует
        ok, msg = sshwiz.disable_password()
        self.assertFalse(ok); self.assertIn("не подействовала", msg)
        self.assertFalse(os.path.exists(os.path.join(TMP, sshwiz.DROPIN.lstrip("/"))))

    def test_describe_in_words(self):
        txt = "\n".join(sshwiz.describe())
        self.assertIn("2222", txt); self.assertIn("ВКЛЮЧЁН", txt)


class WhatsUpTests(unittest.TestCase):
    def healthy(self, **kw):
        f = dict(disks=[("/", .4, 40, 100)], inodes=[("/", 10)], oom=0, top=[("nginx", 1, 2)], mem_total=100, mem_avail=50, swap_total=0,
                 swap_used=0, load1=.2, cpus=2, failed=[], nginx_errors={}, reboot_required=False, uptime=86400 * 5)
        f.update(kw)
        return f

    def test_healthy(self):
        fs = whatsup.diagnose(self.healthy())
        self.assertEqual(fs, []); self.assertIn("[ok]", whatsup.verdict(fs))

    def test_problems_sorted_worst_first_and_explained(self):
        fs = whatsup.diagnose(self.healthy(disks=[("/", .97, 97, 100)], failed=["app.service"], oom=2, reboot_required=True, nginx_errors={"perm": 3}))
        self.assertEqual([f.level for f in fs], sorted([f.level for f in fs], key=lambda x: {"fail": 0, "warn": 1, "info": 2}[x]))
        txt = "\n".join(f.title + f.why + f.todo for f in fs)
        for w in ("почти полон", "app", "памяти", "прав", "перезагрузк"):
            self.assertIn(w, txt)
        self.assertIn("[!]", whatsup.verdict(fs))
        for f in fs:
            self.assertTrue(f.why and f.todo)

    def test_thresholds(self):
        self.assertEqual([f.level for f in whatsup.diagnose(self.healthy(disks=[("/", .9, 90, 100)]))], ["warn"])
        self.assertEqual([f.level for f in whatsup.diagnose(self.healthy(load1=9))], ["fail"])
        self.assertEqual([f.level for f in whatsup.diagnose(self.healthy(load1=2.6))], ["warn"])
        self.assertEqual([f.level for f in whatsup.diagnose(self.healthy(mem_avail=3))], ["fail"])
        self.assertEqual([f.level for f in whatsup.diagnose(self.healthy(inodes=[("/", 99)]))], ["fail"])

    def test_collect_runs_without_crashing(self):
        f = whatsup.collect()
        self.assertIn("load1", f)
        whatsup.diagnose(f)

    def test_nginx_log_classified(self):
        old = core.ROOT
        core.ROOT = TMP
        try:
            import time
            ts = time.strftime("%Y/%m/%d %H:%M:%S")
            self.assertTrue(whatsup._recent(ts + " [error] x", time.time()))
            self.assertFalse(whatsup._recent("2001/01/01 00:00:00 [error] x", time.time()))
        finally:
            core.ROOT = old


if __name__ == "__main__":
    unittest.main()
