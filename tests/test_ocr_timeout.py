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
from _ocr_env import engine_settings  # noqa: E402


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
        r = scan_file(p, dict(cfg.defaults(), **engine_settings()))      # 낮은 엔진 환경 (D-144)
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


def _slow_timeout(*a, **k):
    import time
    time.sleep(0.25)                      # 검사 도중에 선택할 수 있게 조금 걸리게
    return _timeout(*a, **k)


@unittest.skipUnless(shutil.which("tesseract") or os.name == "nt", "글자 인식 구성요소 없음")
class StallAcrossFiles(unittest.TestCase):
    """여러 파일에서 응답 없음이 이어지면 알린다 — 검사는 멈추지 않고(기본: 응답 없는 파일만 건너뛰고 계속), 수는 계속 갱신,
    [글자 인식 끄고 계속]을 고르면 남은 파일은 글자 인식 없이 (D-121, 사용자 결정 2026-12-02)."""

    def setUp(self):
        from PIL import Image
        calls.clear()
        self.d = tempfile.mkdtemp()
        for i in range(7):
            Image.new("RGB", (120, 60), "white").save(os.path.join(self.d, f"사진{i}.png"))
        with open(os.path.join(self.d, "메모.txt"), "w", encoding="utf-8") as fh:
            fh.write("연락처 010-5234-5678\n")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def watch(self, sc, until):
        import time
        seen, t = [], time.time()
        while sc.running and time.time() - t < 60:
            p = sc.progress()
            seen.append((p["state"], (p.get("ocr_alert") or {}).get("files")))
            if until(p):
                return p, seen
            time.sleep(0.02)
        return sc.progress(), seen

    def test_alert_does_not_pause_and_counts_up(self):
        from pii.scanner import Scanner
        with mock.patch("pytesseract.image_to_string", _slow_timeout):
            sc = Scanner()
            sc.start([self.d], dict(cfg.defaults(), workers=1, reuse_unchanged=False, ocr_timeout=1))
            _, seen = self.watch(sc, lambda p: False)
            sc.wait(60)
        self.assertNotIn("paused", [s for s, _ in seen])             # 알려도 멈추지 않음
        counts = [n for _, n in seen if n]
        self.assertEqual(counts[0], 3)                                # 파일 3개째부터 알림
        self.assertGreater(max(counts), 3)                            # 수는 계속 갱신 (창을 되풀이하지 않고 경고 줄에)
        self.assertEqual(sc.ocr_alert, {"files": 7})                  # 마지막 파일까지 (끝난 뒤에는 진행 정보에 안 나옴)
        self.assertEqual(len(calls), 7)                               # 남은 파일도 글자 인식을 계속 시도
        self.assertEqual(sc.ocr_stall_files, 7)

    def test_off_then_continue(self):
        from pii.scanner import Scanner
        with mock.patch("pytesseract.image_to_string", _slow_timeout):
            sc = Scanner()
            sc.start([self.d], dict(cfg.defaults(), workers=1, reuse_unchanged=False, ocr_timeout=1))
            p, _ = self.watch(sc, lambda p: p.get("ocr_alert"))
            self.assertEqual(p["ocr_alert"], {"files": 3})
            n = len(calls)
            sc.ocr_decision("off")
            sc.wait(60)
        self.assertLessEqual(len(calls), n + 1)                       # 끈 뒤에는 (읽던 한 장 말고는) 부르지 않음
        files = {f["name"]: f for f in sc.files}
        self.assertEqual(len(files), 8)
        off = [f for f in files.values() if "글자 인식을 끔" in f["message"]]
        self.assertGreaterEqual(len(off), 3)
        self.assertEqual(files["메모.txt"]["status"], "detected")    # 글자 인식과 상관없는 파일은 그대로 검사
        self.assertIsNone(sc.ocr_alert)

    def test_skip_changes_nothing(self):
        from pii.scanner import Scanner
        sc = Scanner()
        sc.ocr_alert = {"files": 3}
        sc.ocr_decision("skip")
        self.assertEqual(sc.ocr_alert, {"files": 3})                  # 이미 그렇게 검사 중 — 경고 줄은 그대로
        self.assertFalse(sc.ocr_off)


@unittest.skipIf(os.name == "nt", "가짜 글자 인식 프로그램이 셸 스크립트")
class StallWithWorkers(unittest.TestCase):
    """여러 작업자(별도 프로세스)에서도: 응답하지 않는 글자 인식 프로그램(가짜, 잠만 잠)을 실제로 끝내고,
    파일 3개에서 이어지면 알리고(멈추지 않음), [글자 인식 끄고 계속]이 공유 사전으로 작업자에게 전해진다 (D-121)."""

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
            self.assertTrue(sc.progress().get("ocr_alert"), "알리지 않음")
            self.assertNotEqual(sc.progress()["state"], "paused")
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
