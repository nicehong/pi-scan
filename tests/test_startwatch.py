"""시작 감시 (D-168): 화면(WebView2)이 열리지 않으면 기록하고 묻고, 고르면 브라우저 화면으로."""
import logging
import os
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii import startwatch  # noqa: E402


class StartWatch(unittest.TestCase):
    def test_loaded_in_time_asks_nothing(self):
        ev = threading.Event()
        ev.set()
        ask = mock.Mock()
        self.assertEqual(startwatch.watch(ev, ask, mock.Mock(), timeout=0.01), "ok")
        ask.assert_not_called()

    def test_not_loaded_logs_with_free_space(self):
        ev = threading.Event()
        with self.assertLogs("pi-scan", "ERROR") as cm:
            self.assertEqual(startwatch.watch(ev, None, None, timeout=0.01), "logged")
        self.assertIn("열리지 않음", cm.output[0])
        self.assertIn("남은 공간", cm.output[0])

    def test_yes_falls_back_no_keeps_waiting(self):
        fb = mock.Mock()
        with self.assertLogs("pi-scan", "INFO"):
            self.assertEqual(startwatch.watch(threading.Event(), lambda m: True, fb, timeout=0.01), "fallback")
        fb.assert_called_once()
        fb = mock.Mock()
        with self.assertLogs("pi-scan", "INFO"):
            self.assertEqual(startwatch.watch(threading.Event(), lambda m: False, fb, timeout=0.01), "wait")
        fb.assert_not_called()

    def test_loaded_while_asking_keeps_window(self):
        ev = threading.Event()
        fb = mock.Mock()

        def ask(msg):
            ev.set()            # 알림 창을 보는 사이에 화면이 열림
            return True
        with self.assertLogs("pi-scan", "INFO"):
            self.assertEqual(startwatch.watch(ev, ask, fb, timeout=0.01), "ok")
        fb.assert_not_called()

    def test_ask_error_does_not_crash(self):
        def ask(msg):
            raise OSError("no user32")
        with self.assertLogs("pi-scan", "ERROR"):
            self.assertEqual(startwatch.watch(threading.Event(), ask, mock.Mock(), timeout=0.01), "logged")

    def test_message_mentions_low_space_only_when_low(self):
        low = startwatch.stuck_message(30, "C:", 400 * 1024 ** 2)
        self.assertIn("C: 드라이브 남은 공간이 0.4GB", low)
        self.assertIn("브라우저", low)
        ok = startwatch.stuck_message(30, "C:", 50 * 1024 ** 3)
        self.assertNotIn("남은 공간", ok)
        self.assertNotIn("남은 공간", startwatch.stuck_message(30, "C:", None))

    def test_pywebview_errors_go_to_app_log(self):
        import tempfile
        from pii import applog
        with tempfile.TemporaryDirectory() as d, mock.patch.object(applog, "data_dir", return_value=d), \
                mock.patch("pii.settings.secure_data_dir", return_value=d):
            pw = logging.getLogger("pywebview")
            before = list(pw.handlers)
            try:
                path = applog.setup_logging()
                pw.error("WebView2 initialization failed with exception: test")
                for h in pw.handlers:
                    h.flush()
                with open(path, encoding="utf-8") as fh:
                    self.assertIn("[화면 부품] WebView2 initialization failed", fh.read())
            finally:
                for h in list(pw.handlers):
                    if h not in before:
                        pw.removeHandler(h)
                        h.close()
                lg = logging.getLogger("pi-scan")
                for h in list(lg.handlers):
                    if getattr(h, "baseFilename", "").startswith(d):
                        lg.removeHandler(h)
                        h.close()


if __name__ == "__main__":
    unittest.main()
