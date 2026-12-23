"""Exercise the launcher with a hidden Tk window and an isolated local server."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import server

try:
    import tkinter as tk
except ImportError:
    tk = None


@unittest.skipIf(tk is None, "Tk is unavailable")
class LauncherUITests(unittest.TestCase):
    def setUp(self):
        from backend import launcher
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        root.withdraw()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name)
        # Missing logo keeps the test out of the user's notification area.
        for context in (patch.multiple(server, BASE_DIR=path, RESOURCE_DIR=path,
                                       LIBRARY_DIR=path, CONFIG_FILE=path),
                        patch.dict(os.environ, PORT="0"),
                        patch.object(launcher.webbrowser, "open", return_value=True)):
            context.start()
            self.addCleanup(context.stop)
        self.app = launcher.Launcher(root, server)
        self.addCleanup(self.app.close)
        root.update()

    def test_running_copy_stop_and_restart(self):
        app = self.app
        self.assertTrue(all(field.instate(["disabled"]) for field in app.network_fields))
        self.assertEqual(app.primary["text"], "在浏览器中打开")
        url = f"http://127.0.0.1:{app.httpd.server_port}/"
        with patch.object(app.root, "clipboard_clear"), patch.object(app.root, "clipboard_append") as copy:
            app.copy_button.invoke()
            copy.assert_called_once_with(url)
        app.secondary.invoke()
        self.assertIsNone(app.httpd)
        self.assertEqual(app.address.get(), "")
        self.assertTrue(app.copy_button.instate(["disabled"]))
        self.assertTrue(all(field.instate(["!disabled"]) for field in app.network_fields))
        app.port.set("65536")
        app.primary.invoke()
        self.assertIsNone(app.httpd)
        app.port.set("0")
        app.primary.invoke()
        self.assertIsNotNone(app.httpd)
        self.assertEqual(app.copy_button["text"], "复制")

    def test_proxy_validation_does_not_stop_active_service(self):
        app = self.app
        original = app.httpd
        app.toggle.invoke()
        self.assertTrue(all(field.instate(["disabled"]) for field in app.proxy_fields))
        app.proxy_check.invoke()
        self.assertTrue(all(field.instate(["!disabled"]) for field in app.proxy_fields))
        app.proxy_port.set("0")
        app.toggle.invoke()
        self.assertEqual(app.primary["text"], "应用并重启")
        app.primary.invoke()
        self.assertIs(app.httpd, original)
        self.assertTrue(app.expanded)
        app.proxy_port.set("7890")
        app.primary.invoke()
        self.assertIsNot(app.httpd, original)
        self.assertEqual(app.primary["text"], "在浏览器中打开")

    def test_disconnect_leaves_other_server_running(self):
        from backend.launcher import same_library
        import threading

        app = self.app
        app.stop()
        with server.create_server(0) as peer:
            threading.Thread(target=peer.serve_forever, args=(0.05,), daemon=True).start()
            try:
                app.port.set(str(peer.server_port))
                app.primary.invoke()
                self.assertEqual(app.secondary["text"], "断开连接")
                self.assertTrue(app.proxy_check.instate(["disabled"]))
                app.secondary.invoke()
                self.assertTrue(same_library("127.0.0.1", peer.server_port, server.LIBRARY_DIR))
                self.assertIsNone(app.active)
            finally:
                peer.shutdown()
