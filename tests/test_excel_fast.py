"""엑셀 빠른 해석기(BACKLOG B-03, D-18) 시험: openpyxl 과 같은 결과, 범위 정보 오류 대응, 도중 실패 시 이어 읽기."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
import warnings

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import excel_like  # noqa: E402
from pii.extractors import excel  # noqa: E402
from pii.scanner import scan_file  # noqa: E402
from pii.settings import defaults  # noqa: E402

warnings.filterwarnings("ignore", category=UserWarning, module="openpyxl")


def segs(gen):
    out = []
    for x in gen:
        seg = x[1] if isinstance(x, tuple) else x
        out.append((seg.base, seg.text.rstrip("\t"), seg.record_id,
                    [c[2:] for c in (seg.cells or []) if c[0] < c[1]], seg.notes))
    return out


# 모두 가짜(합성) 값
TRICKY = {
    "명단": [
        ["성명", "휴대전화", "생년월일", "가입일", "동의", "메모", "합계"],
        ["홍길동", 1012345678, ("date", 33970), ("date2", 45000), True, ("rich", ["연락처 ", "010-2222-3333"]), ("f", "SUM(A1)", 3)],
        ["김민지", "010-4444-5555", ("date", 36526.5), None, False, "a < b & c > d \"인용\" '작은'", ("f", "A1&B1", "결과 글자")],
        [None, None, "  앞뒤 공백  ", "줄\r\n바꿈", ("ph", "李", "이"), "", 0.5],
    ],
    "빈 시트": [],
    "가운데부터": [[None, None, "이름", "메일"], [None, None, "박서준", "test.user@example.com"]],
}


class XlsxFastTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def p(self, name):
        return os.path.join(self.tmp, name)

    def test_same_as_openpyxl(self):
        for kw in ({}, {"date1904": True}, {"inline": True}):
            with self.subTest(**kw):
                p = self.p("t.xlsx")
                excel_like.write(p, TRICKY, **kw)
                a = segs(excel.extract_xlsx_openpyxl(p))
                b = segs(excel.extract_xlsx_fast(p))
                self.assertTrue(a)
                self.assertEqual(a, b)

    def test_openpyxl_written_file_and_samples(self):
        import openpyxl
        p = self.p("o.xlsx")
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "자료"
        ws.append(["번호", "성명", "연락처"])
        ws.append([1, "이서연", "010-1234-5678"])
        ws.append([2, None, 1098765432])
        ws2 = wb.create_sheet("둘째")
        ws2["C3"] = "주민 900101-1234568"
        wb.save(p)
        self.assertEqual(segs(excel.extract_xlsx_openpyxl(p)), segs(excel.extract_xlsx_fast(p)))
        sample = os.path.join(ROOT, "tests", "samples", "02_직원정보.xlsx")
        if os.path.exists(sample):
            self.assertEqual(segs(excel.extract_xlsx_openpyxl(sample)), segs(excel.extract_xlsx_fast(sample)))

    def test_bad_dimension_not_truncated(self):
        """시트 머리 범위가 'A1' 로 잘못 적힌 파일: openpyxl 은 A1 밖을 버리지만 빠른 해석기는 모두 읽는다."""
        p = self.p("d.xlsx")
        excel_like.write(p, {"자료": [["성명", "연락처"], ["홍길동", "010-2345-6789"]]}, bad_dimension=True)
        old = " ".join(s[1] for s in segs(excel.extract_xlsx_openpyxl(p)))
        new = " ".join(s[1] for s in segs(excel.extract_xlsx_fast(p)))
        self.assertNotIn("010-2345-6789", old)          # 기존 방식의 한계(기록용)
        self.assertIn("010-2345-6789", new)
        r = scan_file(p, defaults())
        self.assertEqual(r["counts"].get("mobile"), 1)

    def test_fallback_midway_no_duplicates(self):
        """빠른 해석기가 두 번째 시트 도중 실패하면 그 시트부터 openpyxl 로 이어 읽고, 이미 낸 행은 다시 내지 않는다."""
        p = self.p("f.xlsx")
        rows = [["번호", "연락처"]] + [[i, f"010-1000-{i:04d}"] for i in range(1, 30)]
        excel_like.write(p, {"가": rows, "나": rows, "다": rows})
        expect = segs(excel.extract_xlsx_openpyxl(p))
        real = excel._stream_rows
        calls = {"n": 0}

        def flaky(z, part, book):
            calls["n"] += 1
            for i, r in enumerate(real(z, part, book)):
                if calls["n"] == 2 and i == 10:
                    raise ValueError("시험용 실패")
                yield r
        excel._stream_rows = flaky
        try:
            got = segs(excel.extract_xlsx(p, defaults()))
        finally:
            excel._stream_rows = real
        self.assertEqual([g[0] for g in got], [e[0] for e in expect])
        self.assertEqual([g[2] for g in got], list(range(1, len(expect) + 1)))

    def test_broken_structure_falls_back(self):
        """통합 문서 구조를 빠른 해석기가 못 읽으면 처음부터 openpyxl 로 읽는다."""
        p = self.p("b.xlsx")
        excel_like.write(p, TRICKY)
        expect = segs(excel.extract_xlsx_openpyxl(p))
        real = excel._Book

        def broken(z):
            raise ValueError("시험용 구조 오류")
        excel._Book = broken
        try:
            got = segs(excel.extract_xlsx(p, defaults()))
        finally:
            excel._Book = real
        self.assertEqual(got, expect)

    def test_leading_zero_restore_note(self):
        p = self.p("z.xlsx")
        excel_like.write(p, {"자료": [["연락처"], [1012345678]]})
        s = segs(excel.extract_xlsx_fast(p))
        self.assertIn("01012345678", s[1][1])
        self.assertTrue(s[1][4])


if __name__ == "__main__":
    unittest.main()
