"""같은 장면은 간격을 늘리고(Slow Start) 앞 화면과 같은 줄은 다시 검출하지 않음 (D-110). 합성 '회의 녹화'만.
늘 움직이는 카메라 영역이 있어도: 결과가 글자 인식 스레드 수와 관계없이 같고, 6초짜리 알림 창을 놓치지 않고,
같은 슬라이드의 값은 한 번만 검출하고, 멈췄다 이어서 해도 같음."""
from __future__ import annotations

import os
import random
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
from pii.scanner import Scanner, scan_file  # noqa: E402
from test_resume import FONT  # noqa: E402


def make_meeting(path, seconds=120, slide_secs=30, popup=(70, 76)):
    import av
    from PIL import Image, ImageDraw, ImageFont
    W, H, FPS = 1280, 720, 5
    font, small = ImageFont.truetype(FONT, 30), ImageFont.truetype(FONT, 18)
    out = av.open(path, "w")
    st = out.add_stream("h264", rate=FPS)
    st.width, st.height, st.pix_fmt = W, H, "yuv420p"
    st.options = {"preset": "ultrafast", "g": "50"}
    rnd = random.Random(1)
    for i in range(seconds * FPS):
        sec = i / FPS
        s = int(sec // slide_secs)
        img = Image.new("RGB", (W, H), "white")
        d = ImageDraw.Draw(img)
        d.text((60, 40), f"회의 자료 {s + 1}쪽", fill="black", font=font)
        for k in range(3):
            d.text((60, 120 + k * 70), f"서버 {s}-{k}  담당 010-52{s}{k}-56{s}{k}", fill="black", font=font)
        cx, cy = W - 340, H - 260                         # 늘 움직이는 카메라 영역
        for y in range(0, 240, 12):
            for x in range(0, 320, 16):
                g = rnd.randint(40, 220)
                d.rectangle((cx + x, cy + y, cx + x + 15, cy + y + 11), fill=(g, g, g))
        d.text((W - 120, 10), f"{int(sec) // 60:02d}:{int(sec) % 60:02d}", fill="black", font=small)
        if popup[0] <= sec < popup[1]:
            d.rectangle((60, 480, 700, 560), outline="black", width=3)
            d.text((80, 500), "알림: 새 연락처 010-5999-1234", fill="black", font=font)
        for p in st.encode(av.VideoFrame.from_image(img)):
            out.mux(p)
    for p in st.encode():
        out.mux(p)
    out.close()


@unittest.skipUnless((shutil.which("tesseract") or os.name == "nt") and FONT, "글자 인식 구성요소·한글 글꼴 없음")
class AdaptiveVideoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import av  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("PyAV 없음")
        cls.d = tempfile.mkdtemp()
        cls.v = os.path.join(cls.d, "회의녹화.mp4")
        make_meeting(cls.v)
        from pii.scanner import _load_exceptions
        cls.opts = dict(cfg.defaults(), reuse_unchanged=False, _exceptions=_load_exceptions())   # 값 지문 열쇠 (프로그램과 같게)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    def scan(self, **kw):
        return scan_file(self.v, dict(self.opts, **kw))

    def test_faster_and_nothing_missed(self):
        old = self.scan(video_adaptive=False, _ocr_threads=4)
        new = self.scan(video_adaptive=True, _ocr_threads=4)
        vals = lambda r: {(x["type_id"], x["masked"]) for x in r["findings"]}   # noqa: E731
        self.assertEqual(vals(new), vals(old))                       # 놓친 값 없음
        self.assertIn(("mobile", "010-****-1234"), vals(new))          # 6초짜리 알림 창
        self.assertLess(new["total"], old["total"] / 3)               # 같은 값 반복 검출이 크게 줄어듦
        self.assertIn("간격을 늘려 건너뜀", new["message"])
        # 같은 슬라이드의 값은 한 번만 (슬라이드가 다시 나오지 않으므로 값마다 1건)
        per = {}
        for x in new["findings"]:
            if x["type_id"] == "mobile":
                per[x["masked"]] = per.get(x["masked"], 0) + 1
        self.assertTrue(all(n == 1 for n in per.values()), per)

    def test_same_result_any_thread_count(self):
        a = self.scan(_ocr_threads=1)
        b = self.scan(_ocr_threads=4)
        key = lambda r: [(x["type_id"], x["masked"], x["location"]) for x in r["findings"]]   # noqa: E731
        self.assertEqual(key(a), key(b))
        self.assertEqual(a["message"], b["message"])

    def test_resume_inside_same(self):
        """멈춘 자리부터 이어서 해도 같음 (움직이는 영역 기록·간격·앞 화면 줄까지 이어받음)."""
        full = self.scan(_ocr_threads=2)
        store = {}
        sc = Scanner()
        sc.start([self.d], dict(self.opts, workers=1))
        t = time.time()
        while time.time() - t < 120 and not (store.get("ck") and store["ck"]["ck"]["t"] > 50):
            p = next(iter(sc.partials.values()), None)
            if p:
                store["ck"] = p
            time.sleep(0.05)
        sc.cancel()
        sc.wait(60)
        self.assertTrue(store.get("ck"), "멈춘 자리가 생기지 않음")
        res = scan_file(self.v, dict(self.opts, _ocr_threads=2, _resumable=True, _resume=store["ck"]))
        self.assertTrue(res.get("resumed"))
        key = lambda r: [(x["type_id"], x["masked"], x["location"], x.get("record_id")) for x in r["findings"]]   # noqa: E731
        self.assertEqual(key(res), key(full))
        self.assertEqual(res["message"], full["message"])
        self.assertEqual(res["total"], full["total"])


if __name__ == "__main__":
    unittest.main()
