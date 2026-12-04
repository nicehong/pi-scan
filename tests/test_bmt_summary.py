"""BMT 정답표 '요약' 시트 수식이 손으로 계산한 값과 같은지 (D-147, 개발자 피드백 ⑦). 합성 정답 3개 파일.

openpyxl 은 수식을 계산하지 않는다 — LibreOffice 로 다시 계산(xlsx→ods→xlsx)한 뒤 값을 읽는다.
LibreOffice 가 없으면(리눅스 CI 등) 사유를 밝히고 건너뛴다.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools", "bmt"))

import make_bmt as mb  # noqa: E402

SOFFICE = shutil.which("soffice") or shutil.which("libreoffice")


def _key(base):
    k = mb.Key(base)

    def add(rel, fmt, counts, neg):
        k.files[rel] = {"intent": "시험", "fmt": fmt, "counts": counts, "detail": [], "expect": "", "locked": False,
                        "inner_counts": {}, "neg": neg, "docs": []}
    add("01_텍스트/a.txt", "텍스트(UTF-8)", {"rrn": 3, "mobile": 2}, False)
    add("03_문서/h.hwpx", "한글(hwpx)", {"email": 2}, False)
    add("09_오탐함정/t.txt", "txt", {}, True)
    return k


REF = {"01_텍스트/a.txt": {"status": "detected", "counts": {"rrn": 3, "mobile": 2}},
       "03_문서/h.hwpx": {"status": "detected", "counts": {"email": 2}},
       "09_오탐함정/t.txt": {"status": "detected", "counts": {"rrn": 1}}}
PRIV = {"01_텍스트/a.txt": {"rrn": 2, "mobile": 4}, "09_오탐함정/t.txt": {"mobile": 1}}
INCLUDE = {"01_텍스트/a.txt": "Y", "03_문서/h.hwpx": "N", "09_오탐함정/t.txt": "Y"}

# 손 계산 — (정답, P 검출, P 정답 탐지, P 미탐, P 과탐, P 탐지율, S 검출, S 정답 탐지, S 미탐, S 과탐, S 탐지율)
EXPECT = {
    "① 전체": {
        "주민등록번호": (3, 2, 2, 1, 0, 2 / 3, 4, 3, 0, 1, 1.0),
        "휴대전화번호": (2, 5, 2, 0, 3, 1.0, 2, 2, 0, 0, 1.0),
        "이메일": (2, 0, 0, 2, 0, 0.0, 2, 2, 0, 0, 1.0),
        "주요 10종 합계": (7, 7, 4, 3, 3, 4 / 7, 8, 7, 0, 1, 1.0),
        "개인정보 없는 파일의 검출(오탐)": (None, 1, None, None, None, None, 1),
    },
    "② 비교 포함": {
        "주민등록번호": (3, 2, 2, 1, 0, 2 / 3, 4, 3, 0, 1, 1.0),
        "휴대전화번호": (2, 5, 2, 0, 3, 1.0, 2, 2, 0, 0, 1.0),
        "이메일": (0, 0, 0, 0, 0, "-", 0, 0, 0, 0, "-"),
        "주요 10종 합계": (5, 7, 4, 1, 3, 0.8, 6, 5, 0, 1, 1.0),
        "개인정보 없는 파일의 검출(오탐)": (None, 1, None, None, None, None, 1),
    },
}


@unittest.skipUnless(SOFFICE, "LibreOffice 없음 — 요약 수식을 다시 계산할 수 없어 건너뜀(openpyxl 은 수식을 계산하지 않음)")
class SummaryFormulas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import openpyxl
        cls.tmp = tempfile.mkdtemp()
        p = mb.write_answer(cls.tmp, _key(os.path.join(cls.tmp, "BMT_시료")), REF, 1.0)
        wb = openpyxl.load_workbook(p)
        ws = wb["기록표"]
        hdr = [c.value or "" for c in ws[1]]
        col = {h.split("\n")[0].replace(" ※", ""): i + 1 for i, h in enumerate(hdr) if h.endswith("\nPrivacy-i")}
        inc = next(i + 1 for i, h in enumerate(hdr) if h.startswith("비교 포함"))
        for row in range(2, ws.max_row + 1):
            rel = f"{ws.cell(row, 2).value}/{ws.cell(row, 3).value}"
            for t, nm in mb.MAIN + mb.AUX:
                ws.cell(row, col[nm], PRIV.get(rel, {}).get(t, 0))
            ws.cell(row, inc, INCLUDE[rel])
        filled = os.path.join(cls.tmp, "filled.xlsx")
        wb.save(filled)
        prof = "file://" + os.path.join(cls.tmp, "lo-profile")
        for fmt, src in (("ods", filled), ("xlsx", os.path.join(cls.tmp, "filled.ods"))):
            out = os.path.join(cls.tmp, "calc")
            subprocess.run([SOFFICE, f"-env:UserInstallation={prof}", "--headless", "--convert-to", fmt, "--outdir",
                            out if fmt == "xlsx" else cls.tmp, src], check=True, capture_output=True, timeout=180)
        cls.wb = openpyxl.load_workbook(os.path.join(cls.tmp, "calc", "filled.xlsx"), data_only=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _table(self, title):
        ws = self.wb["요약"]
        rows = [[c.value for c in r] for r in ws.iter_rows()]
        i = next(n for n, r in enumerate(rows) if str(r[0] or "").startswith(title))
        out = {}
        for r in rows[i + 2:]:
            if not r[0]:
                break
            out[str(r[0]).replace(" ※", "")] = tuple(r[1:12])
        return out

    def _check(self, title):
        got = self._table(title)
        for label, exp in EXPECT[title].items():
            for j, e in enumerate(exp):
                if e is None:
                    continue
                g = got[label][j]
                if isinstance(e, float):
                    self.assertAlmostEqual(float(g), e, places=6, msg=(title, label, j))
                else:
                    self.assertEqual(g if not isinstance(g, float) else int(g), e, (title, label, j))

    def test_all_files(self):
        self._check("① 전체")

    def test_included_only(self):
        self._check("② 비교 포함")


class RunMeta(unittest.TestCase):
    """재현 정보 (D-147): 정답 지문은 같은 정답이면 같고, 개수가 하나라도 바뀌면 달라진다. 안내 시트에 남는다."""

    def test_digest_and_guide(self):
        import openpyxl
        k1, k2 = _key("x"), _key("y")
        self.assertEqual(mb.answer_digest(k1), mb.answer_digest(k2))
        k2.files["01_텍스트/a.txt"]["counts"]["rrn"] = 4
        self.assertNotEqual(mb.answer_digest(k1), mb.answer_digest(k2))
        meta = mb.run_meta(20261204, k1)
        self.assertEqual(set(meta), {"seed", "answer_digest", "files", "pi_scan_commit", "python", "os", "tesseract"})
        tmp = tempfile.mkdtemp()
        try:
            wb = openpyxl.load_workbook(mb.write_answer(tmp, k1, None, 0.0, meta))
            text = "\n".join(str(c.value) for c in wb["안내"]["A"] if c.value)
            self.assertIn(f"정답 지문 {meta['answer_digest']}", text)
            self.assertIn("openpyxl", text)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
