"""Тесты ботов на фейковых Telegram / GitHub / iTunes (локальный http.server)."""
import base64, json, os, re, sys, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "n-bots"), os.path.join(HERE, "..", "n-ui"), os.path.join(HERE, "..", "..", "n.proxy")]
ROOT = tempfile.mkdtemp()
os.environ["NBOTS_ROOT"] = ROOT
os.environ["NPROXY_CONFIG"] = os.path.join(ROOT, "proxy.json")

LOG, FILES = [], {}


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
        m = re.match(r"/repos/Oxiety/northling/contents/(.+?)\?", p + "?")
        if m:
            f = FILES.get(m.group(1))
            return self._send({"sha": "abc", "content": base64.b64encode(f).decode()} if f is not None else {"message": "Not Found"}, 200 if f is not None else 404)
        if p.startswith("/repos/Oxiety/northling"):
            return self._send({"permissions": {"push": True}})
        if p.startswith("/file/"):
            return self._send(None, raw=b'{"a":1}')
        self._send({}, 404)

    def do_PUT(self):
        d = json.loads(self.body())
        path = self.path.split("/contents/")[1]
        FILES[path] = base64.b64decode(d["content"]); LOG.append(("put", path, d.get("sha")))
        self._send({"content": {}})

    def do_POST(self):
        raw = self.body(); method = self.path.rsplit("/", 1)[1]
        LOG.append((method, raw))
        if method == "getFile":
            return self._send({"ok": True, "result": {"file_path": "docs/x.bin"}})
        self._send({"ok": True, "result": {"username": "tbot", "message_id": 1}})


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


def sent(method):
    return [json.loads(x[1]) if isinstance(x[1], bytes) and x[1][:1] == b"{" else x[1] for x in LOG if x[0] == method]


class T(unittest.TestCase):
    def setUp(self):
        LOG.clear()

    def test_whitelist(self):
        b = mk(sentinel.Sentinel, "sentinel")
        b.handle_update(msg("/status", uid=7))
        self.assertEqual(LOG, [])                      # чужому не отвечает вообще
        b.handle_update(msg("/id", uid=7))
        self.assertIn(b"7", LOG[0][1])                 # только свой ID

    def test_sentinel_status(self):
        b = mk(sentinel.Sentinel, "sentinel")
        b.handle_update(msg("/status"))
        self.assertIn("RAM", sent("sendMessage")[0]["text"])

    def test_sentinel_alert_once(self):
        b = mk(sentinel.Sentinel, "sentinel", disk_percent=0)
        b.failed_units = lambda: []
        b.tick(); b.tick()
        alerts = [x for x in sent("sendMessage") if "Диск" in x["text"]]
        self.assertEqual(len(alerts), 1)

    def test_music_cover_and_audio_stub(self):
        b = mk(music.Music, "music")
        b.handle_update(msg("/cover daft punk"))
        self.assertTrue(sent("sendPhoto")); self.assertIn("3000x3000bb", json.dumps(sent("sendPhoto")[0]))
        b.handle_update(msg("/audio x"))
        self.assertIn("недоступно", sent("sendMessage")[-1]["text"])

    def test_music_lyrics_links_only(self):
        b = mk(music.Music, "music")
        b.handle_update(msg("/lyrics Daft Punk - One More Time"))
        t = json.dumps(sent("sendMessage")[0], ensure_ascii=False)
        self.assertIn("genius.com", t); self.assertIn("авторским правом", t)

    def test_northling_upload(self):
        b = mk(northling.Northling, "northling", github_token="ghp_x")
        b.handle_update(msg(document={"file_id": "f", "file_name": "my pic.png", "file_size": 10}))
        self.assertIn("img/uploads/my-pic.png", FILES)
        b.handle_update(msg(document={"file_id": "f", "file_name": "my pic.png", "file_size": 10}))
        self.assertEqual([x for x in LOG if x[0] == "put"][-1][2], "abc")   # sha при перезаписи

    def test_northling_path_traversal(self):
        b = mk(northling.Northling, "northling", github_token="x")
        b.handle_update(msg("/folder ../etc"))
        self.assertEqual(b.current_folder(42), "img/uploads")

    def test_token_not_leaked(self):
        c = core.BotConfig("x", {"token": "1234567:" + "A" * 35, "options": {"github_token": "ghp_secretsecret"}})
        s = json.dumps(c.redacted()); self.assertNotIn("secretsecret", s); self.assertNotIn("A" * 35, s)

    def test_config_perm(self):
        c = core.BotConfig("t1", {"token": "x"}); c.save()
        self.assertEqual(oct(os.stat(c.path).st_mode)[-3:], "640")


if __name__ == "__main__":
    unittest.main(verbosity=1)
