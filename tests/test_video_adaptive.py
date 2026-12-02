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


def make_scattered(path, seconds=120):
    """화면 여기저기 작은 곳만 바뀌는 화면 녹화(사용자 87분 영상 모양, D-116): 30초마다 슬라이드, 3초마다 자리가 바뀌는
    작은 표시 3개, 움직이는 마우스, 20초마다 줄이 느는 채팅 창, 6초짜리 알림 창."""
    import av
    from PIL import Image, ImageDraw, ImageFont
    W, H, FPS = 1280, 720, 5
    font, small = ImageFont.truetype(FONT, 28), ImageFont.truetype(FONT, 18)
    out = av.open(path, "w")
    st = out.add_stream("h264", rate=FPS)
    st.width, st.height, st.pix_fmt = W, H, "yuv420p"
    st.options = {"preset": "ultrafast", "g": "50"}
    rnd = random.Random(7)
    marks = []
    for i in range(seconds * FPS):
        sec = i / FPS
        s = int(sec // 30)
        img = Image.new("RGB", (W, H), "white")
        d = ImageDraw.Draw(img)
        d.text((40, 30), f"회의 자료 {s + 1}쪽", fill="black", font=font)
        for k in range(3):
            d.text((40, 100 + k * 60), f"서버 {s}-{k}  담당 010-52{s}{k}-56{s}{k}", fill="black", font=font)
        if i % (FPS * 3) == 0:
            marks = [(rnd.randint(40, W - 120), rnd.randint(380, H - 140)) for _ in range(3)]
        for (x, y) in marks:
            d.rectangle((x, y, x + 50, y + 24), outline="gray")
            d.text((x + 4, y + 3), f"{rnd.randint(10, 99)}", fill="gray", font=small)
        mx, my = int(600 + 400 * ((sec % 7) / 7)), int(420 + 100 * ((sec % 5) / 5))
        d.polygon([(mx, my), (mx + 12, my + 30), (mx + 20, my + 18)], fill="black")
        cx = W - 380
        d.rectangle((cx, 40, W - 20, 330), outline="black")
        for j in range(int(sec // 20)):
            d.text((cx + 10, 50 + j * 38), f"참석자{j}: 010-58{j}{j}-12{j}{j}", fill="black", font=small)
        if 50 <= sec < 56:
            d.rectangle((40, 620, 680, 700), outline="black", width=3)
            d.text((60, 640), "알림: 새 연락처 010-5999-1234", fill="black", font=font)
        for p in st.encode(av.VideoFrame.from_image(img)):
            out.mux(p)
    for p in st.encode():
        out.mux(p)
    out.close()


@unittest.skipUnless((shutil.which("tesseract") or os.name == "nt") and FONT, "글자 인식 구성요소·한글 글꼴 없음")
class ScatteredChangesAndCapTest(unittest.TestCase):
    """여기저기 작은 곳만 바뀌는 화면도 간격을 늘려 읽고(놓친 값 없음), 글자 인식 상한에 닿으면 '일부만 검사' (D-116)."""

    @classmethod
    def setUpClass(cls):
        try:
            import av  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("PyAV 없음")
        from pii.scanner import _load_exceptions
        cls.d = tempfile.mkdtemp()
        cls.v = os.path.join(cls.d, "흩어진변화.mp4")
        make_scattered(cls.v)
        cls.opts = dict(cfg.defaults(), reuse_unchanged=False, _exceptions=_load_exceptions(), _ocr_threads=4)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    def test_fewer_reads_same_values(self):
        import re
        old = scan_file(self.v, dict(self.opts, video_adaptive=False))
        new = scan_file(self.v, self.opts)
        vals = lambda r: {(x["type_id"], x["masked"]) for x in r["findings"]}   # noqa: E731
        # 영상에 실제로 넣은 번호(슬라이드 4장×3줄, 채팅 5줄, 6초짜리 알림 창)를 빨리 넘겨도 모두 찾는지로 본다.
        # 두 결과를 그대로 같다고 보면 글자 인식 오인식에 흔들림 — Windows 0.5.26 빌드에서 끈 쪽이 알림 창을 한 화면 더 읽어
        # '070-…-1234'(010-5999-1234 를 잘못 읽음)가 하나 더 나와 실패. 오인식은 '빨리 넘기기'가 늘리지 않으면 됨
        truth = ({("mobile", f"010-****-56{s}{k}") for s in range(4) for k in range(3)}
                 | {("mobile", f"010-****-12{j}{j}") for j in range(5)} | {("mobile", "010-****-1234")})
        self.assertEqual(truth - vals(old), set())                   # 시험 영상 자체가 읽히는지
        self.assertEqual(truth - vals(new), set())                   # 빨리 넘겨도 놓친 값 없음
        self.assertLessEqual(len(vals(new) - truth), len(vals(old) - truth))   # 오인식이 늘지 않음
        read = lambda r: int(re.search(r"바뀐 화면 (\d+)장", r["message"]).group(1))   # noqa: E731
        # 읽는 화면이 눈에 띄게 줄어야 함. 시험 영상을 그 자리에서 만들어 글꼴·인코더에 따라 수가 다름:
        # 리눅스 44 → 23장(48% 감소), Windows 빌드 서버 47 → 31장(34% 감소, 0.5.26) → 25% 이상 감소를 기준으로
        self.assertLess(read(new), read(old) * 0.75)
        self.assertNotIn("partial", new)

    def test_cap_marks_partial(self):
        r = scan_file(self.v, dict(self.opts, video_max_frames=10))
        self.assertTrue(r.get("partial"))
        self.assertTrue(r["message"].startswith("⚠ 일부만 검사"))
        self.assertIn(r["status"], ("detected", "need_check"))          # '없음'으로 보이지 않음

    def test_auto_cap(self):
        from pii import settings as st
        self.assertEqual(st.normalize({"video_max_frames": 0})["video_max_frames"], 0)
        self.assertEqual(st.normalize({"video_max_frames": -1})["video_max_frames"], -1)
        self.assertEqual(st.normalize({"video_max_frames": 5})["video_max_frames"], 10)
        self.assertEqual(st.defaults()["video_max_frames"], 0)
        r = scan_file(self.v, dict(self.opts, video_adaptive=False, video_frame_interval=0.5, video_max_frames=0))
        self.assertNotIn("partial", r)                                 # 2분 영상: 자동 상한 600장 안


if __name__ == "__main__":
    unittest.main()
