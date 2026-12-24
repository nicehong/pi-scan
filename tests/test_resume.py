"""닫았다 다시 켜도 이어서 검사 — 파일 단위 (D-108). 합성 자료만.
검사 중 자동 보관 → (강제 종료 흉내) → 새로 켠 프로그램에서 [이어서 검사] → 끝난 파일은 다시 읽지 않고, 결과는 한 번에 검사한 것과 같음."""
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
os.environ["APPDATA"] = tempfile.mkdtemp()

import app  # noqa: E402
from pii import session_store  # noqa: E402
from pii.scanner import _INNER_FAIL  # noqa: E402
from pii import settings as cfg  # noqa: E402
from _ocr_env import engine_settings  # noqa: E402

SAMPLES = os.path.join(ROOT, "tests", "samples")


def wait_until(cond, timeout=300):
    t = time.time()
    while time.time() - t < timeout:
        if cond():
            return True
        time.sleep(0.2)
    return False


@unittest.skipUnless(shutil.which("tesseract") or os.name == "nt", "글자 인식 구성요소 없음")
class ResumeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import av  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("PyAV 없음")
        from test_cancel import make_blank_video
        cls.d = tempfile.mkdtemp()
        cls.src = os.path.join(cls.d, "src")
        shutil.copytree(SAMPLES, cls.src)
        make_blank_video(os.path.join(cls.src, "zz_긴영상.mp4"), seconds=60)   # 끝나기 전에 멈출 시간을 줌
        s = cfg.defaults()
        # 긴 영상이 끝나기 전에 멈출 시간이 필요 — '같은 장면 빨리 넘기기'(D-116)를 켜면 이 시험 영상은 너무 빨리 끝남
        s.update(workers=1, video_frame_interval=0.5, keep_last_result=True, video_adaptive=False, **engine_settings())
        cfg.save(s)
        # 시험 전용 _test_frame_sleep(설정 파일에는 저장되지 않음): 화면 경로(start_scan)는 설정 정리로 화면 간격이 2초가 되어
        # 60초 영상이 30장 → 화면마다 0.2초면 6초 넘게. 빠른 리눅스 시험 서버에서 2.5초 안에 끝나
        # '긴 영상이 너무 빨리 끝남'으로 실패하던 것 (D-123)
        cls.opts = dict(s, _test_frame_sleep=0.2)
        base = app.Api("browser")
        base.start_scan([cls.src], cls.opts)
        base._scanner.wait(600)
        cls.baseline = {f["name"]: (f["status"], f["total"]) for f in base._scanner.files}
        base._flush_save()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    def _interrupted_run(self):
        session_store.delete()                               # 기준 검사의 보관본을 다시 쓰지 않게 (처음 검사하는 상황)
        a = app.Api("browser")
        a.AUTOSAVE_EVERY = 1.0
        a.start_scan([self.src], self.opts)
        # 시료에 짧은 동영상(12_교육영상.mp4)도 있어 '.mp4 검사 중'만으로는 긴 영상인지 모름 — 이름으로 기다림 (D-123)
        self.assertTrue(wait_until(lambda: len(a._scanner.files) >= 20 and a._scanner.current.endswith("zz_긴영상.mp4"), 120),
                        (len(a._scanner.files), a._scanner.current, a._scanner.state))
        n0 = len(a._scanner.files)
        time.sleep(2.5)                                      # 자동 보관이 이미 한 번 돈 뒤(끝난 파일 수가 같은 상태)에도
        self.assertEqual(len(a._scanner.files), n0, "긴 영상이 너무 빨리 끝남")
        a.pause_scan()                                       # 일시 중지 → 바로 보관
        self.assertTrue(wait_until(lambda: (session_store.info().get("state") == "paused"), 30))
        return a

    def test_resume_after_crash(self):
        a = self._interrupted_run()
        saved = session_store.info()
        self.assertGreaterEqual(saved["files_total"], 20)
        a._persist = lambda *x, **k: None                    # 강제 종료 흉내: 마지막 보관 없이 끝냄
        a._scanner.cancel()
        a._scanner.wait(60)
        self.assertEqual(session_store.info()["state"], "paused")

        b = app.Api("browser")                               # 다시 켬
        info = b.last_result_info()
        self.assertEqual(info["state"], "paused")
        r = b.resume_last(False)
        self.assertTrue(r.get("ok"), r)
        b._scanner.wait(600)
        got = {f["name"]: (f["status"], f["total"]) for f in b._scanner.files}
        self.assertEqual(got, self.baseline)                 # 한 번에 검사한 것과 같음
        reused = sum(1 for f in b._scanner.files if f.get("reused"))
        cannot = sum(1 for st, _ in self.baseline.values() if st == "cannot")
        # 끝난 파일은 다시 읽지 않음 ('검사 못함'은 잠김·권한 등 일시적일 수 있어 일부러 다시 확인, D-60)
        # 읽지 못한 안의 파일이 있는 압축도 같은 까닭으로 다시 확인 (D-221)
        inner = sum(1 for f in b._scanner.files if f["status"] != "cannot"
                    and any(_INNER_FAIL.search(z["reason"]) for z in f.get("zip_skipped") or []))
        self.assertGreaterEqual(reused, saved["files_total"] - cannot - inner)
        b._flush_save()
        self.assertEqual(session_store.info()["state"], "done")

    def test_close_keeps_finished_files(self):
        a = self._interrupted_run()
        a.resume_scan()
        msg = a.close_warning()
        self.assertIn("이어서 검사", msg)
        t = time.time()
        a._shutdown()                                        # 창 닫기 [예]
        self.assertLess(time.time() - t, 20)
        info = session_store.info()
        self.assertEqual(info["state"], "cancelled")
        self.assertGreaterEqual(info["files_total"], 20)


if __name__ == "__main__":
    unittest.main()


FONT = next((p for p in ("/usr/share/fonts/truetype/nanum/NanumGothic.ttf", "/usr/share/fonts/nanum/NanumGothic.ttf",
                         "C:/Windows/Fonts/malgun.ttf") if os.path.exists(p)), None)
KEYS = ("type_id", "masked", "location", "record_id", "grade", "zi", "zj", "evidence")


def sig(files):
    return {f["name"]: (f["status"], f["total"], [tuple(str(x.get(k)) for k in KEYS) for x in f["findings"]], f.get("message"))
            for f in files}


def make_slide_video(path, slides=8, secs_each=5):
    """글자 화면이 바뀌는 합성 영상 (자막 없음) — 글자 2줄 이상인 화면마다 '여기까지 끝남'이 생김."""
    import av
    from PIL import Image, ImageDraw, ImageFont
    font = ImageFont.truetype(FONT, 34)
    out = av.open(path, "w")
    st = out.add_stream("h264", rate=5)
    st.width, st.height, st.pix_fmt = 960, 540, "yuv420p"
    st.options = {"preset": "ultrafast", "g": "10"}
    for s in range(slides):
        img = Image.new("RGB", (960, 540), "white")
        d = ImageDraw.Draw(img)
        for i in range(3):
            d.text((60, 80 + i * 110), f"담당 {s}-{i} 연락처 010-52{s}{i}-56{s}{i}", fill="black", font=font)
        frame = av.VideoFrame.from_image(img)
        for _ in range(5 * secs_each):
            for p in st.encode(frame):
                out.mux(p)
    for p in st.encode():
        out.mux(p)
    out.close()


@unittest.skipUnless((shutil.which("tesseract") or os.name == "nt") and FONT, "글자 인식 구성요소·한글 글꼴 없음")
class InFileResumeTest(unittest.TestCase):
    """큰 파일 안에서 이어서 (D-109): 동영상·PDF·압축을 읽다 멈춘 자리부터 이어서 해도 한 번에 검사한 것과 같음."""

    @classmethod
    def setUpClass(cls):
        try:
            import av  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("PyAV 없음")
        import zipfile
        from test_part_split import PartSplit
        cls.d = tempfile.mkdtemp()
        cls.dirs = {k: os.path.join(cls.d, k) for k in ("video", "pdf", "zip")}
        for v in cls.dirs.values():
            os.makedirs(v)
        make_slide_video(os.path.join(cls.dirs["video"], "발표.mp4"))
        PartSplit._make_pdf(os.path.join(cls.dirs["pdf"], "큰문서.pdf"), 16)
        small = os.path.join(cls.d, "a.pdf")
        PartSplit._make_pdf(small, 6)
        with zipfile.ZipFile(os.path.join(cls.dirs["zip"], "자료.zip"), "w") as z:
            for i in range(4):
                z.write(small, f"문서{i}.pdf")
                z.writestr(f"메모{i}.txt", ("담당 홍길동 연락처 010-5234-56%02d\n" % i) * 30)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    def run_case(self, folder, kind):
        s = cfg.defaults()
        s.update(workers=1, keep_last_result=True, video_frame_interval=2, **engine_settings())
        cfg.save(s)
        a = app.Api("browser")
        a.start_scan([folder], s)
        a._scanner.wait(600)
        base = sig(a._scanner.files)
        a._flush_save()
        session_store.delete()
        a = app.Api("browser")
        a.AUTOSAVE_EVERY = 1.0
        a.start_scan([folder], s)

        def frac():
            fs = a._scanner.progress()["current_files"]
            return max([f["frac"] or 0 for f in fs] + [0])
        self.assertTrue(wait_until(lambda: frac() >= 0.4 or not a._scanner.running, 300))
        self.assertTrue(a._scanner.running, "너무 빨리 끝남")
        a.pause_scan()
        self.assertTrue(wait_until(lambda: (session_store.header() or {}).get("partials"), 30))
        h = session_store.header()
        ck = next(iter(h["partials"].values()))["ck"]
        self.assertEqual(ck["kind"], kind)
        a._persist = lambda *x, **k: None                    # 강제 종료 흉내
        a._scanner.cancel()
        a._scanner.wait(60)
        b = app.Api("browser")
        self.assertTrue(b.resume_last(False).get("ok"))
        b._scanner.wait(600)
        self.assertTrue(all(f.get("resumed") for f in b._scanner.files))
        self.assertEqual(sig(b._scanner.files), base)

    def test_video(self):
        self.run_case(self.dirs["video"], "video")

    def test_pdf(self):
        self.run_case(self.dirs["pdf"], "pdf")

    def test_zip(self):
        self.run_case(self.dirs["zip"], "zip")
