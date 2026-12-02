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
        s = scaled_progress(p, 1, 4, "2/4", "영상.mp4")      # 압축 안 둘째 파일의 절반 → 전체 (1 + 0.5) / 4
        s(frac=0.5, text="화면 00:01:00")
        self.assertAlmostEqual(d["frac"], 0.375)
        self.assertEqual(d["text"], "2/4 › 화면 00:01:00")       # 설명은 짧게, 이름은 따로 (D-100)
        self.assertEqual(d["where"], "영상.mp4")

    def test_nested_zip_label(self):
        """압축 안 압축 안 PDF: '1/2 › 2/3 › …' 처럼 단계별 번호만, 이름은 where 에 (사용자 제보 2026-12-02)."""
        import io
        import zipfile
        from pii.scanner import scan_file
        d = tempfile.mkdtemp()
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w") as z:
            for i in range(3):
                z.writestr(f"메모{i}.txt", "연락처 010-5234-5678\n" * 50)
        outer = os.path.join(d, "바깥.zip")
        with zipfile.ZipFile(outer, "w") as z:
            z.writestr("처음.txt", "내용\n")
            z.writestr("안쪽.zip", inner.getvalue())
        seen = []

        class Rec(dict):
            def update(self, r):
                seen.append((r.get("text"), r.get("where"), r.get("frac")))
                super().update(r)
        scan_file(outer, dict(cfg.defaults(), _sub_progress=Rec()))
        texts = [t for t, _, _ in seen]
        self.assertIn("2/2 › 3/3", texts)
        self.assertNotIn("번째 파일", " ".join(t or "" for t in texts))
        self.assertIn("안쪽.zip › 메모2.txt", [w for _, w, _ in seen])
        fr = [f for _, _, f in seen if f is not None]
        self.assertEqual(fr, sorted(fr))                       # 진행 정도는 뒤로 가지 않음
        shutil.rmtree(d, ignore_errors=True)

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



class SplitProgressNeverBackwards(unittest.TestCase):
    """나눠 검사하는 큰 파일의 막대가 한 부분이 끝나는 순간 잠깐 내려가던 문제 (사용자 제보 2026-12-02, D-114)."""

    def test_split_csv_monotonic(self):
        d = tempfile.mkdtemp()
        try:
            with open(os.path.join(d, "큰표.csv"), "w", encoding="utf-8") as fh:
                fh.write("이름,연락처,메모\n")
                for i in range(300000):
                    fh.write(f"가{i % 97},010-5{i % 1000:03d}-{(i * 7) % 10000:04d},메모 {i} {'x' * 20}\n")
            sc = Scanner()
            sc.start([d], dict(cfg.defaults(), workers=3, reuse_unchanged=False))
            last, back, seen = {}, [], 0
            while sc.running:
                for f in sc.progress()["current_files"]:
                    fr = f["frac"]
                    if fr is None:
                        continue
                    seen += 1
                    if fr < last.get(f["name"], 0) - 1e-9:
                        back.append((last[f["name"]], fr))
                    last[f["name"]] = fr
                time.sleep(0.05)
            sc.wait(60)
            self.assertGreater(seen, 5)
            self.assertEqual(back, [])
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
