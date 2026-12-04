"""새 버전 알림 (D-99): 받기만 하고, 형식이 틀리거나 느리거나 크거나 연결이 안 되면 조용히 '확인할 수 없음'.
가짜 로컬 서버로만 시험 (밖으로 나가지 않음)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.environ["APPDATA"] = tempfile.mkdtemp()

from pii import settings as cfg  # noqa: E402
from pii import update as upd  # noqa: E402

GOOD = {"version": "9.0.1", "date": "2026-12-31", "page": "https://github.com/nicehong/pi-scan/releases/tag/v9.0.1",
        "notes": ["바뀐 점 하나", "바뀐 점 둘"], "critical": False,
        "sha256": {"PI-Scan_Setup_9.0.1.exe": "a" * 64}}
ROUTES = {}
SEEN = []


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        SEEN.append({"path": self.path, "headers": dict(self.headers)})
        kind, body = ROUTES.get(self.path, ("404", b""))
        if kind == "slow":
            time.sleep(2)
        if kind == "404":
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def finish(self):
        # 응답은 버퍼에 있다가 finish 때 나간다 — 느린 응답을 기다리다 시험 쪽이 먼저 끊은 경우는 정상
        try:
            super().finish()
        except (BrokenPipeError, ConnectionResetError):
            pass


def j(d):
    return json.dumps(d, ensure_ascii=False).encode("utf-8")


class UpdateCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        ROUTES.update({
            "/good": ("ok", j(GOOD)),
            "/same": ("ok", j(dict(GOOD, version="0.5.18"))),
            "/old": ("ok", j(dict(GOOD, version="0.4.0"))),
            "/slow": ("slow", j(GOOD)),
            "/big": ("ok", b"{" + b" " * (70 * 1024) + b"}"),
            "/badver": ("ok", j(dict(GOOD, version="9.0.1<script>"))),
            "/otherpage": ("ok", j(dict(GOOD, page="https://evil.example.com/x"))),
            "/notjson": ("ok", b"<html>nope</html>"),
        })

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()                    # listen 소켓을 닫아 ResourceWarning 방지

    def test_new_and_latest(self):
        r = upd.check("0.5.18", self.base + "/good")
        self.assertEqual((r["status"], r["version"]), ("new", "9.0.1"))
        self.assertEqual(r["notes"], ["바뀐 점 하나", "바뀐 점 둘"])
        self.assertEqual(upd.check("0.5.18", self.base + "/same")["status"], "latest")
        self.assertEqual(upd.check("0.5.18", self.base + "/old")["status"], "latest")
        self.assertTrue(upd.check("0.5.18", self.base + "/good", skip="v9.0.1")["skipped"])

    def test_failures_are_quiet(self):
        for path in ("/big", "/badver", "/otherpage", "/notjson", "/missing"):
            r = upd.check("0.5.18", self.base + path)
            self.assertEqual(r["status"], "error", path)
            self.assertIn("확인할 수 없음", r["message"])
        t = time.time()
        self.assertEqual(upd.check("0.5.18", self.base + "/slow", timeout=0.5)["status"], "error")
        self.assertLess(time.time() - t, 1.9)
        self.assertEqual(upd.check("0.5.18", "http://127.0.0.1:9/none", timeout=1)["status"], "error")   # 연결 안 됨

    def test_sends_nothing_about_user(self):
        SEEN.clear()
        upd.check("0.5.18", self.base + "/good")
        req = SEEN[-1]
        self.assertEqual(req["path"], "/good")                        # 주소에 덧붙이는 것 없음
        sent = " ".join(f"{k}: {v}" for k, v in req["headers"].items())
        self.assertNotIn("0.5.18", sent)                              # 지금 버전도 보내지 않음
        self.assertNotIn(os.environ.get("USERNAME", "@@none@@"), sent)
        self.assertNotIn("Cookie", req["headers"])

    def test_versions_and_due(self):
        self.assertTrue(upd.newer("0.5.19", "0.5.18"))
        self.assertTrue(upd.newer("0.10.0", "0.9.9"))
        self.assertTrue(upd.newer("1.0", "0.99.99"))
        self.assertFalse(upd.newer("0.5.18", "0.5.18.0"))
        self.assertFalse(upd.newer("abc", "0.5.18"))
        now = time.time()
        self.assertTrue(upd.due(None, now))
        self.assertFalse(upd.due(now - 3600, now))
        self.assertTrue(upd.due(now - 25 * 3600, now))
        self.assertTrue(upd.due(now + 3600, now))                     # 시계가 뒤로 간 경우

    def test_settings_normalize(self):
        self.assertIsNone(cfg.defaults()["update_check"])            # 처음 실행 때 물음
        self.assertTrue(cfg.normalize({"update_check": True})["update_check"])
        self.assertIsNone(cfg.normalize({"update_check": "yes"})["update_check"])
        self.assertEqual(cfg.normalize({"update_skip": "x" * 50})["update_skip"], "")

    def test_api_start_check_only_when_on_and_daily(self):
        import app
        api = app.Api("browser")
        api._update_url = self.base + "/good"
        s = cfg.load()
        s["update_check"] = None
        cfg.save(s)
        upd.save_state({})
        self.assertEqual(api.check_update(False)["status"], "not_checked")     # 아직 묻지 않음 → 확인 안 함
        api.set_update_pref(False)
        self.assertEqual(api.check_update(False)["status"], "not_checked")     # 끔
        self.assertEqual(api.check_update(True)["status"], "new")              # 버튼은 설정과 관계없이
        api.set_update_pref(True)
        upd.save_state({})
        self.assertEqual(api.check_update(False)["status"], "new")
        self.assertEqual(api.check_update(False)["status"], "not_checked")     # 하루에 한 번
        self.assertFalse(api.open_release_page("https://evil.example.com/")["ok"])
        self.assertEqual(api.update_status()["last"]["version"], "9.0.1")

    def test_verify_installer(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "PI-Scan_Setup_9.0.1.exe")
        with open(p, "wb") as fh:
            fh.write(b"installer bytes")
        good = upd.file_sha256(p)
        self.assertTrue(upd.verify_installer(p, {"PI-Scan_Setup_9.0.1.exe": good})["ok"])
        r = upd.verify_installer(p, {"PI-Scan_Setup_9.0.1.exe": "b" * 64})
        self.assertFalse(r["ok"])
        self.assertIn("다시 내려받아", r["reason"])
        self.assertFalse(upd.verify_installer(p, {})["ok"])

    def test_make_latest_json(self):
        from make_latest_json import build
        sums = "﻿" + "\n".join([f"{'c' * 64}  PI-Scan_Setup_0.5.19.exe", f"{'d' * 64}  PI-Scan_0.5.19_portable.zip"])
        body = "## PI-Scan 0.5.19\n[중요] 오탐 수정\n- **파일별 진행 막대**\n- 동영상 `속도`\n* 셋\n- 넷\n- 다섯\n- 여섯\n"
        d = build("v0.5.19", sums, body, "2026-12-03")
        self.assertEqual(d["version"], "0.5.19")
        self.assertEqual(d["page"], "https://github.com/nicehong/pi-scan/releases/tag/v0.5.19")
        self.assertEqual(d["notes"], ["파일별 진행 막대", "동영상 속도", "셋", "넷", "다섯"])
        self.assertTrue(d["critical"])
        self.assertEqual(d["sha256"]["PI-Scan_Setup_0.5.19.exe"], "c" * 64)
        self.assertEqual(upd.validate(d)["sha256"], d["sha256"])


if __name__ == "__main__":
    unittest.main()
