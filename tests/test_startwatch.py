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


class DriveProbe(unittest.TestCase):
    """D-169: 대답하지 않는 드라이브 하나가 드라이브 목록(그리고 시작 화면)을 멈추게 하지 않음."""

    def test_hung_drive_marked_and_others_listed(self):
        import time
        import app
        hang = threading.Event()

        def info(c):
            if c == "Z":
                hang.wait(5)            # 끊긴 네트워크 드라이브처럼 대답하지 않음
            return {"label": "자료", "kind": "로컬 디스크", "ready": True, "size": "1 / 2GB 사용"}
        t0 = time.monotonic()
        with self.assertLogs("pi-scan", "WARNING") as cm:
            out = app.probe_drives(["C", "D", "Z"], info, 0.3)
        hang.set()
        self.assertLess(time.monotonic() - t0, 2.0)
        self.assertEqual([d["name"] for d in out], ["C:", "D:", "Z:"])
        self.assertTrue(out[0]["ready"] and out[1]["ready"])
        self.assertEqual((out[2]["ready"], out[2]["kind"]), (False, "응답 없음"))
        self.assertEqual(out[0]["path"], "C:\\")
        self.assertIn("Z", cm.output[0])

    def test_error_drive_not_ready(self):
        import app

        def info(c):
            raise OSError("bad")
        out = app.probe_drives(["E"], info, 0.3)
        self.assertFalse(out[0]["ready"])

    def test_start_screen_does_not_wait_for_drives(self):
        js = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui", "app.js"), encoding="utf-8").read()
        body = js[js.index("async function init()"):]
        body = body[:body.index("\n}\n")]
        self.assertNotIn('await call("list_drives")', body)
        self.assertLess(body.index('boot.classList.add("done")'), body.index('call("list_drives")'))


class StartLogging(unittest.TestCase):
    """D-170: 빈 창일 때 어느 단계까지 갔는지·오류를 로그로 알 수 있게."""

    def test_mark_logs_step_and_time(self):
        with self.assertLogs("pi-scan", "INFO") as cm:
            startwatch.mark("창을 만듦")
        self.assertRegex(cm.output[0], r"시작 단계: 창을 만듦 \(\d+\.\d초\)")

    def test_thread_exception_logged(self):
        old_sys, old_thr = sys.excepthook, threading.excepthook
        try:
            startwatch.install_excepthooks()

            def boom():
                raise ValueError("시험 오류")
            with self.assertLogs("pi-scan", "ERROR") as cm:
                t = threading.Thread(target=boom, name="시험스레드")
                t.start()
                t.join()
            self.assertIn("시험스레드", cm.output[0])
            self.assertIn("ValueError", cm.output[0])
        finally:
            sys.excepthook, threading.excepthook = old_sys, old_thr

    def test_client_error_logged_and_capped(self):
        import app
        api = app.Api.__new__(app.Api)
        with self.assertLogs("pi-scan", "ERROR") as cm:
            self.assertTrue(api.client_error("TypeError: x is undefined " + "가" * 2000))
        self.assertIn("화면 스크립트 오류: TypeError", cm.output[0])
        self.assertLess(len(cm.output[0]), 700)

    def test_ui_reports_errors_without_token(self):
        js = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui", "app.js"), encoding="utf-8").read()
        self.assertIn('window.addEventListener("error"', js)
        self.assertIn('window.addEventListener("unhandledrejection"', js)
        self.assertIn('split("?")[0]', js)          # 브라우저 화면 주소의 접속 값(?t=)을 로그에 남기지 않음
        self.assertIn('reportErr("시작 실패', js)

    def test_webview2_version_safe(self):
        self.assertIsInstance(startwatch.webview2_version(), str)


class FailRetry(unittest.TestCase):
    """D-171: WebView2 시작 실패 신호를 받으면 30초 기다리지 않고 다른 설정으로 다시 띄우거나 바로 묻는다."""

    def test_fail_signal_from_pywebview_log(self):
        ev = threading.Event()
        h = startwatch.FailSignal(ev)
        pw = logging.getLogger("pywebview")
        pw.addHandler(h)
        try:
            pw.error("WebView2 initialization failed with exception:\n (0x8007139F)")
        finally:
            pw.removeHandler(h)
        self.assertTrue(ev.is_set())

    def test_failure_triggers_retry_immediately(self):
        import time
        failed = threading.Event()
        failed.set()
        on_fail = mock.Mock(return_value=True)
        ask = mock.Mock()
        t0 = time.monotonic()
        with self.assertLogs("pi-scan", "ERROR"):
            r = startwatch.watch(threading.Event(), ask, mock.Mock(), timeout=30, failed=failed, on_fail=on_fail)
        self.assertEqual(r, "retry")
        self.assertLess(time.monotonic() - t0, 2)
        on_fail.assert_called_once()
        ask.assert_not_called()

    def test_failure_in_compat_asks_at_once(self):
        failed = threading.Event()
        failed.set()
        fb = mock.Mock()
        msgs = []
        with self.assertLogs("pi-scan", "INFO"):
            r = startwatch.watch(threading.Event(), lambda m: msgs.append(m) or True, fb, timeout=30,
                                 failed=failed, on_fail=lambda: False)
        self.assertEqual(r, "fallback")
        fb.assert_called_once()
        self.assertIn("시작하지 못했습니다", msgs[0])

    def test_compat_marker_follows_runtime_version(self):
        import tempfile
        import app
        with tempfile.TemporaryDirectory() as d, mock.patch.object(app.cfg, "data_dir", return_value=d), \
                mock.patch.object(app.startwatch, "webview2_version", return_value="158.0.4370.61"):
            self.assertFalse(app._compat_marked())
            app._mark_compat()
            self.assertTrue(app._compat_marked())
            with mock.patch.object(app.startwatch, "webview2_version", return_value="159.0.1.1"):
                self.assertFalse(app._compat_marked())     # WebView2 판이 바뀌면 기본 방식부터 다시


class BrowserFallback(unittest.TestCase):
    """D-172: '예'를 누르면 브라우저 화면이 별도 프로그램으로 뜨고, 두 방식 모두 실패한 PC 는 다음부터 바로 브라우저 화면."""

    def test_fallback_spawns_separate_browser_process(self):
        import inspect
        import app
        src = inspect.getsource(app.run_desktop)
        body = src[src.index("def fallback_to_browser"):src.index("def on_loaded")]
        self.assertIn('_spawn_self(["--browser"])', body)
        self.assertNotIn("threading.Thread(target=run_browser", body)

    def test_spawn_self_command(self):
        import app
        with mock.patch.object(app.subprocess, "Popen") as po, mock.patch.object(app.sys, "frozen", True, create=True), \
                mock.patch.object(app.sys, "executable", "C:/PI-SCAN/PI-SCAN.exe"):
            app._spawn_self(["--browser"])
        self.assertEqual(po.call_args[0][0], ["C:/PI-SCAN/PI-SCAN.exe", "--browser"])

    def test_failed_flag_skips_window_until_runtime_changes(self):
        import tempfile
        import app
        with tempfile.TemporaryDirectory() as d, mock.patch.object(app.cfg, "data_dir", return_value=d), \
                mock.patch.object(app.startwatch, "webview2_version", return_value="158.0.4370.61"):
            self.assertFalse(app._flag_matches("webview2_failed.txt"))
            app._mark_flag("webview2_failed.txt")
            self.assertTrue(app._flag_matches("webview2_failed.txt"))
            with mock.patch.dict(sys.modules, {"webview": mock.Mock()}), mock.patch.object(app.sys, "argv", ["PI-SCAN.exe"]), \
                    self.assertLogs("pi-scan", "INFO"):
                self.assertFalse(app.run_desktop())          # main 이 브라우저 화면으로 넘어감
            with mock.patch.object(app.startwatch, "webview2_version", return_value="159.0.1.1"):
                self.assertFalse(app._flag_matches("webview2_failed.txt"))

    def test_browser_idle_exit(self):
        import time
        import app
        api = mock.Mock()
        api._scanner.running = False
        api._enc_running.return_value = False
        api._tidy.running = False
        srv = mock.Mock()
        app._SEEN[0] = time.monotonic() - 10
        with self.assertLogs("pi-scan", "INFO"):
            app._browser_idle_exit(api, srv, idle=1, tick=0.01)
        srv.shutdown.assert_called_once()
        api._shutdown.assert_called_once()

    def test_browser_not_exit_while_scanning(self):
        import time
        import app
        api = mock.Mock()
        api._scanner.running = True
        srv = mock.Mock()
        app._SEEN[0] = time.monotonic() - 10
        t = threading.Thread(target=app._browser_idle_exit, args=(api, srv, 1, 0.01), daemon=True)
        t.start()
        t.join(0.2)
        self.assertTrue(t.is_alive())
        srv.shutdown.assert_not_called()
        api._scanner.running = False          # 끝나면 정리되게
        api._enc_running.return_value = False
        api._tidy.running = False
        t.join(1)

    def test_ui_pings_in_browser_mode(self):
        js = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui", "app.js"), encoding="utf-8").read()
        self.assertIn('call("ping")', js)


if __name__ == "__main__":
    unittest.main()
