"""찾는 대로 검사 (D-198): 목록을 다 만들기 전에 검사를 시작하고, 문서를 이미지·동영상보다 먼저 검사한다. 합성 값만 쓴다."""
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pii import settings as cfg                      # noqa: E402
from pii.scanner import Scanner, _Feed               # noqa: E402

TEXT = "성명: 박서연\n휴대전화 010-2345-6789\n"


class SlowScanner(Scanner):
    """폴더 하나를 볼 때마다 문을 열어 줘야 다음으로 가는 검사기 — 아주 큰 드라이브를 흉내 냄"""
    gate = None
    fail_after = None

    def _list(self, emit=None, stop=lambda: False):
        n = [0]

        def slow(p):
            emit(p)
            n[0] += 1
            if self.fail_after and n[0] == self.fail_after:
                raise OSError("시험용 목록 오류")
            if n[0] == 3 and self.gate is not None:
                self.gate.wait(20)
        return super()._list(slow, stop)


class FeedTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self._old = os.environ.get("APPDATA")
        os.environ["APPDATA"] = os.path.join(self.d, "appdata")
        self.addCleanup(lambda: os.environ.__setitem__("APPDATA", self._old) if self._old is not None else os.environ.pop("APPDATA", None))
        self.t = os.path.join(self.d, "t")
        os.makedirs(self.t)

    def make(self, n):
        for i in range(n):
            with open(os.path.join(self.t, f"f{i:02d}.txt"), "w", encoding="utf-8") as fh:
                fh.write(TEXT)

    def run_scan(self, sc, workers=2, **kw):
        errors = []
        sc.start([self.t], dict(cfg.defaults(), workers=workers), on_error=errors.append, **kw)
        return errors

    def wait_done(self, sc, limit=60):
        t = time.time()
        while sc.running and time.time() - t < limit:
            time.sleep(0.05)
        self.assertFalse(sc.running)

    def test_starts_before_listing_ends(self):
        self.make(8)
        for workers in (1, 2):
            with self.subTest(workers=workers):
                sc = SlowScanner()
                sc.gate = threading.Event()
                self.run_scan(sc, workers)
                try:
                    t = time.time()
                    while len(sc.files) < 3 and time.time() - t < 30:
                        time.sleep(0.05)
                    p = sc.progress()
                    self.assertEqual(len(sc.files), 3)                     # 목록이 멈춰 있어도 찾은 세 개는 끝남
                    self.assertTrue(p["listing"])
                    self.assertEqual((p["state"], p["total"], p["eta"]), ("scanning", 3, None))
                finally:
                    sc.gate.set()
                self.wait_done(sc)
                p = sc.progress()
                self.assertEqual((p["state"], p["done"], p["total"], p["listing"]), ("done", 8, 8, False))
                self.assertEqual(len({f["path"] for f in sc.files}), 8)    # 빠지거나 두 번 검사한 파일 없음

    def test_cancel_and_restart_while_listing(self):
        self.make(6)
        sc = SlowScanner()
        sc.gate = threading.Event()
        self.run_scan(sc)
        t = time.time()
        while len(sc.files) < 3 and time.time() - t < 30:
            time.sleep(0.05)
        sc.cancel()
        sc.gate.set()
        self.wait_done(sc)
        self.assertEqual(sc.state, "cancelled")
        sc.gate = None
        self.run_scan(sc)
        self.wait_done(sc)
        self.assertEqual((sc.state, len(sc.files), sc.total), ("done", 6, 6))

    def test_pause_while_listing(self):
        self.make(6)
        sc = SlowScanner()
        sc.gate = threading.Event()
        self.run_scan(sc)
        t = time.time()
        while len(sc.files) < 3 and time.time() - t < 30:
            time.sleep(0.05)
        sc.pause()
        sc.gate.set()
        time.sleep(1.0)
        self.assertEqual((len(sc.files), sc.progress()["state"]), (3, "paused"))
        self.assertEqual(sc.progress()["pause_settling"], 0)
        sc.resume()
        self.wait_done(sc)
        self.assertEqual(len(sc.files), 6)

    def test_listing_error_keeps_found_files(self):
        self.make(8)
        sc = SlowScanner()
        sc.fail_after = 4
        errors = self.run_scan(sc)
        self.wait_done(sc)
        self.assertEqual((len(sc.files), len(errors), sc.state), (4, 1, "cancelled"))

    def test_documents_before_media(self):
        fd = _Feed()
        for p in ("a.png", "b.mp4", "c.txt", "d.zip", "e.JPG", "f.xlsx"):
            fd.put(p)
        self.assertEqual([fd.pop()[0] for _ in range(6)], ["c.txt", "f.xlsx", "d.zip", "a.png", "b.mp4", "e.JPG"])
        self.assertEqual(fd.pop(), (None, 0))
        self.assertTrue(fd.active())                 # 목록을 다 만들기 전에는 끝난 것이 아님
        fd.done = True
        self.assertFalse(fd.active())

    def test_own_temp_folder_is_not_listed(self):
        self.make(1)
        own, other = os.path.join(self.t, "piscan_x1"), os.path.join(self.t, "piscan_자료")
        for d in (own, other):
            os.makedirs(d)
            shutil.copy(os.path.join(self.t, "f00.txt"), os.path.join(d, "a.txt"))
        open(os.path.join(own, ".owner"), "w").close()
        sc = Scanner()
        sc.targets, sc.options = [self.t], cfg.normalize(cfg.defaults())
        self.assertEqual(sorted(os.path.relpath(p, self.t) for p in sc._list()), ["f00.txt", os.path.join("piscan_자료", "a.txt")])

    def test_eta_waits_for_media(self):
        sc = Scanner()
        fd = sc._feed = _Feed()
        sc.started_at = time.time() - 10
        self.assertIsNone(sc._eta(fd, 5, 10))        # 아직 찾는 중
        fd.done = True
        self.assertAlmostEqual(sc._eta(fd, 5, 10), 10, delta=0.5)
        fd.media = 4                                 # 이미지·동영상이 남았으면 문서 속도로 어림하지 않음
        self.assertIsNone(sc._eta(fd, 5, 10))
        sc._late_mark = {2: (5.0, 0)}
        self.assertIsNone(sc._eta(fd, 9, 10))        # 문서만 더 끝났을 뿐 이미지는 0개 (D-199)
        sc._late_done[2] = 2                           # 5초에 2개 → 남은 2개는 5초. 이미지가 4개뿐이어도 보임
        self.assertAlmostEqual(sc._eta(fd, 8, 10), 5, delta=0.5)

    def test_eta_waits_for_archives(self):
        sc = Scanner()
        fd = sc._feed = _Feed()
        sc.started_at = time.time() - 10
        for p in ("a.txt", "b.txt", "c.zip", "d.7z"):
            fd.put(p)
        fd.done = True
        self.assertIsNone(sc._eta(fd, 2, 4))          # 문서만 끝남 — 압축이 얼마나 걸릴지 아직 모름 (D-212)
        for _ in range(3):
            sc._take(fd)
        t0, d0 = sc._late_mark[1]
        self.assertEqual(d0, 0)
        sc._late_mark[1] = (6.0, 0)                  # 4초에 압축 하나
        sc._late_done[1] = 1
        self.assertAlmostEqual(sc._eta(fd, 3, 4), 4, delta=0.5)
        fd.put("e.txt")                              # 앞 차례 파일이 뒤늦게 나옴
        sc._take(fd)
        self.assertEqual(sc._late_mark, {})

    def test_small_files_without_workers(self):
        from pii.partscan import needs_workers
        for name, size, want in (("a.csv", 1000, False), ("a.txt", 1000, False), ("a.xlsx", 9000, False), ("a.docx", 9000, False),
                                 ("a.csv", 3_000_000, True), ("a.xlsx", 400_000, True), ("a.pdf", 1000, True), ("a.zip", 1000, True)):
            p = os.path.join(self.t, name)
            with open(p, "wb") as fh:
                fh.write(b"0" * size)
            self.assertEqual(needs_workers(p), want, (name, size))
            os.remove(p)
        self.assertFalse(needs_workers(os.path.join(self.t, "없음.csv")))

    def test_small_single_file_same_result(self):
        from unittest import mock
        p = os.path.join(self.t, "작은표.csv")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("성명,연락처\n박서연,010-2345-6781\n")
        got = []
        for force in (False, True):
            with mock.patch("pii.partscan.needs_workers", return_value=force), \
                    mock.patch.object(Scanner, "_parallel", autospec=True, side_effect=Scanner._parallel) as par:
                sc = Scanner()
                sc.start([p], dict(cfg.defaults(), workers=2))
                self.wait_done(sc)
                self.assertEqual(par.called, force)
                got.append([(f["type_id"], f["grade"], f["location"]) for f in sc.files[0]["findings"]] if isinstance(sc.files[0].get("findings"), list)
                           else sc.files[0]["counts"])
        self.assertTrue(got[0])
        self.assertEqual(got[0], got[1])

    def test_error_while_paused_does_not_hang(self):
        """일시 중지한 채 검사 쪽에서 오류가 나도 끝나고, 결과는 '완료'가 아님 (D-199)"""
        self.make(8)
        sc = SlowScanner()
        sc.gate = threading.Event()
        boom, done, errors = [], [], []

        def progress(p):
            if boom:
                boom.clear()
                raise RuntimeError("시험용 오류")
        for i in range(4):
            os.makedirs(os.path.join(self.t, f"s{i}"))
        sc.start([self.t], dict(cfg.defaults(), workers=2), on_progress=progress, on_done=done.append, on_error=errors.append)
        t = time.time()
        while len(sc.files) < 3 and time.time() - t < 30:
            time.sleep(0.05)
        sc.pause()
        boom.append(1)
        sc.gate.set()
        sc.wait(10)
        self.assertFalse(sc.running)
        self.assertEqual((len(done), len(errors), sc.state), (1, 1, "cancelled"))

    def test_cancel_before_workers(self):
        self.make(1)
        os.makedirs(os.path.join(self.t, "s"))
        sc = SlowScanner()
        hold = threading.Event()
        sc._excluded = lambda *a: hold.wait(10) and False       # 파일 하나만 찾은 채 목록이 느린 상황
        called = []
        sc._parallel = lambda *a, **k: called.append(1)
        self.run_scan(sc)
        time.sleep(0.3)
        sc.cancel()
        hold.set()
        self.wait_done(sc)
        self.assertEqual((sc.state, called), ("cancelled", []))


if __name__ == "__main__":
    unittest.main()
