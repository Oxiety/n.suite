import os
import sys
import tempfile
import unittest
from urllib.request import ProxyHandler

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

from nproxy.proxy import ProxyConfig, ProxyError, build_opener, load_config, proxy_url, save_config


class ProxyTests(unittest.TestCase):
    def test_disabled_opener_bypasses_environment(self):
        opener = build_opener(ProxyConfig())
        # Пустой ProxyHandler({}) не регистрируется в opener (у него нет *_open методов), но и дефолтный
        # ProxyHandler, читающий http(s)_proxy из окружения, из-за него не добавляется — это и нужно.
        handlers = [h for h in opener.handlers if isinstance(h, ProxyHandler)]
        self.assertEqual([h.proxies for h in handlers if h.proxies], [])

    def test_proxy_url_quotes_credentials(self):
        cfg = ProxyConfig(True, "127.0.0.1", 8080, "user@name", "p:a/ss")
        self.assertEqual(proxy_url(cfg), "http://user%40name:p%3Aa%2Fss@127.0.0.1:8080")

    def test_opener_has_http_and_https_proxy(self):
        cfg = ProxyConfig(True, "127.0.0.1", 8080, "u", "p")
        opener = build_opener(cfg)
        handlers = [h for h in opener.handlers if isinstance(h, ProxyHandler)]
        self.assertTrue(handlers)
        self.assertIn("https", handlers[0].proxies)
        self.assertIn("http", handlers[0].proxies)

    def test_save_load_permissions(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "proxy.json")
            cfg = ProxyConfig(True, "127.0.0.1", 8080, "u", "p")
            save_config(cfg, path)
            loaded = load_config(path)
            self.assertEqual(loaded, cfg)
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o640)

    def test_reject_bad_port_and_partial_auth(self):
        with self.assertRaises(ProxyError):
            ProxyConfig(True, "localhost", 70000).validate()
        with self.assertRaises(ProxyError):
            ProxyConfig(True, "localhost", 8080, "u", "").validate()

    def test_string_false_does_not_enable(self):
        self.assertFalse(ProxyConfig.from_dict({"enabled": "false", "host": "h", "port": 1}).enabled)
        self.assertTrue(ProxyConfig.from_dict({"enabled": "true", "host": "h", "port": 1}).enabled)


if __name__ == "__main__":
    unittest.main(verbosity=2)
