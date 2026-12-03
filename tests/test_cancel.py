"""중지가 바로 듣는지 (D-92): 글자 없는 화면만 긴 동영상처럼 검사 단위가 한참 안 나오는 파일도,
차례로 검사(파일 하나)와 여러 작업자 검사 모두 몇 초 안에 멈추고, 끝까지 읽지 못한 파일은 결과에 넣지 않는다. 합성 자료만."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii import settings as cfg  # noqa: E402
from pii.scanner import Scanner  # noqa: E402


def make_blank_video(path, seconds=120):
    import av
    from PIL import Image, ImageDraw              # numpy 없이 (Windows 빌드 환경에 numpy 가 없음)
    out = av.open(path, "w")
    st = out.add_stream("h264", rate=30)
    st.width, st.height, st.pix_fmt = 320, 180, "yuv420p"
    st.options = {"preset": "ultrafast"}
    for i in range(30 * seconds):
        img = Image.new("RGB", (320, 180), "white")
        x = (i * 3) % 280
        g = (i * 7) % 255
        ImageDraw.Draw(img).rectangle((x, 50, x + 40, 100), fill=(g, g, g))   # 움직이는 무늬만 (글자 없음)
        for p in st.encode(av.VideoFrame.from_image(img)):
            out.mux(p)
    for p in st.encode():
        out.mux(p)
    out.close()


@unittest.skipUnless(shutil.which("tesseract") or os.name == "nt", "글자 인식 구성요소 없음")
class CancelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import av  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("PyAV 없음")
        cls.d = tempfile.mkdtemp()
        cls.one = os.path.join(cls.d, "one")
        cls.many = os.path.join(cls.d, "many")
        os.makedirs(cls.one)
        os.makedirs(cls.many)
        make_blank_video(os.path.join(cls.one, "빈화면.mp4"))
        for n in ("a", "b", "c"):
            shutil.copy(os.path.join(cls.one, "빈화면.mp4"), os.path.join(cls.many, n + ".mp4"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    def run_and_cancel(self, folder, workers):
        sc = Scanner()
        # 시험 전용 _test_frame_sleep: 화면마다 0.2초(설정 정리로 간격 2초 → 120초 영상 60장, 12초) — 빠른 시험 서버에서도
        # 영상이 2.5초 안에 끝나지 않게 (D-123)
        sc.start([folder], dict(cfg.defaults(), workers=workers, reuse_unchanged=False, video_frame_interval=0.5,
                                video_adaptive=False, _test_frame_sleep=0.2))
        time.sleep(2.5)
        self.assertTrue(sc.running, "시험 영상이 너무 빨리 끝남")
        t = time.time()
        sc.cancel()
        sc.wait(60)
        return sc, time.time() - t

    def test_single_file_stops_quickly(self):
        sc, took = self.run_and_cancel(self.one, 1)        # 작업자 1 → 같은 프로세스에서 차례로 (동영상은 작업자가 여럿이면 나눠 검사, D-94)
        self.assertLess(took, 5)
        self.assertEqual(sc.state, "cancelled")
        self.assertEqual(sc.files, [])                      # 끝까지 읽지 못한 파일은 넣지 않음

    def test_workers_stop_quickly(self):
        sc, took = self.run_and_cancel(self.many, 3)       # 작업자 셋이 하나씩
        self.assertLess(took, 10)
        self.assertEqual(sc.state, "cancelled")
        self.assertEqual(sc.files, [])
        left = [n for n in os.listdir(tempfile.gettempdir()) if n.startswith("piscan_")
                and os.path.getmtime(os.path.join(tempfile.gettempdir(), n)) >= sc.started_at - 1]
        self.assertEqual(left, [])


if __name__ == "__main__":
    unittest.main()
