"""Тесты ботов на фейковых Telegram / GitHub (Git Data API) / iTunes / yt-dlp (локальный http.server)."""
import shutil, base64, json, os, re, stat, sys, tempfile, threading, time, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "n-bots"), os.path.join(HERE, "..", "n-ui"), os.path.join(HERE, "..", "..", "n.proxy")]
ROOT = tempfile.mkdtemp()
os.environ["NBOTS_ROOT"] = ROOT
os.environ["NPROXY_CONFIG"] = os.path.join(ROOT, "proxy.json")

# фейковый yt-dlp: поиск отдаёт два ролика, скачивание кладёт m4a и считает запуски
BIN = tempfile.mkdtemp()
YTLOG = os.path.join(BIN, "calls.log")
with open(os.path.join(BIN, "yt-dlp"), "w") as fh:
    fh.write('''#!/usr/bin/env python3
import sys, json, os, time
a = sys.argv[1:]
open(%r, "a").write(" ".join(a) + "\\n")
if "--dump-json" in a:
    print(json.dumps({"id": "abcdefghijk", "title": "Live Forever", "duration": 276, "channel": "Oasis"}))
    print(json.dumps({"id": "zzzzzzzzzzz", "title": "Too long", "duration": 5000, "channel": "x"}))
elif "-g" in a:
    if os.environ.get("FAKE_YT_FAIL"):
        sys.stderr.write("ERROR: Sign in to confirm you're not a bot\\n"); sys.exit(1)
    print("https://example.invalid/audio")
elif "--no-simulate" in a:
    time.sleep(0.3)
    tpl = a[a.index("-o") + 1]
    vid = a[-1].split("v=")[-1]
    open(tpl.replace("%%(id)s", vid).replace("%%(ext)s", "m4a"), "wb").write(b"fakem4a" * 300)
    print(json.dumps({"id": vid, "title": "Live Forever", "duration": 276, "channel": "Oasis"}))
''' % YTLOG)
os.chmod(os.path.join(BIN, "yt-dlp"), 0o755)

# фейковый systemctl: restart пишет в журнал, is-active смотрит в файл-состояние
SCLOG = os.path.join(BIN, "systemctl.log")
with open(os.path.join(BIN, "systemctl"), "w") as fh:
    fh.write('''#!/usr/bin/env python3
import sys, os
a = sys.argv[1:]
log = %r
if a[:1] == ["restart"]:
    open(log, "a").write("restart " + a[1] + "\\n")
    sys.exit(1 if os.environ.get("FAKE_RESTART_FAIL") else 0)
if a[:1] == ["is-active"]:
    sys.exit(3 if os.environ.get("FAKE_RESTART_FAIL") else 0)
if a[:1] == ["list-unit-files"]:
    print("nginx.service enabled"); print("docker.service enabled"); print("ssh.service enabled"); sys.exit(0)
sys.exit(0)
''' % SCLOG)
os.chmod(os.path.join(BIN, "systemctl"), 0o755)
os.environ["PATH"] = BIN + os.pathsep + os.environ["PATH"]

LOG, FILES, BLOBS, GHLOG = [], {}, {}, []
CONFLICT = {"n": 0}
PENDING = []


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _send(self, obj, code=200, raw=None):
        b = raw if raw is not None else json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def do_GET(self):
        p = self.path
        if p.startswith("/search"):
            return self._send({"results": [{"collectionId": 1, "collectionName": "Discovery", "artistName": "Daft Punk",
                "artworkUrl100": "http://x/a/100x100bb.jpg", "releaseDate": "2001-03-12T00:00:00Z", "primaryGenreName": "Electronic",
                "trackName": "One More Time"}]})
        if p.startswith("/user"):
            return self._send({"login": "octocat"})
        if p.startswith("/repos/owner/site-repo/git/ref/heads/"):
            return self._send({"object": {"sha": "head1"}})
        if p.startswith("/repos/owner/site-repo/git/commits/"):
            return self._send({"tree": {"sha": "tree0"}})
        m = re.match(r"/repos/owner/site-repo/contents/(.+?)\?", p + "?")
        if m:
            f = FILES.get(m.group(1))
            if f is None:
                return self._send({"message": "Not Found"}, 404)
            return self._send(None, raw=f)           # клиент всегда просит raw
        if p.startswith("/repos/owner/site-repo"):
            return self._send({"permissions": {"push": True}})
        if p.startswith("/file/"):
            return self._send(None, raw=b"\x89PNGfake")
        self._send({}, 404)

    def do_POST(self):
        raw = self.body()
        if "/repos/" in self.path:
            d = json.loads(raw)
            tail = self.path.split("/repos/owner/site-repo/")[1]
            if tail == "git/blobs":
                sha = f"b{len(BLOBS)}"; BLOBS[sha] = base64.b64decode(d["content"]); return self._send({"sha": sha})
            if tail == "git/trees":
                GHLOG.append(("tree", [e["path"] for e in d["tree"]]))
                PENDING[:] = [(e["path"], BLOBS[e["sha"]]) for e in d["tree"]]    # применится, только если ref сдвинули
                return self._send({"sha": "tree1"})
            if tail == "git/commits":
                GHLOG.append(("commit", d["message"])); return self._send({"sha": "c" + str(len(GHLOG))})
        method = self.path.rsplit("/", 1)[1]
        LOG.append((method, raw))
        if method == "getFile":
            return self._send({"ok": True, "result": {"file_path": "docs/x.bin"}})
        if method == "sendAudio":
            if b'"audio": "BAD"' in raw:
                return self._send({"ok": False, "error_code": 400, "description": "Bad Request: wrong file identifier"}, 400)
            return self._send({"ok": True, "result": {"message_id": 2, "audio": {"file_id": "FID-1"}}})
        self._send({"ok": True, "result": {"username": "tbot", "message_id": 1}})

    def do_PATCH(self):
        self.body()
        if CONFLICT["n"] > 0:
            CONFLICT["n"] -= 1
            return self._send({"message": "Update is not a fast forward"}, 422)
        FILES.update(dict(PENDING))
        self._send({})


srv = HTTPServer(("127.0.0.1", 0), H)
URL = f"http://127.0.0.1:{srv.server_port}"
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ.update(NBOTS_TG_API=URL, NBOTS_ITUNES_API=URL, NBOTS_GITHUB_API=URL)

from nbots import core, tg, registry  # noqa: E402
from nbots.bots import music, northling, notes, sentinel  # noqa: E402


def mk(cls, bid, **opts):
    cfg = core.BotConfig(bid, {"token": "1234567:" + "A" * 35, "allowed_ids": [42], "options": opts})
    return cls(cfg, tg.Telegram(cfg.token))


def msg(text="", uid=42, **extra):
    return {"update_id": 1, "message": {"from": {"id": uid}, "chat": {"id": uid, "type": "private"}, "text": text, **extra}}


def cb(data, uid=42):
    return {"update_id": 1, "callback_query": {"id": "c", "from": {"id": uid}, "data": data,
            "message": {"message_id": 9, "chat": {"id": uid, "type": "private"}}}}


def sent(method):
    return [json.loads(x[1]) if isinstance(x[1], bytes) and x[1][:1] == b"{" else x[1] for x in LOG if x[0] == method]


def last_text():
    return [json.loads(x[1]) for x in LOG if x[0] in ("sendMessage", "editMessageText")][-1]["text"]


def jfile(path):
    return json.loads(FILES[path].decode("utf-8"))


def reset_site():
    FILES.clear(); BLOBS.clear(); GHLOG.clear()
    FILES["data/arts.json"] = northling.dumps({"items": [{"title": "old", "image": "/img/x.jpg", "date": "01.01.2026"}]})
    FILES["data/photos.json"] = northling.dumps({"items": []})
    FILES["data/music.json"] = northling.dumps({"telegram": "m", "artists": [
        {"name": "Oasis", "albums": [{"title": "Definitely Maybe", "tracks": [{"title": "Live Forever", "file": "https://j/1"}]}]}]})
    FILES["data/site.json"] = b'{"home_wordmark": "example"}\n'


class T(unittest.TestCase):
    def setUp(self):
        LOG.clear(); reset_site(); CONFLICT["n"] = 0

    # — общее —
    def test_whitelist(self):
        b = mk(sentinel.Sentinel, "sentinel")
        b.handle_update(msg("/status", uid=7))
        self.assertEqual(LOG, [])
        b.handle_update(msg("/id", uid=7))
        self.assertIn(b"7", LOG[0][1])

    def test_start_shows_reply_keyboard_in_every_bot(self):
        for cls, bid in ((sentinel.Sentinel, "sentinel"), (music.Music, "music"), (northling.Northling, "northling"), (notes.Notes, "notes")):
            LOG.clear()
            b = mk(cls, bid)
            b.handle_update(msg("/start"))
            m = sent("sendMessage")[0]
            self.assertTrue(m["reply_markup"]["keyboard"], bid)
            self.assertTrue(m["reply_markup"]["is_persistent"])
            labels = {x["text"] for row in m["reply_markup"]["keyboard"] for x in row}
            self.assertEqual(labels, set(b.BUTTONS), bid)         # каждая кнопка клавиатуры реально что-то делает

    def test_commands_menu_is_short(self):
        for s in registry.SPECS:
            self.assertLessEqual(len(s.cls().COMMANDS), 6)

    # — Сторож —
    def test_sentinel_status_button_and_refresh(self):
        b = mk(sentinel.Sentinel, "sentinel")
        b.handle_update(msg("📊 Сводка"))
        m = sent("sendMessage")[0]
        self.assertIn("RAM", m["text"]); self.assertIn("st:refresh", json.dumps(m["reply_markup"]))
        b.handle_update(cb("st:refresh"))
        self.assertTrue(sent("editMessageText"))

    def test_sentinel_alert_once(self):
        b = mk(sentinel.Sentinel, "sentinel", disk_percent=0)
        b.failed_units = lambda: []
        b.tick(); b.tick()
        self.assertEqual(len([x for x in sent("sendMessage") if "диск" in x["text"].lower()]), 1)


    # — Сторож: перезапуск —
    def test_restart_acl_cli_and_rule(self):
        from nbots import restart_acl as ra
        import io, contextlib
        def run_cli(*a):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = ra.cli(list(a))
            return rc, buf.getvalue()
        self.assertEqual(ra.load(), [])
        rc, out = run_cli("allow", "nginx", "docker")
        self.assertEqual(rc, 0, out)
        self.assertEqual(ra.load(), ["docker.service", "nginx.service"])
        rule = open(ra.RULE_PATH).read()
        self.assertIn('"nginx.service"', rule); self.assertIn('verb == "restart"', rule)
        self.assertNotIn("ssh", rule)
        rc, out = run_cli("allow", "ssh")                       # запрещённое — отказ, ничего не меняется
        self.assertEqual(rc, 1); self.assertEqual(ra.load(), ["docker.service", "nginx.service"])
        rc, out = run_cli("allow", "n-bot@sentinel")
        self.assertEqual(rc, 1)
        rc, out = run_cli("allow", "nginx; rm -rf /")
        self.assertEqual(rc, 1)
        rc, out = run_cli("allow", "ghost")                     # несуществующая
        self.assertEqual(rc, 1)
        rc, out = run_cli("allow", "--clear")
        self.assertEqual((rc, ra.load()), (0, [])); self.assertFalse(os.path.exists(ra.RULE_PATH))

    def test_sentinel_restart_button(self):
        from nbots import restart_acl as ra
        ra.apply(["nginx.service"])
        try:
            open(SCLOG, "w").close()
            b = mk(sentinel.Sentinel, "sentinel")
            mk_ = b.restart_markup(["nginx.service", "docker.service"])
            self.assertIn("sr:nginx.service", json.dumps(mk_)); self.assertNotIn("docker", json.dumps(mk_))
            b.handle_update(cb("sr:nginx.service"))
            self.assertIn("restart nginx.service", open(SCLOG).read())
            self.assertIn("снова работает", " ".join(x["text"] for x in sent("sendMessage")))
            LOG.clear()
            b.handle_update(cb("sr:docker.service"))             # не из списка — отказ, systemctl не трогаем
            self.assertNotIn("docker", open(SCLOG).read())
            self.assertIn("не разрешён", last_text())
            LOG.clear()
            for _ in range(3): b.handle_update(cb("sr:nginx.service"))
            self.assertIn("трижды", last_text())                  # лимит 3 за 10 минут
            self.assertEqual(open(SCLOG).read().count("restart nginx"), 3)
            LOG.clear(); b.restarts.clear()
            os.environ["FAKE_RESTART_FAIL"] = "1"
            try:
                b.handle_update(cb("sr:nginx.service"))
            finally:
                del os.environ["FAKE_RESTART_FAIL"]
            self.assertIn("не запустилась", last_text())
            LOG.clear()
            b.handle_update(msg("⚙️ Сервисы") if "⚙️ Сервисы" in b.BUTTONS else msg("/services", uid=42))
        finally:
            ra.apply([])

    # — n.music —
    def test_music_cover_via_button(self):
        b = mk(music.Music, "music")
        b.handle_update(msg("🖼 Обложка"))
        self.assertIn("Обложка", last_text())
        b.handle_update(msg("daft punk"))
        self.assertIn("3000x3000bb", json.dumps(sent("sendPhoto")[0]))

    def test_music_plain_text_asks_what_to_do(self):
        b = mk(music.Music, "music")
        b.handle_update(msg("daft punk discovery"))
        self.assertIn("q:cover", json.dumps(sent("sendMessage")[0]["reply_markup"]))
        b.handle_update(cb("q:cover"))
        self.assertTrue(sent("sendPhoto"))

    def test_music_lyrics_links_only(self):
        b = mk(music.Music, "music")
        b.handle_update(msg("/lyrics Daft Punk - One More Time"))
        t = json.dumps(sent("sendMessage")[0], ensure_ascii=False)
        self.assertIn("genius.com", t); self.assertIn("авторским правом", t)

    COOKIES = ("# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t2000000000\tSID\tFAKE-TEST-VALUE\n"
               ".youtube.com\tTRUE\t/\tTRUE\t2000000000\t__Secure-3PSID\tFAKE-TEST-VALUE\n")

    def music_bot(self, cookies=True, **opts):
        shutil.rmtree(core.state_dir("music"), ignore_errors=True)
        open(YTLOG, "w").close()
        b = mk(music.Music, "music", **opts)
        e = b.engine()
        if cookies:
            open(e.cookies_path, "w").write(self.COOKIES)
        return b

    def wait(self, cond, n=80):
        for _ in range(n):
            if cond():
                return True
            time.sleep(0.1)
        return False

    def audio_calls(self):
        return [x for x in open(YTLOG).read().splitlines() if "--no-simulate" in x]

    def test_music_audio_search_and_download(self):
        b = self.music_bot()
        b.handle_update(msg("🎧 Аудио")); b.handle_update(msg("oasis live forever"))
        self.assertTrue(self.wait(lambda: any("au:0" in json.dumps(x) for x in sent("sendMessage"))))
        kbd = json.dumps([x for x in sent("sendMessage") if "au:0" in json.dumps(x)][-1]["reply_markup"])
        self.assertNotIn("Too long", kbd)
        b.handle_update(cb("au:0"))
        self.assertTrue(self.wait(lambda: any(x[0] == "sendAudio" for x in LOG)))
        self.assertTrue(os.path.isfile(os.path.join(b.engine().audio_dir, "abcdefghijk.m4a")))   # родной m4a, без перекодирования
        self.assertEqual(len(self.audio_calls()), 1)

    def test_music_second_request_uses_file_id_without_download(self):
        b = self.music_bot()
        b.audio_get(42, "abcdefghijk", "Live Forever", "Oasis")
        self.assertTrue(self.wait(lambda: b.engine().file_id("abcdefghijk")))
        n = len([x for x in LOG if x[0] == "sendAudio"])
        b.audio_get(42, "abcdefghijk", "Live Forever", "Oasis")
        self.assertTrue(self.wait(lambda: len([x for x in LOG if x[0] == "sendAudio"]) == n + 1))
        self.assertIn(b'"audio": "FID-1"', [x for x in LOG if x[0] == "sendAudio"][-1][1])
        self.assertEqual(len(self.audio_calls()), 1)                    # повторно ничего не качали

    def test_music_bad_file_id_falls_back_to_local_cache(self):
        b = self.music_bot()
        b.audio_get(42, "abcdefghijk", "Live Forever", "Oasis")
        self.assertTrue(self.wait(lambda: b.engine().file_id("abcdefghijk")))
        b.engine().put_file_id("abcdefghijk", "BAD")
        n = len([x for x in LOG if x[0] == "sendAudio"])
        b.audio_get(42, "abcdefghijk", "Live Forever", "Oasis")
        self.assertTrue(self.wait(lambda: b.engine().file_id("abcdefghijk") == "FID-1"))
        self.assertEqual(len([x for x in LOG if x[0] == "sendAudio"]), n + 2)    # неудачная попытка + отправка файла из кэша
        self.assertEqual(len(self.audio_calls()), 1)

    def test_music_parallel_same_track_downloads_once(self):
        b = self.music_bot()
        e = b.engine()
        out = []
        ts = [threading.Thread(target=lambda: out.append(e.get("abcdefghijk"))) for _ in range(4)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(len(self.audio_calls()), 1)
        self.assertEqual(len(out), 4)

    def test_music_search_is_cached(self):
        b = self.music_bot()
        e = b.engine()
        e.search("Oasis Live Forever"); e.search("oasis  live forever")
        self.assertEqual(len([x for x in open(YTLOG).read().splitlines() if "--dump-json" in x]), 1)

    def test_music_cache_eviction_keeps_limit(self):
        b = self.music_bot()
        e = b.engine(); e.cache_mb = 50
        for i in range(3):
            p = os.path.join(e.audio_dir, f"vid0000000{i}.m4a")
            open(p, "wb").write(b"x" * (30 * 1024 * 1024)); os.utime(p, (1000 + i, 1000 + i))
        self.assertEqual(e.evict(), 2)
        self.assertEqual(e.cache_info()[0], 1)

    def test_music_requires_cookies(self):
        b = self.music_bot(cookies=False)
        b.audio_get(42, "abcdefghijk", "t", "")
        self.assertTrue(self.wait(lambda: any("cookies.txt" in x["text"] for x in sent("sendMessage") if "text" in x)))
        self.assertEqual(self.audio_calls(), [])                         # без cookies yt-dlp даже не запускается

    def test_music_cookies_validation(self):
        b = self.music_bot(cookies=False); e = b.engine()
        p = e.cookies_path
        self.assertEqual(e.cookies_status()[0], "missing")
        open(p, "w").write(""); self.assertEqual(e.cookies_status()[0], "empty")
        open(p, "w").write("garbage"); self.assertEqual(e.cookies_status()[0], "bad")
        open(p, "w").write(self.COOKIES); self.assertEqual(e.cookies_status()[0], "ok")
        self.assertNotIn("FAKE-TEST-VALUE", e.cookies_status()[1])

    def test_redact_hides_secrets(self):
        from nbots.audio import redact
        t = redact("socks5://user:p%40ss@host:1080 Cookie: SID=abc 1234567:" + "A" * 35)
        for bad in ("p%40ss", "SID=abc", "A" * 35):
            self.assertNotIn(bad, t)

    def test_conf_update_preserves_other_lines(self):
        from nbots import audio
        p = os.path.join(ROOT, "t.conf")
        open(p, "w").write("# мой комментарий\n--proxy socks5://a:b@h:1\n--remote-components ejs:github\n--no-mtime\n")
        audio.update_conf(p, {"proxy": "socks5://c:d@h:2", "cookies": "/x/c.txt"})
        t = open(p).read()
        self.assertIn("# мой комментарий", t); self.assertIn("--no-mtime", t); self.assertIn("--proxy socks5://c:d@h:2", t)
        self.assertIn("--cookies /x/c.txt", t); self.assertNotIn("a:b@", t); self.assertTrue(os.path.exists(p + ".bak"))

    def test_uwu_phrases_are_valid_telegram_html(self):
        from nbots import voice
        import html.parser
        class P(html.parser.HTMLParser):
            bad = []
            def handle_starttag(self, tag, attrs):
                if tag not in ("b", "i", "u", "s", "code", "pre", "a"):
                    self.bad.append(tag)
        for bot in (music.Music, sentinel.Sentinel):
            tbl = dict(voice.BASE); tbl.update(bot.PHRASES)
            v = voice.Voice(tbl, uwu=True)
            for k in tbl:
                p = P(); p.bad = []
                p.feed(v(k, err="x", user=1, text="t", pct=1, load=1, cpus=1, u="u", hosts="h", n=1, at="a", down="d", seen="s", host="h", ip="i", when="w"))
                self.assertEqual(p.bad, [], k)
        self.assertEqual(voice.safe_html("ой ><: <b>x</b> a&b"), "ой &gt;&lt;: <b>x</b> a&amp;b".replace("&gt;&lt;", ">&lt;"))

    def test_music_uwu_toggle(self):
        b = self.music_bot()
        self.assertNotIn(":3", b.v("uwu_off"))
        b.handle_update(msg("/uwu on"))
        self.assertTrue(b.uwu_on())
        self.assertRegex(b.v("what", text="x"), r":3|UwU|♡|~")
        b.handle_update(msg("🎀 uwu-режим"))
        self.assertFalse(b.uwu_on())

    def test_music_audio_without_ytdlp(self):
        from nbots import audio
        old = audio.ytdlp_cmd; audio.ytdlp_cmd = lambda: None
        try:
            b = self.music_bot(); b.audio_search(42, "x")
            self.assertTrue(self.wait(lambda: any("yt-dlp не найден" in x.get("text", "") for x in sent("sendMessage"))))
        finally:
            audio.ytdlp_cmd = old

    def test_music_audio_rejects_bad_video_id(self):
        b = self.music_bot(); b.audio_get(42, "../../etc/passwd", "t", "")
        self.assertTrue(self.wait(lambda: any("идентификатор" in x.get("text", "") for x in sent("sendMessage"))))

    # — n.music: мастер настройки и доктор —
    def fake_socks(self, user=b"u", pw=b"p", reach=True):
        import socket
        ls = socket.socket(); ls.bind(("127.0.0.1", 0)); ls.listen(5)
        def serve():
            while True:
                try:
                    c, _ = ls.accept()
                except OSError:
                    return
                try:
                    c.recv(3 if False else 4)
                    c.sendall(b"\x05\x02")
                    d = c.recv(256)
                    ul = d[1]; u = d[2:2 + ul]; pl = d[2 + ul]; p = d[3 + ul:3 + ul + pl]
                    if (u, p) != (user, pw):
                        c.sendall(b"\x01\x01"); c.close(); continue
                    c.sendall(b"\x01\x00")
                    c.recv(256)
                    c.sendall(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00" if reach else b"\x05\x05\x00\x01\x00\x00\x00\x00\x00\x00")
                finally:
                    c.close()
        threading.Thread(target=serve, daemon=True).start()
        return ls, ls.getsockname()[1]

    def test_proxy_probe_checks_real_auth(self):
        from nbots import music_setup as ms
        ls, port = self.fake_socks()
        try:
            self.assertTrue(ms.probe_proxy(ms.mkurl("socks5", "127.0.0.1", port, "u", "p"))[0])
            ok, why = ms.probe_proxy(ms.mkurl("socks5", "127.0.0.1", port, "u", "wrong"))
            self.assertFalse(ok); self.assertIn("логин", why); self.assertNotIn("wrong", why)
        finally:
            ls.close()
        import socket
        t = socket.socket(); t.bind(("127.0.0.1", 0)); dead = t.getsockname()[1]; t.close()
        self.assertFalse(ms.probe_proxy(ms.mkurl("socks5", "127.0.0.1", dead, "u", "p"), 1)[0])    # порт закрыт

    def test_proxy_url_encodes_special_chars(self):
        from nbots import music_setup as ms
        self.assertEqual(ms.mkurl("socks5", "h", 1, "us@r", "p:a/ss#"), "socks5://us%40r:p%3Aa%2Fss%23@h:1")

    def test_setup_applies_only_after_verification(self):
        from nbots import music_setup as ms
        b = self.music_bot(); e = b.engine()
        good = os.path.join(ROOT, "ck.txt"); open(good, "w").write(self.COOKIES)
        restarts = []
        r = ms.apply_setup(e, "", good, True, lambda: restarts.append(1) or True)
        self.assertTrue(r.ok, r.steps)
        conf = open(e.conf_path).read()
        self.assertIn("--remote-components ejs:github", conf); self.assertIn("--cookies " + e.cookies_path, conf)
        self.assertEqual(oct(os.stat(e.cookies_path).st_mode & 0o777), "0o600")
        self.assertEqual(restarts, [1])
        r2 = ms.apply_setup(e, "", good, True, lambda: restarts.append(1) or True)       # ничего не изменилось → служба не трогается
        self.assertTrue(r2.ok); self.assertFalse(r2.changed); self.assertEqual(restarts, [1])

    def test_setup_failure_keeps_previous_config(self):
        from nbots import music_setup as ms
        b = self.music_bot(); e = b.engine()
        open(e.conf_path, "w").write("--no-mtime\n--proxy socks5://old:old@h:1\n")
        before = open(e.conf_path).read(); ck_before = open(e.cookies_path).read()
        bad = os.path.join(ROOT, "bad.txt"); open(bad, "w").write("not cookies")
        r = ms.apply_setup(e, None, bad, True)
        self.assertFalse(r.ok); self.assertEqual(open(e.conf_path).read(), before)
        good = os.path.join(ROOT, "ck2.txt"); open(good, "w").write(self.COOKIES)
        ls, port = self.fake_socks()
        try:
            r = ms.apply_setup(e, ms.mkurl("socks5", "127.0.0.1", port, "u", "nope"), good, True)
        finally:
            ls.close()
        self.assertFalse(r.ok); self.assertEqual(open(e.conf_path).read(), before)
        self.assertEqual(open(e.cookies_path).read(), ck_before)
        os.environ["FAKE_YT_FAIL"] = "1"
        try:
            r = ms.apply_setup(e, None, good, True)
        finally:
            del os.environ["FAKE_YT_FAIL"]
        self.assertFalse(r.ok); self.assertEqual(open(e.conf_path).read(), before)       # YouTube не принял — ничего не подменено
        self.assertIn("cookies", " ".join(t for _, _, t in r.steps).lower())

    def test_doctor_reports_and_hides_secrets(self):
        from nbots import music_setup as ms
        b = self.music_bot(); e = b.engine()
        out = ms.format_doctor(ms.doctor(e, None, deep=True))
        self.assertIn("yt-dlp", out); self.assertIn("Cookies", out); self.assertNotIn("FAKE-TEST-VALUE", out)
        open(e.cookies_path, "w").write("")
        self.assertRegex(ms.format_doctor(ms.doctor(e, None, deep=False)), r"\[FAIL\] Cookies")

    def test_bench_runs_cold_and_warm(self):
        from nbots import music_setup as ms
        b = self.music_bot(); e = b.engine()
        rows = dict(ms.bench(e, "oasis live forever", lambda s: None))
        self.assertLess(rows["повторный запрос (кэш файла)"], 100)
        self.assertEqual(len(self.audio_calls()), 1)

    # — Заметки и напоминания —
    def notes_bot(self):
        shutil.rmtree(core.state_dir("notes"), ignore_errors=True)
        LOG.clear()
        return mk(notes.Notes, "notes", tz="Europe/Berlin")

    def test_notes_plain_text_is_saved_and_listed(self):
        b = self.notes_bot()
        b.handle_update(msg("купить молоко #дом"))
        self.assertIn("№1", last_text()); self.assertEqual(b.store.all()[0]["tags"], ["дом"])
        b.handle_update(msg("📋 Заметки"))
        self.assertIn("купить молоко", json.dumps(sent("sendMessage")[-1]["reply_markup"], ensure_ascii=False))

    def test_notes_survive_restart(self):
        b = self.notes_bot(); b.handle_update(msg("важная мысль"))
        b2 = mk(notes.Notes, "notes"); self.assertEqual(b2.store.all()[0]["text"], "важная мысль")

    def test_notes_remind_phrase_sets_reminder_and_strips_time(self):
        b = self.notes_bot(); b.handle_update(msg("напомни через 20 минут выпить воду"))
        n = b.store.all()[0]
        self.assertEqual(n["text"], "выпить воду"); self.assertTrue(n["rem"])
        self.assertAlmostEqual(n["rem"]["at"], time.time() + 1200, delta=90)

    def test_notes_reminder_fires_once_and_repeats(self):
        b = self.notes_bot(); b.handle_update(msg("дело"))
        n = b.store.all()[0]
        n["rem"] = {"at": int(time.time()) - 10, "repeat": None, "sent": 0}
        LOG.clear(); b.tick(); b.tick()
        fired = [x for x in sent("sendMessage") if "Напоминаю" in x["text"]]
        self.assertEqual(len(fired), 1)                                   # второй тик не дублирует
        self.assertIn("rd:", json.dumps(fired[0]["reply_markup"]))
        n["rem"] = {"at": int(time.time()) - 10, "repeat": {"kind": "daily", "h": 9, "m": 0}, "sent": 0}
        LOG.clear(); b.tick()
        self.assertEqual(len([x for x in sent("sendMessage") if "Напоминаю" in x["text"]]), 1)
        self.assertGreater(n["rem"]["at"], time.time())                   # повтор переехал на завтра

    def test_notes_late_reminder_is_marked(self):
        b = self.notes_bot(); b.handle_update(msg("дело")); n = b.store.all()[0]
        n["rem"] = {"at": int(time.time()) - 7200, "repeat": None, "sent": 0}
        LOG.clear(); b.tick()
        self.assertIn("с опозданием", [x for x in sent("sendMessage")][0]["text"])

    def test_notes_snooze_done_and_delete(self):
        b = self.notes_bot(); b.handle_update(msg("дело")); i = b.store.all()[0]["id"]
        b.handle_update(cb(f"rs:{i}:600")); self.assertAlmostEqual(b.store.get(i)["rem"]["at"], time.time() + 600, delta=90)
        b.handle_update(cb(f"rd:{i}")); self.assertTrue(b.store.get(i)["done"]); self.assertIsNone(b.store.get(i)["rem"])
        b.handle_update(cb(f"ny:{i}")); self.assertIsNone(b.store.get(i))

    def test_notes_when_dialog_retries_on_garbage(self):
        b = self.notes_bot(); b.handle_update(msg("дело")); i = b.store.all()[0]["id"]
        b.handle_update(cb(f"nw:{i}")); b.handle_update(msg("абракадабра"))
        self.assertIn("Не удалось понять", last_text()); self.assertIsNone(b.store.get(i)["rem"])
        b.handle_update(msg("завтра в 9")); self.assertTrue(b.store.get(i)["rem"])

    def test_notes_attachment_saved_as_file_id(self):
        b = self.notes_bot(); b.handle_update(msg("", photo=[{"file_id": "S"}, {"file_id": "BIG"}], caption="закат"))
        n = b.store.all()[0]; self.assertEqual(n["att"]["file_id"], "BIG"); self.assertEqual(n["text"], "закат")

    def test_notes_search_tags_export(self):
        b = self.notes_bot(); b.handle_update(msg("идея про сайт #идеи")); b.handle_update(msg("список покупок"))
        b.handle_update(msg("🔎 Поиск")); b.handle_update(msg("сайт"))
        self.assertIn("идея про сайт", json.dumps(sent("sendMessage")[-1]["reply_markup"], ensure_ascii=False))
        b.handle_update(cb("lt:идеи:0")); b.handle_update(cb("ex"))
        self.assertTrue(any(x[0] == "sendDocument" for x in LOG))

    def test_notes_timezone_validation(self):
        b = self.notes_bot(); b.handle_update(cb("tz")); b.handle_update(msg("Mars/Base"))
        self.assertIn("не найден", last_text())
        b.handle_update(msg("Europe/Moscow")); self.assertEqual(str(b.tz()), "Europe/Moscow")

    def test_parse_when_phrases(self):
        import datetime as dt
        from zoneinfo import ZoneInfo
        from nbots.when import parse_when
        now = dt.datetime(2026, 11, 30, 14, 20, tzinfo=ZoneInfo("Europe/Berlin"))     # понедельник
        def at(t):
            r = parse_when(t, now); return r.at.strftime("%d.%m %H:%M") if r.at else None
        self.assertEqual(at("через 20 минут"), "30.11 14:40"); self.assertEqual(at("через полчаса"), "30.11 14:50")
        self.assertEqual(at("завтра в 9"), "01.12 09:00"); self.assertEqual(at("в пятницу в 19:00"), "04.12 19:00")
        self.assertEqual(at("5.12 в 18:30"), "05.12 18:30"); self.assertEqual(at("15 декабря в 10"), "15.12 10:00")
        self.assertEqual(at("в 5"), "30.11 17:00"); self.assertEqual(at("в 13"), "01.12 13:00")
        self.assertEqual(at("1.1"), "01.01 09:00"); self.assertIsNone(at("просто текст"))
        r = parse_when("каждый понедельник в 10 планерка", now)
        self.assertEqual(r.repeat, {"kind": "weekly", "wd": 0, "h": 10, "m": 0}); self.assertEqual(r.rest, "планерка")
        self.assertEqual(parse_when("завтра в 9 купить молоко", now).rest, "купить молоко")

    # — свои боты —
    def test_custom_simple_bot_replies_on_button(self):
        from nbots import custom
        shutil.rmtree(custom.CUSTOM_DIR, ignore_errors=True)
        d = custom.create("hello", "Привет", "simple")
        self.assertIn("hello", [s.id for s in registry.all_specs()])
        b = mk(registry.spec("hello").cls(), "hello")
        b.handle_update(msg("👋 Привет"))
        self.assertIn("И вам здравствуйте", last_text())
        self.assertIsNotNone(custom.valid_id("music")); self.assertIsNotNone(custom.valid_id("Bad Name"))
        with self.assertRaises(ValueError):
            custom.create("hello", "x", "simple")
        custom.remove("hello")
        self.assertNotIn("hello", [s.id for s in registry.all_specs()])

    def test_custom_script_bot_loads(self):
        from nbots import custom
        custom.create("pybot", "Py", "script")
        b = mk(registry.spec("pybot").cls(), "pybot")
        b.handle_update(msg("🏓 Пинг"))
        self.assertIn("Понг", last_text())
        custom.remove("pybot")

    # — Сторож: оценка и уведомления —
    def test_sentinel_score_labels(self):
        self.assertEqual([sentinel.verdict(x)[0] for x in (5.0, 4.5, 3.4, 2.2, 1.0)],
                         ["Все отлично!", "Минорные сбои", "Умеренные сбои", "Серьезные сбои", "VPS'у очень плохо"])
        b = mk(sentinel.Sentinel, "sentinel")
        C = sentinel.Check
        self.assertEqual(b.score([C("a", "a", "ok", "")]), 5.0)
        self.assertEqual(b.score([C("a", "a", "crit", "", 9.0)]), 1.0)
        self.assertIn("★", b.status_text())

    def test_sentinel_boot_notice_and_settings(self):
        b = mk(sentinel.Sentinel, "sentinel")
        b.prefs.set("boot_id", "OLD-BOOT"); b.prefs.set("shutdown_kind", "reboot"); b.prefs.set("shutdown_ts", time.time() - 120)
        b.on_start()
        self.assertTrue(any("загрузился" in x.get("text", "") for x in sent("sendMessage")))
        b.handle_update(cb("sg:t:notify_boot"))
        self.assertFalse(b.pref("notify_boot"))
        b.handle_update(cb("sg:n:disk:5"))
        self.assertEqual(b.disk_limit, 95)

    # — northling: что нельзя —
    def test_northling_cannot_touch_site_text(self):
        b = mk(northling.Northling, "northling", github_token="x", repo="owner/site-repo")
        with self.assertRaises(northling.GhError):
            b.commit("x", {}, {"site": lambda c: c})
        with self.assertRaises(northling.GhError):
            b.commit("x", {"data/site.json": b"{}"}, {})
        with self.assertRaises(northling.GhError):
            b.commit("x", {"img/uploads/../../data/site.json": b"{}"}, {})
        b.handle_update(msg("/put site"))
        self.assertIn("Такой команды нет", last_text())

    # — northling: арт/фотка —
    def upload_flow(self, kind_button, kind):
        b = mk(northling.Northling, "northling", github_token="x", repo="owner/site-repo")
        b.handle_update(msg(kind_button))
        b.handle_update(msg(document={"file_id": "f", "file_name": "pic.PNG", "file_size": 10}))
        b.handle_update(msg("Заголовок"))
        b.handle_update(msg("Описание тут"))
        b.handle_update(cb("dr:today"))
        self.assertIn("Проверь", last_text())
        b.handle_update(cb("dr:ok"))
        return b

    def test_northling_art_flow_is_one_commit(self):
        self.upload_flow("🎨 Арт", "arts")
        items = jfile("data/arts.json")["items"]
        self.assertEqual(len(items), 2)
        new = items[-1]
        self.assertEqual((new["title"], new["alt"]), ("Заголовок", "Описание тут"))
        self.assertRegex(new["date"], r"^\d\d\.\d\d\.\d{4}$")
        self.assertRegex(new["image"], r"^/img/uploads/\d{4}-\d\d-\d\d-\d{9}-[a-z0-9]{5}\.png$")
        self.assertIn(new["image"].lstrip("/"), FILES)
        self.assertEqual(len([g for g in GHLOG if g[0] == "commit"]), 1)          # картинка и JSON вместе
        self.assertEqual(jfile("data/arts.json")["items"][0]["title"], "old")      # старое не потеряно
        self.assertEqual(FILES["data/site.json"], b'{"home_wordmark": "example"}\n')

    def test_northling_photo_flow_and_new_first(self):
        b = self.upload_flow("📷 Фотка", "photos")
        self.assertEqual(len(jfile("data/photos.json")["items"]), 1)
        self.assertEqual(len(jfile("data/arts.json")["items"]), 1)
        b2 = mk(northling.Northling, "northling", github_token="x", repo="owner/site-repo", new_first="yes")
        b2.handle_update(msg(photo=[{"file_id": "p", "file_size": 5}]))
        b2.handle_update(cb("nk:arts")); b2.handle_update(msg("Новый")); b2.handle_update(cb("dr:skip")); b2.handle_update(cb("dr:skip"))
        b2.handle_update(cb("dr:ok"))
        self.assertEqual(jfile("data/arts.json")["items"][0]["title"], "Новый")

    def test_northling_rejects_non_images_and_big_files(self):
        b = mk(northling.Northling, "northling", github_token="x", repo="owner/site-repo")
        b.handle_update(msg(document={"file_id": "f", "file_name": "x.heic", "file_size": 10}))
        self.assertIn("HEIC", last_text())
        b.handle_update(msg(document={"file_id": "f", "file_name": "x.png", "file_size": 30 * 1024 * 1024}))
        self.assertIn("20 МБ", last_text())

    def test_northling_retries_when_admin_commits_in_parallel(self):
        CONFLICT["n"] = 1
        self.upload_flow("🎨 Арт", "arts")
        self.assertEqual(len(jfile("data/arts.json")["items"]), 2)

    def test_northling_menu_button_cancels_draft(self):
        b = mk(northling.Northling, "northling", github_token="x", repo="owner/site-repo")
        b.handle_update(msg("🎨 Арт")); b.handle_update(msg("⚙️ Статус"))
        self.assertNotIn(42, b.state)
        self.assertIn("Статус", last_text())

    def test_date_parser(self):
        import datetime as dt
        t = dt.date(2026, 11, 28)
        P = northling.parse_date
        self.assertEqual(P("сегодня", t), "28.11.2026"); self.assertEqual(P("вчера", t), "27.11.2026")
        self.assertEqual(P("5.3", t), "05.03.2026"); self.assertEqual(P("5.3.25", t), "05.03.2025")
        self.assertEqual(P("2026-01-09", t), "09.01.2026")
        self.assertIsNone(P("32.01", t)); self.assertIsNone(P("абв", t))

    # — northling: правка —
    def test_northling_edit_and_delete(self):
        b = mk(northling.Northling, "northling", github_token="x", repo="owner/site-repo")
        b.handle_update(msg("✏️ Править")); b.handle_update(cb("ed:l:arts:0")); b.handle_update(cb("ed:i:0"))
        self.assertIn("old", last_text())
        b.handle_update(cb("ed:f:alt")); b.handle_update(msg("Новое описание"))
        self.assertEqual(jfile("data/arts.json")["items"][0]["alt"], "Новое описание")
        b.handle_update(cb("ed:f:date")); b.handle_update(msg("вчера"))
        self.assertRegex(jfile("data/arts.json")["items"][0]["date"], r"^\d\d\.\d\d\.\d{4}$")
        b.handle_update(cb("ed:f:alt")); b.handle_update(msg("-"))
        self.assertNotIn("alt", jfile("data/arts.json")["items"][0])
        b.handle_update(cb("ed:del")); b.handle_update(cb("ed:delok"))
        self.assertEqual(jfile("data/arts.json")["items"], [])

    # — northling: музыка —
    def test_northling_music_new_album_with_tracks(self):
        b = mk(northling.Northling, "northling", github_token="x", repo="owner/site-repo")
        b.handle_update(msg("🎵 Музыка")); b.handle_update(cb("ma:0")); b.handle_update(cb("mbn"))
        b.handle_update(msg("Be Here Now")); b.handle_update(msg("1997"))
        b.handle_update(msg("D'You Know What I Mean? | https://audio.jukehost.co.uk/a1\nMagic Pie | https://audio.jukehost.co.uk/a2"))
        b.handle_update(msg("https://audio.jukehost.co.uk/a3"))
        self.assertIn("Как назвать", last_text())
        b.handle_update(msg("Stand by Me"))
        b.handle_update(msg(photo=[{"file_id": "p", "file_size": 5}]))
        b.handle_update(cb("mt:ok"))
        al = jfile("data/music.json")["artists"][0]["albums"]
        self.assertEqual([a["title"] for a in al], ["Definitely Maybe", "Be Here Now"])
        self.assertEqual([t["title"] for t in al[1]["tracks"]], ["D'You Know What I Mean?", "Magic Pie", "Stand by Me"])
        self.assertEqual(al[1]["year"], "1997"); self.assertTrue(al[1]["cover"].startswith("/img/uploads/"))
        self.assertEqual(jfile("data/music.json")["telegram"], "m")

    def test_northling_music_new_artist_and_dedupe(self):
        b = mk(northling.Northling, "northling", github_token="x", repo="owner/site-repo")
        b.handle_update(msg("🎵 Музыка")); b.handle_update(cb("mn")); b.handle_update(msg("Blur"))
        b.handle_update(msg("Parklife")); b.handle_update(cb("ms:skip"))
        b.handle_update(msg("Girls & Boys | https://j/x\nGirls & Boys | https://j/x"))
        b.handle_update(cb("mt:ok"))
        blur = jfile("data/music.json")["artists"][1]
        self.assertEqual(blur["name"], "Blur"); self.assertNotIn("year", blur["albums"][0])
        b.handle_update(msg("🎵 Музыка")); b.handle_update(cb("ma:0")); b.handle_update(cb("mb:0"))
        b.handle_update(msg("Live Forever | https://j/1"))        # такая ссылка уже есть
        b.handle_update(cb("mt:ok"))
        self.assertEqual(len(jfile("data/music.json")["artists"][0]["albums"][0]["tracks"]), 1)

    def test_northling_status(self):
        b = mk(northling.Northling, "northling", github_token="x", repo="owner/site-repo")
        b.handle_update(msg("⚙️ Статус"))
        self.assertIn("octocat", last_text()); self.assertIn("артов: 1", last_text())

    def test_token_not_leaked(self):
        c = core.BotConfig("x", {"token": "1234567:" + "A" * 35, "options": {"github_token": "ghp_secretsecret"}})
        s = json.dumps(c.redacted()); self.assertNotIn("secretsecret", s); self.assertNotIn("A" * 35, s)

    def test_config_perm(self):
        c = core.BotConfig("t1", {"token": "x"}); c.save()
        self.assertEqual(oct(os.stat(c.path).st_mode)[-3:], "640")


class ManagerPromptTests(unittest.TestCase):
    """Регрессия: Enter на уже заполненном поле (токен, ключ) не должен требовать ввести значение заново."""

    def run_configure(self, bot_id, existing):
        from nbots import manager
        calls = []

        def fake_prompt(term, title, label, default="", validator=None, hint="", context=(), allow_empty=False, secret=False, **kw):
            calls.append((label, allow_empty, secret))
            v = "" if secret else default            # Enter: у секрета поле пустое, у обычного — подставлено значение по умолчанию
            if not v and not allow_empty:
                raise AssertionError(f"поле «{label}» не принимает пустой ввод")
            if validator and validator(v):
                raise AssertionError(f"валидатор отклонил Enter в «{label}»: {validator(v)}")
            return v

        old = (manager.ui.prompt_text, manager.ui.spinner, manager.ui.message, manager.ui.confirm)
        manager.ui.prompt_text = fake_prompt
        manager.ui.spinner = lambda term, text, fn: {"username": "tbot"}
        manager.ui.message = lambda *a, **k: None
        manager.ui.confirm = lambda *a, **k: False
        try:
            core.BotConfig(bot_id, existing).save()
            manager.configure(None, {"id": bot_id})
            return core.BotConfig.load(bot_id), calls
        finally:
            manager.ui.prompt_text, manager.ui.spinner, manager.ui.message, manager.ui.confirm = old

    def test_enter_keeps_existing_token_and_secrets(self):
        tok = "1234567:" + "A" * 35
        cfg, calls = self.run_configure("northling", {"token": tok, "allowed_ids": [42],
                                                      "options": {"github_token": "ghp_keepme_12345", "repo": "owner/site-repo"}})
        self.assertEqual(cfg.token, tok)
        self.assertEqual(cfg.opt("github_token"), "ghp_keepme_12345")
        self.assertEqual(cfg.allowed_ids, [42])
        self.assertTrue(all(a for _, a, sec in calls if sec))      # все секретные поля принимают Enter

    def test_optional_secret_can_stay_empty_on_first_setup(self):
        tok = "1234567:" + "B" * 35
        cfg, _ = self.run_configure("music", {"token": tok, "allowed_ids": [42], "options": {}})
        self.assertEqual(cfg.opt("musixmatch_key", ""), "")      # необязательный ключ: Enter = «не задано»

    def test_first_token_still_required(self):
        from nbots import manager
        seen = {}
        def fake_prompt(term, title, label, default="", validator=None, hint="", context=(), allow_empty=False, secret=False, **kw):
            seen["allow_empty"], seen["bad"] = allow_empty, validator("") if validator else None
            return None                                           # Esc
        old = manager.ui.prompt_text; manager.ui.prompt_text = fake_prompt
        try:
            core.BotConfig("sentinel", {}).save(); manager.configure(None, {"id": "sentinel"})
        finally:
            manager.ui.prompt_text = old
        self.assertFalse(seen["allow_empty"]); self.assertTrue(seen["bad"])    # без токена пустой ввод по-прежнему нельзя


class DepsTests(unittest.TestCase):
    def test_need_names_reason_and_command(self):
        from nbots import deps
        for n in ("ffmpeg", "yt-dlp", "deno", "pillow", "polkit"):
            m = deps.need(n)
            self.assertIn("Установите:", m); self.assertIn("apt", m + deps.INFO[n]["cmd"])
        self.assertIn("sudo apt install", deps.hint("ffmpeg"))

    def test_missing_unknown_binary_reported(self):
        from nbots import deps
        old = deps.find_bin
        deps.find_bin = lambda name: None
        try:
            self.assertIn("deno", deps.missing(["deno"]))
        finally:
            deps.find_bin = old


if __name__ == "__main__":
    unittest.main(verbosity=1)
