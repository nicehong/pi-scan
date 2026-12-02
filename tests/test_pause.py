"""일시 중지가 큰 파일에서도 바로 듣고, [계속]하면 그 자리부터 이어서 같은 결과 (D-104). 합성 자료만."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii import settings as cfg  # noqa: E402
from pii.scanner import Scanner  # noqa: E402


@unittest.skipUnless(shutil.which("tesseract") or os.name == "nt", "글자 인식 구성요소 없음")
class PauseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import av  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("PyAV 없음")
        from test_cancel import make_blank_video
        cls.d = tempfile.mkdtemp()
        cls.one = os.path.join(cls.d, "one")
        cls.many = os.path.join(cls.d, "many")
        os.makedirs(cls.one)
        os.makedirs(cls.many)
        make_blank_video(os.path.join(cls.one, "빈화면.mp4"), seconds=90)
        for n in ("a", "b", "c"):
            shutil.copy(os.path.join(cls.one, "빈화면.mp4"), os.path.join(cls.many, n + ".mp4"))
        cls.queue = os.path.join(cls.d, "queue")                    # 작업자보다 파일이 많음: 동영상 3개 + 작은 파일 6개
        os.makedirs(cls.queue)
        for n in ("a", "b", "c"):
            shutil.copy(os.path.join(cls.one, "빈화면.mp4"), os.path.join(cls.queue, n + ".mp4"))
        for i in range(6):
            with open(os.path.join(cls.queue, f"z메모{i}.txt"), "w", encoding="utf-8") as fh:
                fh.write("연락처 010-5234-5678\n")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    def pause_and_resume(self, folder, workers):
        sc = Scanner()
        sc.start([folder], dict(cfg.defaults(), workers=workers, reuse_unchanged=False, video_frame_interval=0.5))
        time.sleep(3)
        self.assertTrue(sc.running, "시험 영상이 너무 빨리 끝남")
        sc.pause()
        t = time.time()
        while sc.progress()["pause_settling"] > 0 and time.time() - t < 30:
            time.sleep(0.1)
        settle = time.time() - t
        before = [(f["name"], f["frac"]) for f in sc.progress()["current_files"]]
        time.sleep(2)
        after = [(f["name"], f["frac"]) for f in sc.progress()["current_files"]]
        sc.resume()
        sc.wait(300)
        return sc, settle, before, after

    def test_single_file(self):
        sc, settle, before, after = self.pause_and_resume(self.one, 1)
        self.assertLess(settle, 3)
        self.assertEqual(before, after)                    # 멈춘 동안 진행하지 않음
        self.assertEqual(sc.state, "done")
        self.assertEqual(len(sc.files), 1)

    def test_workers_pause_inside_file(self):
        sc, settle, before, after = self.pause_and_resume(self.many, 3)
        self.assertLess(settle, 10)                        # 전에는 읽던 파일을 끝까지 마쳐야 멈췄음
        self.assertTrue(before)
        self.assertEqual(before, after)
        self.assertEqual(sc.state, "done")
        self.assertEqual(sorted(f["name"] for f in sc.files), ["a.mp4", "b.mp4", "c.mp4"])


    def test_sleep_time_excluded(self):
        """PC 절전(시계가 크게 건너뜀)은 걸린 시간에서 뺌 (D-107). 시계를 100초 앞당겨 흉내."""
        import pii.scanner as sm
        real = time.time
        shift = {"s": 0.0}

        class FakeTime:
            def __getattr__(self, k):
                return getattr(time, k)

            @staticmethod
            def time():
                return real() + shift["s"]
        old = sm.time
        sm.time = FakeTime()
        try:
            sc = Scanner()
            sc.start([self.one], dict(cfg.defaults(), workers=1, reuse_unchanged=False, video_frame_interval=0.5))
            time.sleep(2.5)
            self.assertTrue(sc.running)
            shift["s"] = 100.0
            sc.wait(300)
        finally:
            sm.time = old
        self.assertGreater(sc.slept_total, 90)
        self.assertLess(sc.summary()["elapsed"], 60)


    def test_queued_files_are_not_settling(self):
        """작업자가 모두 멈춘 파일을 읽는 중이면, 대기열에 미리 들어간 파일은 '대기 중'이고 '멈추는 중'이 끝남 (D-117)."""
        sc = Scanner()
        sc.start([self.queue], dict(cfg.defaults(), workers=3, reuse_unchanged=False, video_frame_interval=0.5))
        time.sleep(3)
        sc.pause()
        t = time.time()
        while sc.progress()["pause_settling"] > 0 and time.time() - t < 30:
            time.sleep(0.2)
        settle = time.time() - t
        files = sc.progress()["current_files"]
        sc.resume()
        sc.wait(300)
        self.assertLess(settle, 10)
        self.assertTrue(any(f["queued"] for f in files), files)
        self.assertTrue(all(f["held"] for f in files if not f["queued"]))
        self.assertEqual(len(sc.files), 9)


if __name__ == "__main__":
    unittest.main()
