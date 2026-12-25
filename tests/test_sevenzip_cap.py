"""7z·rar 추출 중 임시 폴더 사용 상한 (D-139). 합성 파일만 쓴다.

- 감시 실행: 임시 폴더가 상한을 넘으면 프로세스를 끊는다 (결정적 재현: 조금씩 쓰는 프로그램)
- 실제 7z: 상한이 0이면 추출 중 끊고, 덜 풀린 파일은 검사하지 않으며 이유를 적는다
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii.extractors import sevenzip  # noqa: E402
from pii.settings import defaults  # noqa: E402

WRITER = (
    "import os, sys, time\n"
    "d = sys.argv[1]\n"
    "open(os.path.join(d, 'a'), 'wb').write(b'x' * 1000)\n"
    "for i in range(20):\n"
    "    with open(os.path.join(d, 'big'), 'ab') as f:\n"
    "        f.write(b'y' * 1024 * 1024)\n"
    "    time.sleep(0.1)\n"
)


class WatchedRun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_run_is_stopped_when_folder_passes_cap(self):
        rc, aborted, _ = sevenzip._run_watched([sys.executable, "-c", WRITER, self.tmp], 60, self.tmp,
                                            cap=2 * 1024 * 1024, watch_sec=0.05)
        self.assertTrue(aborted)
        self.assertNotEqual(rc, 0)
        before = os.path.getsize(os.path.join(self.tmp, "big"))
        self.assertLess(before, 20 * 1024 * 1024, "상한을 넘은 뒤에도 계속 쓰면 안 됨")
        time.sleep(0.4)                                   # 끊은 뒤에는 더 자라지 않아야 함
        self.assertEqual(os.path.getsize(os.path.join(self.tmp, "big")), before)

    def test_run_completes_under_cap(self):
        rc, aborted, _ = sevenzip._run_watched([sys.executable, "-c", WRITER, self.tmp], 60, self.tmp,
                                            cap=1024 ** 3, watch_sec=0.05)
        self.assertFalse(aborted)
        self.assertEqual(rc, 0)
        self.assertEqual(os.path.getsize(os.path.join(self.tmp, "big")), 20 * 1024 * 1024)

    def test_disk_cap_is_fixed_or_half_free(self):
        self.assertEqual(sevenzip.disk_cap(self.tmp, {"_test_disk_cap": 123}), 123)
        cap = sevenzip.disk_cap(self.tmp, {})
        self.assertLessEqual(cap, sevenzip.DISK_CAP)
        self.assertGreater(cap, 0)


def _have_7z() -> bool:
    try:
        sevenzip.find_7z()
        return True
    except Exception:
        return False


@unittest.skipUnless(_have_7z(), "7-Zip 없음")
class SevenZipCap(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_cap_zero_stops_extraction_and_reports_reason(self):
        src = os.path.join(self.tmp, "src")
        os.makedirs(src)
        line = "연락처 010-2345-6789 메모 내용입니다\n"
        with open(os.path.join(src, "big.txt"), "w", encoding="utf-8") as fh:
            fh.write(line * (40 * 1024 * 1024 // len(line.encode("utf-8"))))
        arc = os.path.join(self.tmp, "a.7z")
        subprocess.run([sevenzip.find_7z(), "a", "-mx0", "-bd", arc, os.path.join(src, "big.txt")],
                       stdin=subprocess.DEVNULL, capture_output=True, check=True)
        report = []
        settings = dict(defaults(), _zip_report=report, _test_disk_cap=0, _test_watch_sec=0.01, _exceptions={})
        from pii.extractors.base import CannotScan
        segs = []
        try:
            segs = list(sevenzip.extract_7z(arc, settings))
        except CannotScan:
            pass              # 검사할 파일이 하나도 없으면 '검사할 수 있는 파일 없음'으로 실패 — 이유는 건너뛴 목록에 있음
        self.assertTrue(report, "상한 초과가 기록되어야 함")
        self.assertTrue(any("디스크 사용 상한" in why for _, why in report), report)
        self.assertEqual(segs, [], "덜 풀린 파일은 검사하지 않아야 함")

    def test_files_already_extracted_are_still_scanned(self):
        src = os.path.join(self.tmp, "src")
        os.makedirs(src)
        with open(os.path.join(src, "a_small.txt"), "w", encoding="utf-8") as fh:
            fh.write("연락처 010-2345-6789 짧은 메모\n")
        line = "연락처 010-3456-7890 긴 메모 내용입니다\n"
        with open(os.path.join(src, "z_big.txt"), "w", encoding="utf-8") as fh:
            fh.write(line * (40 * 1024 * 1024 // len(line.encode("utf-8"))))
        arc = os.path.join(self.tmp, "b.7z")
        subprocess.run([sevenzip.find_7z(), "a", "-mx0", "-bd", arc, os.path.join(src, "a_small.txt"),
                        os.path.join(src, "z_big.txt")], stdin=subprocess.DEVNULL, capture_output=True, check=True)
        report = []
        settings = dict(defaults(), _zip_report=report, _test_disk_cap=5 * 1024 * 1024, _test_watch_sec=0.01,
                        _exceptions={})
        segs = list(sevenzip.extract_7z(arc, settings))
        members = {s.member for s in segs}
        self.assertIn("a_small.txt", members, "먼저 다 풀린 파일은 검사해야 함")
        self.assertNotIn("z_big.txt", members, "상한을 넘긴 큰 파일은 검사하지 않아야 함")
        self.assertTrue(any("z_big" in n and "디스크 사용 상한" in why for n, why in report), report)

    def test_watch_blind_still_enforces_cap(self):
        """Windows 처럼 푸는 중 크기가 안 보여 감시가 못 알아채도(0.5.32 빌드 시험) 상한을 넘는 몫은 검사하지 않음"""
        from unittest import mock
        src = os.path.join(self.tmp, "src")
        os.makedirs(src)
        with open(os.path.join(src, "a_small.txt"), "w", encoding="utf-8") as fh:
            fh.write("연락처 010-2345-6789 짧은 메모\n")
        with open(os.path.join(src, "z_big.txt"), "w", encoding="utf-8") as fh:
            fh.write("연락처 010-3456-7890 긴 메모\n" * 300000)
        arc = os.path.join(self.tmp, "c.7z")
        subprocess.run([sevenzip.find_7z(), "a", "-mx0", "-bd", arc, os.path.join(src, "a_small.txt"),
                        os.path.join(src, "z_big.txt")], stdin=subprocess.DEVNULL, capture_output=True, check=True)
        report = []
        settings = dict(defaults(), _zip_report=report, _test_disk_cap=1024 * 1024, _test_watch_sec=0.01, _exceptions={})
        with mock.patch.object(sevenzip, "_tree_size", lambda d: 0), mock.patch.object(sevenzip, "_free", lambda d: None):
            segs = list(sevenzip.extract_7z(arc, settings))
        members = {s.member for s in segs}
        self.assertIn("a_small.txt", members)
        self.assertNotIn("z_big.txt", members)
        self.assertTrue(any("z_big" in n and "디스크 사용 상한" in why for n, why in report), report)


if __name__ == "__main__":
    unittest.main()
