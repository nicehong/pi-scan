"""Privacy-i 보고서 해석·'비교 포함' 판정 (D-145). 보고서는 시험 안에서 만든 합성본 — 실제 PC 이름·IP 없음."""
from __future__ import annotations

import os
import sys
import unicodedata
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools", "bmt"))

import fill_privacy_i as fp  # noqa: E402

BASE = r"D:\시험\BMT_시료"


def _report(rows, meta=True, close_td=True):
    td = (lambda c: f"<td>{c}</td>") if close_td else (lambda c: f"<td>{c}")
    head = ""
    if meta:
        head = ("<table><tr><th>항 목</th><th>내 용</th></tr>"
                "<tr><td>컴퓨터명</td><td>SYNTH-PC-01</td></tr><tr><td>I P</td><td>192.0.2.10</td></tr>"
                "<tr><td>검사 종류</td><td>파일 검사</td></tr><tr><td>총 파일 합계</td><td>3</td></tr></table>")
    body = "".join("<tr>" + "".join(td(c) for c in r) + "</tr>" for r in rows)
    return ("<html><body>" + head + "<table><tr><th>No.</th><th>파일명</th><th>패턴 이름</th><th>패턴 개수</th>"
            "<th>변조 여부</th><th>경로</th></tr>" + body + "</table></body></html>")


ROWS = [["1", "a.txt", "핸드폰 번호", "3", "N", BASE + r"\01_텍스트\a.txt"],
        ["2", "a.txt", "주민 등록 번호", "1,204", "N", BASE + r"\01_텍스트\a.txt"],
        ["3", "R&amp;D (1)#.csv", "E-Mail 주소", "2", "N", BASE + r"\02_표\R&amp;D (1)#.csv"],
        ["4", "x.jpg", "계좌 번호", "1", "Y", BASE + r"\08_확장자변조\x.jpg"],
        ["5", "b.hwpx", "텍스트 추출 실패", "", "N", BASE + r"\03_문서\b.hwpx"],
        ["6", "정답표.xlsx", "핸드폰 번호", "9", "N", r"D:\시험\정답표.xlsx"]]


class Parse(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _read(self, html: str, enc: str):
        p = os.path.join(self.tmp, "r.html")
        with open(p, "wb") as fh:
            fh.write(html.encode(enc) if enc != "utf-16-nobom" else html.encode("utf-16-le"))
        return fp.read_report(p)

    def _check(self, r):
        self.assertEqual(dict(r.counts["01_텍스트/a.txt"]), {"mobile": 3, "rrn": 1204})
        self.assertEqual(dict(r.counts["02_표/R&D (1)#.csv"]), {"email": 2})
        self.assertEqual(r.status["03_문서/b.hwpx"], "확인 불가(텍스트 추출 실패)")
        self.assertEqual(r.spoof, {"08_확장자변조/x.jpg"})
        self.assertEqual(r.outside, 1)
        self.assertEqual(r.errors, [])

    def test_encodings(self):
        for enc in ("utf-8", "utf-8-sig", "utf-16", "utf-16-nobom"):
            self._check(self._read(_report(ROWS), enc))

    def test_meta_drops_pc_name_and_ip(self):
        r = self._read(_report(ROWS), "utf-16")
        self.assertEqual(r.meta, {"검사 종류": "파일 검사", "총 파일 합계": "3"})
        self.assertNotIn("SYNTH-PC-01", repr(vars(r)))
        self.assertNotIn("192.0.2.10", repr(vars(r)))

    def test_separators_nfd_and_unclosed_cells(self):
        rows = [r[:] for r in ROWS]
        rows[0][5] = unicodedata.normalize("NFD", rows[0][5]).replace("\\", "/")
        rows[1][5] = rows[1][5].replace("\\", "\\\\")
        self._check(self._read(_report(rows, close_td=False), "utf-8"))

    def test_header_with_stray_empty_cell(self):
        # 실제 보고서: 머리 행 앞에 빈 칸이 하나 더 잡혀 열이 밀렸음
        html = _report(ROWS).replace("<tr><th>No.</th>", "<tr><td></td><th>No.</th>")
        self._check(self._read(html, "utf-16"))

    def test_errors_duplicate_unknown_missing_header(self):
        rows = ROWS + [["7", "a.txt", "핸드폰 번호", "5", "N", BASE + r"\01_텍스트\a.txt"],
                       ["8", "c.txt", "새 패턴", "1", "N", BASE + r"\01_텍스트\c.txt"]]
        r = self._read(_report(rows), "utf-8")
        self.assertEqual(r.counts["01_텍스트/a.txt"]["mobile"], 3, "중복 행은 첫 행만")
        self.assertEqual(sorted(e[0] for e in r.errors), ["모르는 패턴 이름", "중복 행"])
        r = self._read("<table><tr><td>1</td></tr></table>", "utf-8")
        self.assertEqual([e[0] for e in r.errors], ["표 없음"])


class Judge(unittest.TestCase):
    def _rep(self, counts):
        r = fp.Report()
        for rel, c in counts.items():
            r.counts[rel].update(c)
        return r

    def test_verdicts(self):
        rows = [(1, "01/a.txt", "텍스트(UTF-8)", False, False),       # 양성 대조, 검출
                (2, "01/n.txt", "텍스트(UTF-8)", True, False),        # 음성 — 같은 형식이 읽히므로 Y
                (3, "03/h.hwpx", "한글(hwpx)", False, False),         # 양성 대조, 검출 없음 → N
                (4, "03/n.ods", "ods", True, False),                  # 양성 대조 없음 → 확인 불가
                (5, "07/l.zip", "zip(암호)", False, True),            # 암호 → N
                (6, "08/s.jpg", "txt→.jpg", False, False),            # 변조: 실제 txt 로 판정 → Y
                (7, "08/s.bak", "hwpx→.bak", False, False),           # 변조: 실제 hwpx → N
                (8, "09/t.txt", "txt", True, False)]                  # 형식 'txt' 양성 없음 → 확장자 txt 로 → Y
        v, table = fp.judge(rows, self._rep({"01/a.txt": {"mobile": 1}}))
        self.assertEqual({k: x[0] for k, x in v.items()},
                         {1: "Y", 2: "Y", 3: "N", 4: "확인 불가", 5: "N", 6: "Y", 7: "N", 8: "Y"})
        self.assertIn("확장자 변조", v[6][2])
        self.assertEqual(table[("형식", "한글(hwpx)")], (1, 0))


if __name__ == "__main__":
    unittest.main()
