from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

import server
from backend.launcher_settings import LauncherSettings, service_proxy


class LauncherSettingsTests(unittest.TestCase):
    def test_lan_static_files_are_limited_to_web_resources(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "assets").mkdir()
            (root / "assets" / "app.mjs").write_text("export {}", encoding="utf-8")
            (root / "index.html").write_text("Paper Lantern", encoding="utf-8")
            (root / "internal.txt").write_text("test", encoding="utf-8")
            with patch.multiple(server, RESOURCE_DIR=root, CONFIG_FILE=root / "internal.txt"), \
                 server.create_server(0) as app:
                # Exercise the LAN policy without opening a public listener.
                app.server_address = ("0.0.0.0", app.server_port)
                threading.Thread(target=app.serve_forever, args=(0.05,), daemon=True).start()
                conn = HTTPConnection("127.0.0.1", app.server_port, timeout=3)
                try:
                    for path, status in [("/", 200), ("/assets/app.mjs", 200), ("/internal.txt", 404)]:
                        conn.request("GET", path)
                        response = conn.getresponse()
                        self.assertEqual(response.status, status)
                        if path.endswith(".mjs"):
                            self.assertEqual(response.headers.get_content_type(), "text/javascript")
                        response.read()
                finally:
                    conn.close()
                    app.shutdown()

    def test_settings_round_trip_and_local_browser_address(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env" / "launcher.json"
            self.assertEqual(LauncherSettings.load(path), LauncherSettings())
            settings = LauncherSettings.parse("0.0.0.0", "0", True, "localhost", "7891")
            self.assertFalse(settings.local_only)
            self.assertEqual(settings.browser_host, "127.0.0.1")
            settings.save(path)
            self.assertEqual(LauncherSettings.load(path), settings)
            path.write_text("{}", encoding="utf-8")
            self.assertEqual(LauncherSettings.load(path), LauncherSettings())

    def test_invalid_addresses_ports_and_proxy_loop(self):
        for host, port, proxy, proxy_port in [
            ("invalid", 8000, "localhost", 7890),
            ("localhost", 65536, "localhost", 7890),
            ("localhost", 8000, "localhost", 0),
            ("localhost", 8000, "invalid", 7890),
            ("0.0.0.0", 7890, "127.0.0.1", 7890),
        ]:
            with self.subTest(host=host, port=port, proxy=proxy, proxy_port=proxy_port):
                with self.assertRaises(ValueError):
                    LauncherSettings.parse(host, port, True, proxy, proxy_port)

    @patch.dict(os.environ, {"http_proxy": "http://localhost:1234", "https_proxy": "http://localhost:1234", "no_proxy": "localhost"})
    def test_proxy_only_for_outbound_requests_and_restores_environment(self):
        requests = []

        class TestProxy(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"proxied")

            def do_CONNECT(self):
                requests.append(self.path)
                self.send_response(502)
                self.end_headers()

            def log_message(self, *args):
                pass

        with tempfile.TemporaryDirectory() as folder, patch.object(server, "CONFIG_FILE", Path(folder)):
            with ThreadingHTTPServer(("127.0.0.1", 0), TestProxy) as proxy, server.create_server(0, "127.0.0.1") as app:
                for listener in (proxy, app):
                    threading.Thread(target=listener.serve_forever, args=(0.05,), daemon=True).start()
                try:
                    settings = LauncherSettings(proxy_enabled=True, proxy_port=proxy.server_port)
                    with service_proxy(settings):
                        with urllib.request.urlopen("http://paper.invalid/test", timeout=3) as response:
                            self.assertEqual(response.read(), b"proxied")
                        with self.assertRaises(urllib.error.URLError):
                            urllib.request.urlopen("https://paper.invalid/test", timeout=3)
                        with urllib.request.urlopen(f"http://127.0.0.1:{app.server_port}/api/health", timeout=3) as response:
                            self.assertEqual(json.load(response)["app"], "Paper Lantern")
                        self.assertEqual(requests, ["http://paper.invalid/test", "paper.invalid:443"])
                    self.assertEqual(os.environ["http_proxy"], "http://localhost:1234")
                    self.assertEqual(os.environ["https_proxy"], "http://localhost:1234")
                    self.assertEqual(os.environ["no_proxy"], "localhost")
                finally:
                    app.shutdown()
                    proxy.shutdown()

    def test_explicit_proxy_does_not_retry_ai_directly(self):
        request = urllib.request.Request("https://paper.invalid")
        with service_proxy(LauncherSettings(proxy_enabled=True)), \
             patch("urllib.request.urlopen", side_effect=ConnectionResetError), \
             patch("urllib.request.build_opener") as direct:
            with self.assertRaises(ConnectionResetError):
                server.open_ai_request(request, 3)
            direct.assert_not_called()
