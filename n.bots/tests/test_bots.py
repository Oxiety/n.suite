"""Тесты ботов на фейковых Telegram / GitHub (Git Data API) / iTunes / yt-dlp (локальный http.server)."""
import base64, json, os, re, stat, sys, tempfile, threading, time, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "n-bots"), os.path.join(HERE, "..", "n-ui"), os.path.join(HERE, "..", "..", "n.proxy")]
ROOT = tempfile.mkdtemp()
os.environ["NBOTS_ROOT"] = ROOT
os.environ["NPROXY_CONFIG"] = os.path.join(ROOT, "proxy.json")

# фейковый yt-dlp: поиск отдаёт два ролика, скачивание кладёт mp3
BIN = tempfile.mkdtemp()
with open(os.path.join(BIN, "yt-dlp"), "w") as fh:
    fh.write('''#!/usr/bin/env python3
import sys, json, os
a = sys.argv[1:]
if "--dump-json" in a:
    print(json.dumps({"id": "abcdefghijk", "title": "Live Forever", "duration": 276, "channel": "Oasis"}))
    print(json.dumps({"id": "zzzzzzzzzzz", "title": "Too long", "duration": 5000, "channel": "x"}))
elif "--dump-single-json" in a:
    print(json.dumps({"id": "abcdefghijk", "title": "Live Forever", "duration": 276}))
elif "-x" in a:
    tpl = a[a.index("-o") + 1]
    vid = a[-1].split("v=")[-1]
    open(tpl.replace("%(id)s", vid).replace("%(ext)s", "mp3"), "wb").write(b"ID3fake")
''')
os.chmod(os.path.join(BIN, "yt-dlp"), 0o755)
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
            return self._send({"login": "oxiety"})
        if p.startswith("/repos/Oxiety/northling/git/ref/heads/"):
            return self._send({"object": {"sha": "head1"}})
        if p.startswith("/repos/Oxiety/northling/git/commits/"):
            return self._send({"tree": {"sha": "tree0"}})
        m = re.match(r"/repos/Oxiety/northling/contents/(.+?)\?", p + "?")
        if m:
            f = FILES.get(m.group(1))
            if f is None:
                return self._send({"message": "Not Found"}, 404)
            return self._send(None, raw=f)           # клиент всегда просит raw
        if p.startswith("/repos/Oxiety/northling"):
            return self._send({"permissions": {"push": True}})
        if p.startswith("/file/"):
            return self._send(None, raw=b"\x89PNGfake")
        self._send({}, 404)

    def do_POST(self):
        raw = self.body()
        if "/repos/" in self.path:
            d = json.loads(raw)
            tail = self.path.split("/repos/Oxiety/northling/")[1]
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
from nbots.bots import music, northling, sentinel  # noqa: E402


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
    FILES["data/site.json"] = b'{"home_wordmark": "northling"}\n'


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
        for cls, bid in ((sentinel.Sentinel, "sentinel"), (music.Music, "music"), (northling.Northling, "northling")):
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
        self.assertEqual(len([x for x in sent("sendMessage") if "Диск" in x["text"]]), 1)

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

    def test_music_audio_search_and_download(self):
        b = mk(music.Music, "music")
        b.handle_update(msg("🎧 Аудио")); b.handle_update(msg("oasis live forever"))
        kbd = json.dumps(sent("sendMessage")[-1]["reply_markup"])
        self.assertIn("au:0", kbd); self.assertNotIn("Too long", kbd)       # длинное отфильтровано
        b.handle_update(cb("au:0"))
        for _ in range(50):
            if sent("sendAudio") or any(x[0] == "sendAudio" for x in LOG): break
            time.sleep(0.1)
        self.assertTrue(any(x[0] == "sendAudio" for x in LOG))

    def test_music_audio_without_ytdlp(self):
        old = music.ytdlp_cmd; music.ytdlp_cmd = lambda: None
        try:
            b = mk(music.Music, "music"); b.handle_update(msg("/audio x"))
            self.assertIn("yt-dlp не установлен", last_text())
        finally:
            music.ytdlp_cmd = old

    def test_music_audio_rejects_bad_video_id(self):
        b = mk(music.Music, "music"); b.audio_get(42, "../../etc/passwd", "t", "")
        self.assertIn("идентификатор", last_text())

    # — northling: что нельзя —
    def test_northling_cannot_touch_site_text(self):
        b = mk(northling.Northling, "northling", github_token="x")
        with self.assertRaises(northling.GhError):
            b.commit("x", {}, {"site": lambda c: c})
        with self.assertRaises(northling.GhError):
            b.commit("x", {"data/site.json": b"{}"}, {})
        with self.assertRaises(northling.GhError):
            b.commit("x", {"img/uploads/../../data/site.json": b"{}"}, {})
        b.handle_update(msg("/put site"))
        self.assertIn("Не знаю", last_text())

    # — northling: арт/фотка —
    def upload_flow(self, kind_button, kind):
        b = mk(northling.Northling, "northling", github_token="x")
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
        self.assertEqual(FILES["data/site.json"], b'{"home_wordmark": "northling"}\n')

    def test_northling_photo_flow_and_new_first(self):
        b = self.upload_flow("📷 Фотка", "photos")
        self.assertEqual(len(jfile("data/photos.json")["items"]), 1)
        self.assertEqual(len(jfile("data/arts.json")["items"]), 1)
        b2 = mk(northling.Northling, "northling", github_token="x", new_first="yes")
        b2.handle_update(msg(photo=[{"file_id": "p", "file_size": 5}]))
        b2.handle_update(cb("nk:arts")); b2.handle_update(msg("Новый")); b2.handle_update(cb("dr:skip")); b2.handle_update(cb("dr:skip"))
        b2.handle_update(cb("dr:ok"))
        self.assertEqual(jfile("data/arts.json")["items"][0]["title"], "Новый")

    def test_northling_rejects_non_images_and_big_files(self):
        b = mk(northling.Northling, "northling", github_token="x")
        b.handle_update(msg(document={"file_id": "f", "file_name": "x.heic", "file_size": 10}))
        self.assertIn("HEIC", last_text())
        b.handle_update(msg(document={"file_id": "f", "file_name": "x.png", "file_size": 30 * 1024 * 1024}))
        self.assertIn("20 МБ", last_text())

    def test_northling_retries_when_admin_commits_in_parallel(self):
        CONFLICT["n"] = 1
        self.upload_flow("🎨 Арт", "arts")
        self.assertEqual(len(jfile("data/arts.json")["items"]), 2)

    def test_northling_menu_button_cancels_draft(self):
        b = mk(northling.Northling, "northling", github_token="x")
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
        b = mk(northling.Northling, "northling", github_token="x")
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
        b = mk(northling.Northling, "northling", github_token="x")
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
        b = mk(northling.Northling, "northling", github_token="x")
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
        b = mk(northling.Northling, "northling", github_token="x")
        b.handle_update(msg("⚙️ Статус"))
        self.assertIn("oxiety", last_text()); self.assertIn("артов: 1", last_text())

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
                                                      "options": {"github_token": "ghp_keepme_12345", "repo": "Oxiety/northling"}})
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


if __name__ == "__main__":
    unittest.main(verbosity=1)
