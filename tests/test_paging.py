"""검출 목록 쪽 나누기 (0.5.27): 파일 단위(file_offset·file_limit)로 나눠도 파일 순서·파일마다 줄 수가 같고,
쪽을 모두 모으면 나누지 않은 것과 같다. 합성 자료만."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii import settings as cfg  # noqa: E402
from pii.scanner import Scanner  # noqa: E402


class FilePaging(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp()
        for i in range(45):
            with open(os.path.join(cls.d, f"메모{i:02d}.txt"), "w", encoding="utf-8") as fh:
                for j in range(1 + i % 5):
                    fh.write(f"연락처 010-5{i % 10}{j}{i % 7}-{(i * 37 + j * 11) % 10000:04d}\n")
        cls.sc = Scanner()
        cls.sc.start([cls.d], dict(cfg.defaults(), workers=1, reuse_unchanged=False))
        cls.sc.wait(120)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    def test_pages_cover_all_files_in_order(self):
        full = self.sc.get_findings(None, offset=0, limit=10000, order="byfile", per_file=3)
        order = list(dict.fromkeys(x["file_index"] for x in full["items"]))
        got, seen_total = [], set()
        for page in range(3):
            r = self.sc.get_findings(None, offset=0, limit=1000, order="byfile", per_file=3, file_offset=page * 20, file_limit=20)
            self.assertEqual(r["total_files"], 45)
            self.assertEqual(r["total_all"], sum(f["total"] for f in self.sc.files))   # 거름에 맞는 전체 건수
            files = list(dict.fromkeys(x["file_index"] for x in r["items"]))
            self.assertLessEqual(len(files), 20)
            got += files
            seen_total.update((x["file_index"], x["seq"]) for x in r["items"])
        self.assertEqual(got, order)                                    # 쪽을 이어 붙이면 나누지 않은 순서와 같음
        self.assertEqual(seen_total, {(x["file_index"], x["seq"]) for x in full["items"]})

    def test_no_file_paging_keeps_old_shape(self):
        r = self.sc.get_findings(None, offset=0, limit=20, order="byfile", per_file=3)
        self.assertNotIn("total_files", r)
        self.assertEqual(len(r["items"]), 20)


if __name__ == "__main__":
    unittest.main()
