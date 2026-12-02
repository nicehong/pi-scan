"""검사가 끝나자마자 창을 닫아도 '검사 중'으로 잘못 묻지 않음 (0.5.23 화면 자동 시험 실패 재현).
창(WebView2)의 응답이 늦어도 검사 스레드는 창에 알리느라 멈추지 않는다 — 알림은 전담 스레드가 보냄. 합성 자료만."""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["APPDATA"] = tempfile.mkdtemp()

import app  # noqa: E402
from pii import settings as cfg  # noqa: E402

SAMPLES = os.path.join(ROOT, "tests", "samples")


class SlowWindow:
    """닫기 처리 중인 창처럼 evaluate_js 가 한참 돌아오지 않음."""

    def __init__(self):
        self.calls = []
        self.block = threading.Event()

    def evaluate_js(self, js):
        self.calls.append(js[:20])
        self.block.wait(20)


class CloseRaceTest(unittest.TestCase):
    def test_finished_scan_closes_without_question(self):
        s = cfg.defaults()
        s.update(workers=1, keep_last_result=True)
        cfg.save(s)
        a = app.Api("desktop")
        w = SlowWindow()
        a._window = w
        f = os.path.join(SAMPLES, "10_업무메모.txt")
        a.start_scan([f], s)
        t = time.time()
        a._scanner.wait(30)
        self.assertLess(time.time() - t, 15, "검사 스레드가 창 알림을 기다리며 멈춤")
        self.assertFalse(a._scanner.running)
        self.assertEqual(a.close_warning(), "")            # 끝난 검사 — 묻지 않고 닫힘
        w.block.set()
        a._shutdown()


if __name__ == "__main__":
    unittest.main()
