"""글자 인식 결과의 흔한 전화번호 오인식 보정 (D-153, BMT 시료 3판 미탐 3건). 합성 값만.

- 지역·휴대전화 번호 첫 자리 0 을 6·8·O 로 읽음 → 고친 결과가 실제 번호대일 때만 0 으로
- 번호 묶음 안에 빈칸 하나 → 빈칸을 번호 끝으로 옮김 (줄 길이 그대로 — 위치 정보 유지)
- 고친 값의 검출 등급은 '가능성 높음'까지, 근거 '글자 인식 보정'
- 문서 글자(글자 인식 아님)에는 쓰지 않는다
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii.extractors import binary  # noqa: E402
from pii.extractors.binary import ocr_fix  # noqa: E402
from pii.settings import defaults  # noqa: E402


class OcrFix(unittest.TestCase):
    def test_lead_digit(self):
        for raw, want in (("주무관(631-721-8914), 이메일", "주무관(031-721-8914), 이메일"),
                          ("값 831-721-8914", "값 031-721-8914"),
                          ("휴대 610-2345-6789", "휴대 010-2345-6789"),
                          ("O10-2345-6789", "010-2345-6789"),
                          ("대표 62-123-4567", "대표 02-123-4567"),
                          ("인터넷 670-1234-5678", "인터넷 070-1234-5678")):
            r = ocr_fix(raw)
            self.assertEqual(str(r), want, raw)
            self.assertEqual(len(r), len(raw))
            self.assertTrue(r.fixes and r.fixes[0][2].startswith("글자 인식 보정"))

    def test_space_inside_number(self):
        for raw, want in (("주무관(02-4364-1 559), 이메일", "주무관(02-4364-1559 ), 이메일"),
                          ("전화 031-72 1-8914", "전화 031-721-8914 ")):
            r = ocr_fix(raw)
            self.assertEqual(str(r), want, raw)
            self.assertEqual(len(r), len(raw))

    def test_not_changed(self):
        for raw in ("생산일 2026-12-04 08:30", "상품 6312-123-4567", "6971-123-4567", "주문 691-123-4567",
                    "A631-721-8914", "1631-721-8914", "계좌 123-45-67890", "02-123-4567", "금액 1 234원",
                    "031-721-8914 외 2건", "쪽 6 / 12"):
            r = ocr_fix(raw)
            self.assertEqual(str(r), raw, raw)
            self.assertEqual(r.fixes, [], raw)


class OcrFixInScan(unittest.TestCase):
    """이미지 검사 경로: 근거·등급 상한이 결과에 들어가고, 문서 글자에는 쓰이지 않음"""

    def _scan(self, lines, name="a.png"):
        from PIL import Image

        from pii.scanner import scan_file
        d = tempfile.mkdtemp()
        p = os.path.join(d, name)
        Image.new("RGB", (40, 20), "white").save(p)
        fake = [ocr_fix(x) for x in lines]
        with mock.patch.object(binary, "ocr_lines", lambda img, settings: fake):
            return scan_file(p, dict(defaults(), reuse_unchanged=False))

    def test_image_finding_has_note_and_grade_cap(self):
        res = self._scan(["담당자 휴대전화 610-2345-6789", "자택 전화 631-721-8914"])
        fs = [f for f in res["findings"] if f["type_id"] in ("mobile", "tel")]
        self.assertEqual(sorted(f["type_id"] for f in fs), ["mobile", "tel"])
        for f in fs:
            self.assertTrue(any(str(e).startswith("글자 인식 보정") for e in f["evidence"]), f["evidence"])
            self.assertNotEqual(f["grade"], "sure", "고친 값은 '확실'까지 올리지 않음")

    def test_plain_text_not_fixed(self):
        from pii.scanner import scan_file
        d = tempfile.mkdtemp()
        p = os.path.join(d, "a.txt")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("담당자 휴대전화 610-2345-6789\n")
        res = scan_file(p, dict(defaults(), reuse_unchanged=False))
        self.assertFalse([f for f in res["findings"] if f["type_id"] == "mobile"], "문서 글자는 보정하지 않음")


if __name__ == "__main__":
    unittest.main()
