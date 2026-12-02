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
from pii import settings as cfg  # noqa: E402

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
        s.update(workers=1, video_frame_interval=0.5, keep_last_result=True)
        cfg.save(s)
        cls.opts = s
        base = app.Api("browser")
        base.start_scan([cls.src], s)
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
        self.assertTrue(wait_until(lambda: len(a._scanner.files) >= 20 and a._scanner.current.endswith(".mp4"), 120),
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
        self.assertGreaterEqual(reused, saved["files_total"] - cannot)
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
