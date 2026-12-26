"""일시 중지가 큰 파일에서도 바로 듣고, [계속]하면 그 자리부터 이어서 같은 결과 (D-104). 합성 자료만.

시간에 기대지 않게 (2차 심층 QA ⑨, D-123): 전에는 3초 기다린 뒤 '아직 검사 중'이라고 가정해, 빈 화면 글자 인식이 빠른
리눅스 시험 서버에서 영상이 먼저 끝나 자주 실패했다. → ① 시험 전용 설정으로 화면마다 조금 기다리게 하고 ② 고정 대기 대신
'파일 안 진행이 실제로 보고됨'(동기화 지점)을 기다린 뒤 일시 중지하고 ③ 요청 → 실제 멈춤 → 재개 뒤 다시 진행을 각각 확인."""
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
        cls.queue = os.path.join(cls.d, "queue")                    # 작업자보다 파일이 많음: 동영상 4개 + 작은 파일 6개 (문서를 먼저 검사하므로 기다리는 것은 네 번째 동영상, D-198)
        os.makedirs(cls.queue)
        for n in ("a", "b", "c", "d"):
            shutil.copy(os.path.join(cls.one, "빈화면.mp4"), os.path.join(cls.queue, n + ".mp4"))
        for i in range(6):
            with open(os.path.join(cls.queue, f"z메모{i}.txt"), "w", encoding="utf-8") as fh:
                fh.write("연락처 010-5234-5678\n")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    # 시험 전용 _test_frame_sleep: 화면 하나마다 0.2초 → 설정 정리로 화면 간격이 2초가 되어 90초 영상이 45장이므로 9초 넘게.
    # 전에는 빠른 리눅스 시험 서버에서 빈 화면 글자 인식이 3초 안에 끝나 '시험 영상이 너무 빨리 끝남'으로 실패
    OPTS = dict(reuse_unchanged=False, video_frame_interval=0.5, video_adaptive=False, _test_frame_sleep=0.2)

    def wait_in_file(self, sc, timeout=120):
        """동기화 지점: 검사 중인 파일의 진행 정도가 실제로 보고될 때까지 (고정 대기 없음)."""
        t = time.time()
        while time.time() - t < timeout and sc.running:
            if any(isinstance(f["frac"], (int, float)) and f["frac"] > 0 for f in sc.progress()["current_files"]):
                return True
            time.sleep(0.05)
        self.fail("파일 안 진행이 보고되기 전에 검사가 끝남(시험 영상이 너무 짧음) 또는 시간 초과")

    def pause_and_resume(self, folder, workers):
        sc = Scanner()
        sc.start([folder], dict(cfg.defaults(), workers=workers, **self.OPTS))
        self.wait_in_file(sc)
        n = sc.progress()["flips"]
        sc.pause()                                         # ① 요청 전달
        self.assertEqual((sc.progress()["state"], sc.progress()["flips"]), ("paused", n + 1))
        t = time.time()
        while sc.progress()["pause_settling"] > 0 and time.time() - t < 30:
            time.sleep(0.1)
        settle = time.time() - t                           # ② 실제로 읽던 자리에서 멈춘 시점
        self.assertEqual(sc.progress()["pause_settling"], 0, "멈추지 않음")
        before = [(f["name"], f["frac"]) for f in sc.progress()["current_files"]]
        time.sleep(2)
        after = [(f["name"], f["frac"]) for f in sc.progress()["current_files"]]
        sc.resume()                                        # ③ 재개 뒤 다시 진행하거나 끝남
        self.assertEqual(sc.progress()["flips"], n + 2)    # 화면이 늦게 온 '멈춤' 소식을 가려내는 수 (D-259)
        t = time.time()
        moved = False
        while time.time() - t < 120 and not moved:
            now = {f["name"]: f["frac"] for f in sc.progress()["current_files"]}
            moved = not sc.running or any(isinstance(now.get(n), (int, float)) and now[n] > (fr or 0) for n, fr in before)
            time.sleep(0.05)
        self.assertTrue(moved, "재개 뒤 진행하지 않음")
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
            sc.start([self.one], dict(cfg.defaults(), workers=1, **self.OPTS))
            self.wait_in_file(sc)                          # 동기화 지점 (전에는 2.5초 고정 대기)
            shift["s"] = 100.0
            sc.wait(300)
        finally:
            sm.time = old
        self.assertGreater(sc.slept_total, 90)
        self.assertLess(sc.summary()["elapsed"], 60)


    def test_queued_files_are_not_settling(self):
        """작업자가 모두 멈춘 파일을 읽는 중이면, 대기열에 미리 들어간 파일은 '대기 중'이고 '멈추는 중'이 끝남 (D-117)."""
        sc = Scanner()
        sc.start([self.queue], dict(cfg.defaults(), workers=3, **self.OPTS))
        self.wait_in_file(sc)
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
        self.assertEqual(len(sc.files), 10)


if __name__ == "__main__":
    unittest.main()


class PauseFreezesFileTimers(unittest.TestCase):
    """일시 중지 동안 파일별 'n초째'·'마지막 진행 n초 전'이 늘지 않음 (사용자 제보 2026-12-03: 일시 중지했는데
    두 번째 파일 시간이 계속 늘어 멈추지 않은 것처럼 보임)."""

    def test_active_excludes_pauses(self):
        sc = Scanner()
        sc.pause_spans = [(100.0, 110.0), (130.0, 135.0)]
        self.assertEqual(sc._active(90.0, 140.0), 35.0)               # 50초 중 일시 중지 15초 제외
        self.assertEqual(sc._active(105.0, 140.0), 25.0)              # 시작 뒤 겹치는 부분만 제외
        sc.pause_event.set()
        sc.pause_started = 150.0
        self.assertEqual(sc._active(140.0, 160.0), 10.0)              # 지금 일시 중지 중인 구간도 제외

    @unittest.skipUnless(shutil.which("tesseract") or os.name == "nt", "글자 인식 구성요소 없음")
    def test_secs_do_not_grow_while_paused(self):
        try:
            import av  # noqa: F401
        except ImportError:
            self.skipTest("PyAV 없음")
        from test_cancel import make_blank_video
        d = tempfile.mkdtemp()
        try:
            make_blank_video(os.path.join(d, "빈화면.mp4"), seconds=60)
            sc = Scanner()
            sc.start([d], dict(cfg.defaults(), workers=1, reuse_unchanged=False, video_adaptive=False, _test_frame_sleep=0.2))
            t = time.time()
            while time.time() - t < 60 and not any((f["frac"] or 0) > 0 for f in sc.progress()["current_files"]):
                time.sleep(0.05)
            sc.pause()
            t = time.time()
            while sc.progress()["pause_settling"] > 0 and time.time() - t < 30:
                time.sleep(0.1)
            a = sc.progress()["current_files"][0]
            time.sleep(2.5)
            b = sc.progress()["current_files"][0]
            sc.resume()
            sc.wait(120)
            self.assertLessEqual(b["secs"] - a["secs"], 0, (a, b))
            self.assertLessEqual(b["ago"] - a["ago"], 0, (a, b))
        finally:
            shutil.rmtree(d, ignore_errors=True)
