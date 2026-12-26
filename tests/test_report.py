"""한 장 요약 보고서(PDF, D-62): 한 쪽, 원래 값·가린 값 없음. 합성 값만."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii.exporter import export  # noqa: E402
from pii.pdfmini import FontError, TrueType, find_font  # noqa: E402
from pii.scanner import Scanner  # noqa: E402
from pii.settings import defaults  # noqa: E402

try:
    find_font()
    HAVE_FONT = True
except FontError:
    HAVE_FONT = False

RAW = ["010-2345-6789", "880101-1234568", "hong.gildong@example.com"]


def scan(path):
    s = defaults()
    s["workers"] = 1
    sc = Scanner()
    sc.start([path], s)
    sc.wait()
    return sc


@unittest.skipUnless(HAVE_FONT, "한글 TrueType 글꼴 없음")
class ReportTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def pdf_text(self, sc):
        import pypdfium2 as pdfium
        out = export(sc, os.path.join(self.d, "r.pdf"))
        doc = pdfium.PdfDocument(out)
        try:
            self.assertEqual(len(doc), 1)
            return doc[0].get_textpage().get_text_range().replace("\xa0", " "), os.path.getsize(out)
        finally:
            doc.close()

    def test_found(self):
        src = os.path.join(self.d, "src")
        os.makedirs(src)
        with open(os.path.join(src, "명단.txt"), "w", encoding="utf-8") as fh:
            fh.write(f"성명: 홍길동\n연락처 {RAW[0]}\n주민번호 {RAW[1]}\n메일 {RAW[2]}\n")
        text, size = self.pdf_text(scan(src))
        self.assertIn("개인정보 검사 결과 요약", text)
        self.assertIn("명단.txt", text)
        for raw in RAW:
            self.assertNotIn(raw, text)
        self.assertNotIn("****", text)                 # 가린 값도 넣지 않음
        self.assertNotIn("홍*동", text)
        self.assertLess(size, 1_500_000)               # 글꼴을 줄여 넣음
        self.assertIn("검사 범위: 검사 못함 0개", text)   # 검사하지 못한 범위도 한 장에 (D-119 B6)
        self.assertIn("일부만 검사 0개", text)

    def test_end_of_a_long_name_is_kept(self):
        """판 번호만 다른 긴 이름의 파일을 보고서에서 구분할 수 있다 (D-259)."""
        src = os.path.join(self.d, "2026년도 공공서비스 이용 활성화 사업 추진 자료 모음", "참여자 명단과 비상 연락처를 모아 둔 폴더", "부서 자료")
        os.makedirs(src)
        name = "2026년도 공공서비스 이용 활성화 사업 참여자 명단과 비상 연락처 정리(최종)_수정본_v"
        for i in (3, 4):
            with open(os.path.join(src, f"{name}{i}.txt"), "w", encoding="utf-8") as fh:
                fh.write(f"성명: 홍길동\n연락처 {RAW[0]}\n")
        text, _ = self.pdf_text(scan(src))
        for end in ("v3.txt", "v4.txt", "부서 자료"):
            self.assertIn(end, text)
        self.assertGreaterEqual(text.count("2026년도 공공"), 2)          # 앞부분도 남는다

    def test_clean_and_empty(self):
        src = os.path.join(self.d, "src")
        os.makedirs(src)
        text, _ = self.pdf_text(scan(src))
        self.assertIn("검사할 수 있는 파일이 없었습니다", text)
        with open(os.path.join(src, "메모.txt"), "w", encoding="utf-8") as fh:
            fh.write("회의는 내일 합니다\n")
        text, _ = self.pdf_text(scan(src))
        self.assertIn("발견되지 않았습니다", text)


class FontSubsetTest(unittest.TestCase):
    @unittest.skipUnless(HAVE_FONT, "한글 TrueType 글꼴 없음")
    def test_subset_keeps_glyph_ids(self):
        f = find_font()
        sub = TrueType(f.subset("가나다 ABC"), "sub")
        self.assertEqual(sub.num_glyphs, f.num_glyphs)
        self.assertEqual(sub.cmap.get(ord("가")), f.cmap.get(ord("가")))
        self.assertLess(len(sub.data), len(f.data))

    def test_restricted_font_not_embeddable(self):
        f = TrueType.__new__(TrueType)
        f.fs_type = 0x0002
        self.assertFalse(f.embeddable)
        f.fs_type = 0x0008
        self.assertTrue(f.embeddable)


if __name__ == "__main__":
    unittest.main()
