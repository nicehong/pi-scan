"""파일별 진행 막대 (D-97): 큰 파일을 검사하는 동안 그 파일의 진행 정도(0~1)·설명·마지막 진행 시각이
차례로 검사(작업자 1)와 여러 작업자 검사 모두에서 progress()['current_files'] 로 나온다. 합성 자료만."""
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
from pii.scanner import FileProgress, Scanner, scaled_progress  # noqa: E402


class Reporter(unittest.TestCase):
    def test_local_and_scaled(self):
        d = {}
        p = FileProgress(d)
        p(frac=0.5, text="3/6쪽")
        self.assertEqual((d["frac"], d["text"]), (0.5, "3/6쪽"))
        s = scaled_progress(p, 1, 4, "2/4번째 파일")      # 압축 안 둘째 파일의 절반 → 전체 (1 + 0.5) / 4
        s(frac=0.5, text="화면 00:01:00")
        self.assertAlmostEqual(d["frac"], 0.375)
        self.assertEqual(d["text"], "2/4번째 파일 — 화면 00:01:00")

    def test_box_only_for_slow_files(self):
        box = {}
        p = FileProgress(None, (box, "j1"))
        p(frac=0.1, text="x")
        self.assertEqual(box, {})                         # 1초 안에 끝나는 파일은 주고받지 않음
        p.t0 -= 2
        p(frac=0.2, text="y")
        self.assertEqual(box["j1"]["frac"], 0.2)


@unittest.skipUnless(shutil.which("tesseract") or os.name == "nt", "글자 인식 구성요소 없음")
class LiveProgress(unittest.TestCase):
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
        make_blank_video(os.path.join(cls.one, "빈화면.mp4"), seconds=60)
        for n in ("a", "b"):
            shutil.copy(os.path.join(cls.one, "빈화면.mp4"), os.path.join(cls.many, n + ".mp4"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    def watch(self, folder, workers):
        sc = Scanner()
        sc.start([folder], dict(cfg.defaults(), workers=workers, reuse_unchanged=False, video_frame_interval=0.5))
        seen = []
        t = time.time()
        while sc.running and time.time() - t < 120:
            for f in sc.progress()["current_files"]:
                seen.append(f)
            time.sleep(0.3)
        sc.wait(60)
        self.assertEqual(sc.progress()["current_files"], [])     # 끝나면 비움
        return [f for f in seen if isinstance(f["frac"], (int, float))]

    def test_sequential(self):
        got = self.watch(self.one, 1)
        self.assertTrue(got, "진행 정도가 한 번도 나오지 않음")
        self.assertEqual(got[0]["name"], "빈화면.mp4")
        self.assertIn("화면", got[-1]["text"])
        self.assertGreater(max(f["frac"] for f in got), min(f["frac"] for f in got))
        self.assertTrue(all(f["ago"] <= 3 for f in got))

    def test_workers(self):
        got = self.watch(self.many, 2)
        self.assertTrue(got, "작업자 쪽 진행 정도가 주 프로그램에 오지 않음")
        self.assertTrue({f["name"] for f in got} <= {"a.mp4", "b.mp4"})
        self.assertGreater(max(f["frac"] for f in got), 0)


if __name__ == "__main__":
    unittest.main()
