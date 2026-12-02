"""글자 인식 응답 없음 안전장치 (D-119 B1): 보안 프로그램이 tesseract.exe 를 멈추면 한 번의 인식이 끝나지 않는다.
시간 제한(pytesseract timeout)에 걸리면 이미지는 '검사 못함', 동영상은 그 화면만 건너뛰고 '일부만 검사',
같은 파일에서 3번 넘으면 나머지 인식은 부르지 않는다. 실제로 멈추게 할 수 없어 image_to_string 을 바꿔 시험. 합성 자료만."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii import settings as cfg  # noqa: E402
from pii.scanner import scan_file  # noqa: E402


def _timeout(*a, **k):
    calls.append(k.get("timeout"))
    raise RuntimeError("Tesseract process timeout")


calls: list = []


@unittest.skipUnless(shutil.which("tesseract") or os.name == "nt", "글자 인식 구성요소 없음")
class OcrTimeoutTest(unittest.TestCase):
    def setUp(self):
        calls.clear()
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_image_cannot_with_reason(self):
        from PIL import Image
        p = os.path.join(self.d, "화면.png")
        Image.new("RGB", (200, 100), "white").save(p)
        with mock.patch("pytesseract.image_to_string", _timeout):
            r = scan_file(p, dict(cfg.defaults(), ocr_timeout=5))
        self.assertEqual(r["status"], "cannot")
        self.assertIn("글자 인식 응답 없음", r["message"])
        self.assertEqual(calls, [5.0])                       # 시간 제한을 넘겨 부름

    def test_video_skips_frames_then_stops(self):
        try:
            import av  # noqa: F401
        except ImportError:
            self.skipTest("PyAV 없음")
        from test_cancel import make_blank_video
        p = os.path.join(self.d, "녹화.mp4")
        make_blank_video(p, seconds=20)
        with mock.patch("pytesseract.image_to_string", _timeout):
            r = scan_file(p, dict(cfg.defaults(), video_frame_interval=1, video_adaptive=False))
        self.assertNotEqual(r["status"], "cannot")           # 동영상 전체를 '검사 못함'으로 만들지 않음
        self.assertEqual(r["partial"], {"reason": "ocr_timeout", "count": 3})
        self.assertTrue(r["message"].startswith("⚠ 일부만 검사 — 글자 인식 응답 없음 3번"))
        self.assertEqual(len(calls), 3)                      # 3번 응답 없으면 그 뒤 화면은 부르지 않음

    def test_normal_ocr_unaffected(self):
        from PIL import Image, ImageDraw
        p = os.path.join(self.d, "글자.png")
        img = Image.new("RGB", (900, 120), "white")
        ImageDraw.Draw(img).text((10, 40), "TEL 010-5234-5678", fill="black")
        img.save(p)
        r = scan_file(p, cfg.defaults())
        self.assertNotIn("partial", r)


if __name__ == "__main__":
    unittest.main()
