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


class ScaledLimitAndSwitch(unittest.TestCase):
    """시간 제한을 이미지 크기에 맞춤 · 검사 중 글자 인식 끔 알림 (D-121)."""

    def test_limit_grows_with_pixels(self):
        from types import SimpleNamespace as N
        from pii.extractors.binary import ocr_timeout_for
        self.assertEqual(ocr_timeout_for(N(width=4000, height=3000), {}), 120)        # 보통 사진은 2분
        self.assertEqual(ocr_timeout_for(N(width=20000, height=10000), {}), 400)      # 2억 화소는 100만 화소당 2초
        self.assertEqual(ocr_timeout_for(N(width=100, height=100), {"ocr_timeout": 5}), 5)

    def test_switch_via_function_or_shared_dict(self):
        from pii.extractors.binary import OCR_OFF_KEY, ocr_switched_off
        self.assertFalse(ocr_switched_off({}))
        self.assertTrue(ocr_switched_off({"_ocr_off_fn": lambda: True}))
        self.assertTrue(ocr_switched_off({"_progress_box": ({OCR_OFF_KEY: True}, "j1")}))
        self.assertFalse(ocr_switched_off({"_progress_box": ({}, "j1")}))


@unittest.skipUnless(shutil.which("tesseract") or os.name == "nt", "글자 인식 구성요소 없음")
class StallAcrossFiles(unittest.TestCase):
    """여러 파일에서 응답 없음이 이어지면 검사를 일시 중지하고 묻는다 — 끄고 계속·그대로 계속 (D-121)."""

    def setUp(self):
        from PIL import Image
        calls.clear()
        self.d = tempfile.mkdtemp()
        for i in range(5):
            Image.new("RGB", (120, 60), "white").save(os.path.join(self.d, f"사진{i}.png"))
        with open(os.path.join(self.d, "메모.txt"), "w", encoding="utf-8") as fh:
            fh.write("연락처 010-5234-5678\n")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def run_until_alert(self, sc):
        import time
        t = time.time()
        while time.time() - t < 60 and not sc.progress().get("ocr_alert"):
            time.sleep(0.05)
        return sc.progress()

    def test_off_then_continue(self):
        import time
        from pii.scanner import Scanner
        with mock.patch("pytesseract.image_to_string", _timeout):
            sc = Scanner()
            sc.start([self.d], dict(cfg.defaults(), workers=1, reuse_unchanged=False, ocr_timeout=1))
            p = self.run_until_alert(sc)
            self.assertEqual(p["ocr_alert"], {"files": 3})
            self.assertEqual(p["state"], "paused")                    # 묻는 동안 멈춤
            n = len(calls)
            sc.ocr_decision("off")
            sc.wait(60)
        self.assertEqual(len(calls), n)                               # 끈 뒤에는 글자 인식을 부르지 않음
        files = {f["name"]: f for f in sc.files}
        self.assertEqual(len(files), 6)
        off = [f for f in files.values() if "글자 인식을 끔" in f["message"]]
        self.assertEqual(len(off), 2)
        self.assertEqual(files["메모.txt"]["status"], "detected")    # 글자 인식과 상관없는 파일은 그대로 검사
        self.assertIsNone(sc.progress()["ocr_alert"])

    def test_keep_does_not_ask_again(self):
        from pii.scanner import Scanner
        with mock.patch("pytesseract.image_to_string", _timeout):
            sc = Scanner()
            sc.start([self.d], dict(cfg.defaults(), workers=1, reuse_unchanged=False, ocr_timeout=1))
            self.run_until_alert(sc)
            sc.ocr_decision("keep")
            sc.wait(60)
        self.assertEqual(len(calls), 5)                               # 다섯 장 모두 시도
        self.assertEqual(sc.ocr_stall_files, 5)
        self.assertIsNone(sc.ocr_alert)


@unittest.skipIf(os.name == "nt", "가짜 글자 인식 프로그램이 셸 스크립트")
class StallWithWorkers(unittest.TestCase):
    """여러 작업자(별도 프로세스)에서도: 응답하지 않는 글자 인식 프로그램(가짜, 잠만 잠)을 실제로 끝내고,
    파일 3개에서 이어지면 묻고, [글자 인식 끄고 계속]이 공유 사전으로 작업자에게 전해진다 (D-121)."""

    def test_workers_off(self):
        import time
        from PIL import Image
        from pii.scanner import Scanner
        d = tempfile.mkdtemp()
        try:
            exe = os.path.join(d, "tesseract")
            with open(exe, "w") as fh:
                fh.write("#!/bin/sh\nsleep 30\n")
            os.chmod(exe, 0o755)
            src = os.path.join(d, "src")
            os.makedirs(src)
            for i in range(8):
                Image.new("RGB", (120, 60), "white").save(os.path.join(src, f"사진{i}.png"))
            sc = Scanner()
            t0 = time.time()
            sc.start([src], dict(cfg.defaults(), workers=2, reuse_unchanged=False, ocr_timeout=1, tesseract_path=exe))
            while time.time() - t0 < 90 and not sc.progress().get("ocr_alert"):
                time.sleep(0.1)
            self.assertTrue(sc.progress().get("ocr_alert"), "묻지 않음")
            sc.ocr_decision("off")
            sc.wait(90)
            self.assertLess(time.time() - t0, 60)
            msgs = [f["message"] for f in sc.files]
            self.assertEqual(len(msgs), 8)
            self.assertTrue(any("글자 인식 응답 없음" in m for m in msgs))
            self.assertTrue(any("글자 인식을 끔" in m for m in msgs), msgs)
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
