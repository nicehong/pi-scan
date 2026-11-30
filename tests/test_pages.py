"""워드·한글 '저장 당시 쪽' 위치 표기 (D-54) 시험 — 파일 규격대로 만든 합성 문서(가짜 값)."""
from __future__ import annotations

import os
import shutil
import struct
import sys
import tempfile
import unittest
import zipfile
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from pii.extractors.binary import hwp_segments_from_sections  # noqa: E402
from pii.scanner import scan_file  # noqa: E402
from pii.settings import defaults  # noqa: E402

WNS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
BR = "<w:r><w:lastRenderedPageBreak/></w:r>"


def wp(text, br=False, mid=None):
    """워드 문단. br=True 면 문단 맨 앞에서 쪽이 넘어감, mid=(앞, 뒤) 면 문단 가운데서 넘어감."""
    if mid:
        return f"<w:p><w:r><w:t xml:space=\"preserve\">{mid[0]}</w:t></w:r>{BR}<w:r><w:t>{mid[1]}</w:t></w:r></w:p>"
    return f"<w:p>{BR if br else ''}<w:r><w:t>{text}</w:t></w:r></w:p>"


def docx(path, body):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", f"<w:document {WNS}><w:body>{body}</w:body></w:document>")


def hp(text, flags=(393216,), textpos=(0,), inner=""):
    segs = "".join(f'<hp:lineseg textpos="{t}" vertpos="0" flags="{f}"/>' for t, f in zip(textpos, flags))
    return f'<hp:p id="0"><hp:run><hp:t>{text}</hp:t></hp:run>{inner}<hp:linesegarray>{segs}</hp:linesegarray></hp:p>'


def hwpx(path, *sections):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        for i, body in enumerate(sections):
            z.writestr(f"Contents/section{i}.xml",
                       f'<hs:sec xmlns:hs="s" xmlns:hp="p">{body}</hs:sec>')


def locs(r):
    return sorted((x["type_id"], x["location"].split(",")[0] if "글자" in x["location"] else x["location"])
                  for x in r["findings"])


class Pages(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d)

    def p(self, n):
        return os.path.join(self.d, n)

    def test_docx_rendered_page_breaks(self):
        body = (wp("성명: 홍길동") + wp("연락처 010-1111-2222", br=True)
                + "<w:tbl><w:tr><w:tc>" + wp("성명") + "</w:tc><w:tc>" + wp("연락처") + "</w:tc></w:tr>"
                + "<w:tr><w:tc>" + wp("김민지") + "</w:tc><w:tc>" + wp("010-3333-4444") + "</w:tc></w:tr></w:tbl>"
                + wp(None, mid=("안내 문장입니다 ", "비상 연락처 010-5555-6666")))
        docx(self.p("a.docx"), body)
        L = locs(scan_file(self.p("a.docx"), defaults()))
        self.assertIn(("name", "1쪽, 1번째 문단"), L)
        self.assertIn(("mobile", "2쪽, 2번째 문단"), L)
        self.assertIn(("name", "2쪽, 표 1의 2행 1열"), L)                # 표 행은 행이 시작된 쪽
        self.assertIn(("mobile", "3쪽, 3번째 문단"), L)          # 문단 가운데서 넘어간 뒤의 값은 다음 쪽

    def test_docx_without_markers_gets_estimate(self):
        """워드 쪽 표시가 없는 docx 는 글자 양으로 계산한 '약 N쪽' (D-55). 직접 넣은 쪽 나누기에서 다음 쪽."""
        body = wp("성명: 홍길동") + '<w:p><w:r><w:br w:type="page"/></w:r></w:p>' + wp("연락처 010-1111-2222")
        docx(self.p("b.docx"), body)
        L = locs(scan_file(self.p("b.docx"), defaults()))
        self.assertIn(("name", "약 1쪽, 1번째 문단"), L)
        self.assertIn(("mobile", "약 2쪽, 3번째 문단"), L)

    def test_hwpx_lineseg_flags(self):
        first = 393216 | 1                                      # 쪽의 첫 줄
        table = ('<hp:tbl><hp:tr><hp:tc><hp:subList>'
                 + hp("성명: 김민지", flags=(first,)) + '</hp:subList></hp:tc></hp:tr></hp:tbl>')   # 표 안 줄은 세지 않음
        s0 = (hp("성명: 홍길동", flags=(first,))
              + hp("연락처 010-1111-2222", flags=(first,))
              + hp("", inner=table)
              + hp("안내 문장 비상 연락처 010-5555-6666", flags=(393216, first), textpos=(0, 6)))
        s1 = hp("이메일 kim.minji@example.com", flags=(first,))            # 다음 구역 → 다음 쪽
        hwpx(self.p("c.hwpx"), s0, s1)
        L = locs(scan_file(self.p("c.hwpx"), defaults()))
        self.assertIn(("name", "1쪽, 1번째 문단"), L)
        self.assertIn(("mobile", "2쪽, 2번째 문단"), L)
        self.assertIn(("name", "2쪽, 3번째 문단 (표 안)"), L)
        self.assertIn(("mobile", "3쪽, 4번째 문단"), L)          # 줄 가운데(6번째 글자부터) 다음 쪽 (표만 든 문단은 번호를 매기지 않음)
        self.assertIn(("email", "4쪽, 5번째 문단"), L)

    def test_hwpx_without_lineseg_gets_estimate(self):
        with zipfile.ZipFile(self.p("d.hwpx"), "w") as z:
            z.writestr("Contents/section0.xml", '<hs:sec xmlns:hs="s" xmlns:hp="p"><hp:p><hp:run><hp:t>연락처 010-1111-2222</hp:t></hp:run></hp:p></hs:sec>')
        L = locs(scan_file(self.p("d.hwpx"), defaults()))
        self.assertEqual(L, [("mobile", "약 1쪽, 1번째 문단")])

    def test_hwp_binary_line_seg(self):
        def rec(tag, body=b"", level=0):
            return struct.pack("<I", tag | (level << 10) | (len(body) << 20)) + body

        def line(textpos, flags):
            return struct.pack("<9I", textpos, 0, 0, 0, 0, 0, 0, 0, flags)
        u = lambda t: t.encode("utf-16-le")                    # noqa: E731
        sec = (rec(66) + rec(67, u("성명: 홍길동"), 1) + rec(69, line(0, 1), 1)
               + rec(66) + rec(67, u("연락처 010-1111-2222"), 1) + rec(69, line(0, 1), 1)
               + rec(66, level=2) + rec(67, u("표 안 이메일 a.b@example.com"), 3) + rec(69, line(0, 1), 3)   # 표 안 줄은 세지 않음
               + rec(66) + rec(67, u("안내 문장 비상 010-5555-6666"), 1) + rec(69, line(0, 0) + line(6, 1), 1))
        comp = zlib.compressobj(9, zlib.DEFLATED, -15)
        segs = list(hwp_segments_from_sections([comp.compress(sec) + comp.flush()], True))
        got = [(s.base, s.page_at(0), s.page_at(len(s.text) - 1)) for s in segs]
        self.assertEqual(got, [("1번째 문단", 1, 1), ("2번째 문단", 2, 2), ("3번째 문단", 2, 2), ("4번째 문단", 2, 3)])
        sec2 = rec(66) + rec(67, u("연락처 010-1111-2222"), 1)                      # 줄 배치 정보 없음
        comp = zlib.compressobj(9, zlib.DEFLATED, -15)
        segs = list(hwp_segments_from_sections([comp.compress(sec2) + comp.flush()], True))
        self.assertTrue(segs[0].pages_approx)                                    # 줄 배치 정보 없음 → '약 N쪽'
        self.assertEqual(segs[0].locate(0, 3)[0], "약 1쪽, 1번째 문단")


if __name__ == "__main__":
    unittest.main()


class Estimator(unittest.TestCase):
    """D-55 글자 양으로 계산하는 쪽: 긴 문서에서 쪽이 늘고, 문단 가운데서 넘어가며, 쪽 나누기에서 다음 쪽."""

    def test_estimator_basics(self):
        from pii.extractors.pages import PageEstimator
        e = PageEstimator("word")
        first = e.paragraph("가" * 100)
        self.assertEqual(first, [(0, 1)])
        for _ in range(60):
            e.paragraph("나" * 50)
        self.assertGreaterEqual(e.page, 2)
        long = e.paragraph("다" * 6000)                       # 몇 쪽에 걸친 문단
        self.assertGreater(len(long), 1)
        self.assertTrue(all(a[1] < b[1] and a[0] < b[0] for a, b in zip(long, long[1:])))
        p = e.page
        e.page_break()
        self.assertEqual(e.paragraph("라")[0][1], p + 1)
