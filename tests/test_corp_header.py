"""표의 열 제목이 '법인등록번호'인 열의 법인 번호를 외국인·주민등록번호로 잡던 오탐 (D-141). 합성 값만.

BMT 시료(D-140)에서 찾음: 앞 글자에 '법인등록번호'가 있을 때만 법인으로 보고, 표 열 제목은 보지 않았음.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii.detectors import rrn_checksum  # noqa: E402
from pii.scanner import scan_file  # noqa: E402
from pii.settings import defaults  # noqa: E402

W = (2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5)


def _with_check(body12: str, ok: bool) -> str:
    c = (11 - sum(int(a) * b for a, b in zip(body12, W)) % 11) % 10
    d = body12 + str(c if ok else (c + 1) % 10)
    assert rrn_checksum(d) == ok
    return f"{d[:6]}-{d[6:]}"


# 합성: 날짜처럼 보이는 법인 번호 (일곱째 자리 1·3·5·6 — 주민·외국인 모양), 주민 검증식은 틀리게
CORPS = [_with_check("110111512345", False), _with_check("134811623456", False),
         _with_check("160111334567", False), _with_check("284211145678", False)]
RRN = _with_check("900101123456", True)
FRN = "900101-5234561"


class CorpColumn(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _csv(self, name, header, values):
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding="utf-8-sig") as fh:
            fh.write(f"구분,{header}\n" + "".join(f"{i},{v}\n" for i, v in enumerate(values)))
        return scan_file(p, dict(defaults(), _exceptions={}))["counts"]

    def test_corp_column_is_not_rrn_or_frn(self):
        for hdr in ("법인등록번호", "법인번호", "법인 등록번호"):
            c = self._csv("a.csv", hdr, CORPS)
            self.assertFalse(c.get("rrn") or c.get("frn"), (hdr, c))

    def test_corp_column_in_xlsx(self):
        import openpyxl
        p = os.path.join(self.tmp, "a.xlsx")
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["법인명", "법인등록번호", "대표전화"])
        for i, v in enumerate(CORPS):
            ws.append([f"합성법인{i}", v, "1588-0000"])
        wb.save(p)
        c = scan_file(p, dict(defaults(), _exceptions={}))["counts"]
        self.assertFalse(c.get("rrn") or c.get("frn"), c)

    def test_mixed_personal_column_still_found(self):
        # '주민(법인)등록번호'처럼 개인 번호도 받는 열은 그대로 찾는다
        self.assertEqual(self._csv("b.csv", "주민(법인)등록번호", [RRN]).get("rrn"), 1)
        self.assertEqual(self._csv("c.csv", "외국인등록번호", [FRN]).get("frn"), 1)

    def test_other_columns_unchanged(self):
        self.assertEqual(self._csv("d.csv", "등록번호", [FRN]).get("frn"), 1)
        self.assertEqual(self._csv("e.csv", "주민등록번호", [RRN]).get("rrn"), 1)


def _frn_valid(body12: str) -> str:
    c = (13 - sum(int(a) * b for a, b in zip(body12, W)) % 11) % 10
    return f"{body12[:6]}-{body12[6:]}{c}"


def _corp(body12: str) -> str:
    c = (10 - sum(int(a) * (1 if i % 2 == 0 else 2) for i, a in enumerate(body12)) % 10) % 10
    return f"{body12[:6]}-{body12[6:]}{c}"


class OrgMarkedLine(unittest.TestCase):
    """열 제목을 넘겨받지 못하는 HTML·한글·PDF 표: 줄에 '(주)' 같은 법인 표기 + 법인 검증식 맞음 → 법인 번호 (D-141)."""

    def _types(self, text, near=""):
        from pii.detectors import Detector
        from pii.settings import ALL_TYPES
        return [f.type_id for f in Detector(enabled=ALL_TYPES).scan(text, near=[near] if near else None)
                if f.type_id in ("rrn", "frn")]

    def test_corp_number_in_company_line(self):
        found = 0
        for body in ("120111359453", "284211519268", "110111634567", "134811412345", "160111223344"):
            v = _corp(body)
            d = v.replace("-", "")
            if rrn_checksum(d):
                continue                                    # 주민 검증식도 맞는 값은 남기는 정책 — 시험 대상 아님
            found += 1
            self.assertEqual(self._types(f"(주)가나정보   {v}   322-99-19258   1544-8061"), [], v)
            self.assertEqual(self._types(v, near="주식회사 다라시스템"), [], v + " (앞 줄)")
        self.assertGreater(found, 2)

    def test_personal_numbers_in_company_line_kept(self):
        self.assertEqual(self._types(f"(주)가나정보 대표이사 홍길동 {RRN}"), ["rrn"])
        self.assertEqual(self._types(f"(주)가나정보 근로자 NGUYEN {_frn_valid('900101523456')}"), ["frn"])

    def test_without_company_mark_unchanged(self):
        v = _corp("110111634567")
        self.assertEqual(self._types(f"등록번호 {v}") != [], True)


if __name__ == "__main__":
    unittest.main()
