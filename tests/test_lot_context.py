"""주민·외국인번호 모양의 로트·제조번호 (D-142, 사용자 승인 2026-12-04). 합성 값만 — 검증번호는 시험 안에서 계산.

정책
- LOT 문맥 + 검증번호 불일치(또는 검증번호 없는 2020.10 이후 생년) → 제외, 사유 개수만 기록
- LOT 문맥 + 검증번호 일치 → '의심' + 근거 'LOT·제조번호 문맥과 충돌'
- LOT 문맥 + 주민·외국인 표지 → 지우지 않고 '의심'
- 문맥 없는 검증번호 일치 → '확실' 유지, 1920년 이전 출생은 '가능성 높음'
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii.detectors import Detector, frn_checksum, rrn_checksum  # noqa: E402
from pii.settings import ALL_TYPES  # noqa: E402

W = (2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5)


def _rrn(body12: str, ok: bool = True) -> str:
    c = (11 - sum(int(a) * b for a, b in zip(body12, W)) % 11) % 10
    d = body12 + str(c if ok else (c + 1) % 10)
    assert rrn_checksum(d) == ok
    return f"{d[:6]}-{d[6:]}"


def _frn(body12: str, ok: bool = True) -> str:
    c = (13 - sum(int(a) * b for a, b in zip(body12, W)) % 11) % 10
    d = body12 + str(c if ok else (c + 1) % 10)
    assert frn_checksum(d) == ok
    return f"{d[:6]}-{d[6:]}"


GOOD, BAD = _rrn("900101123456"), _rrn("900101123456", False)
NEW = _rrn("210315312345", False)          # 2021년생 — 새 체계(검증번호 없음)


class LotContext(unittest.TestCase):
    def setUp(self):
        self.det = Detector(enabled=ALL_TYPES)

    def _ids(self, text, header=""):
        h = (lambda pos: header) if header else None
        return [(f.type_id, f.grade, f.evidence) for f in self.det.scan(text, header_at=h) if f.type_id in ("rrn", "frn")]

    def test_t01_lot_bad_checksum_dropped(self):
        for word in ("LOT No.", "Lot", "로트", "Batch", "배치번호", "제조번호", "자재 번호", "생산번호", "유통기한", "제조일자"):
            self.assertEqual(self._ids(f"{word} {BAD}"), [], word)
        self.assertEqual(self.det.dropped["LOT·제조번호 문맥 + 검증번호 불일치"], 10)

    def test_t02_lot_new_scheme_suspect(self):
        # 2026-12-04 사용자 결정(D-157): 새 체계(2020.10 이후)는 검증번호가 없어 로트 번호와 가를 수 없으므로 버리지 않고 '의심'
        r = self._ids(f"LOT {NEW}")
        self.assertEqual([(t, g) for t, g, _ in r], [("rrn", "suspect")])
        self.assertIn("LOT·제조번호 문맥과 충돌", " ".join(r[0][2]))

    def test_t03_lot_good_checksum_suspect(self):
        r = self._ids(f"LOT No {GOOD}")
        self.assertEqual([x[:2] for x in r], [("rrn", "suspect")])
        self.assertIn("LOT·제조번호 문맥과 충돌", r[0][2])

    def test_t04_lot_with_person_label_kept(self):
        r = self._ids(f"주민번호/LOT {BAD}")
        self.assertEqual([x[:2] for x in r], [("rrn", "suspect")])
        r = self._ids(f"외국인등록번호 LOT {_frn('900101523456', False)}")
        self.assertEqual([x[:2] for x in r], [("frn", "suspect")])

    def test_t05_lot_header_column(self):
        self.assertEqual(self._ids(BAD, header="Lot No"), [])
        self.assertEqual([x[:2] for x in self._ids(GOOD, header="로트번호")], [("rrn", "suspect")])

    def test_t06_no_context_unchanged(self):
        self.assertEqual([x[:2] for x in self._ids(GOOD)], [("rrn", "sure")])
        self.assertEqual([x[:2] for x in self._ids(f"주민등록번호 {BAD}")], [("rrn", "likely")])

    def test_t07_numbers_on_one_line_judged_separately(self):
        # LOT 번호 뒤의 주민번호, 주민번호 뒤의 LOT 번호 — 각각 자기 앞 문맥으로 판정
        self.assertEqual([x[:2] for x in self._ids(f"LOT 20261204 담당 주민번호 {GOOD}")], [("rrn", "sure")])
        r = self._ids(f"주민번호 {GOOD}, LOT {BAD}")
        self.assertEqual([x[:2] for x in r], [("rrn", "sure")])

    def test_t08_english_word_boundary(self):
        for word in ("pilot", "slot", "Lottery", "batches"):
            self.assertEqual([x[:2] for x in self._ids(f"{word} {GOOD}")], [("rrn", "sure")], word)

    def test_t09_before_1920_downgraded(self):
        r = self._ids(_rrn("150101123456"))
        self.assertEqual([x[:2] for x in r], [("rrn", "suspect")])        # '주민' 표지가 없으면 '의심'까지 (D-180)
        self.assertIn("1920년 이전 출생 번호", r[0][2])
        self.assertEqual([x[:2] for x in self._ids(_rrn("200101123456"))], [("rrn", "sure")])

    def test_t10_far_lot_word_ignored(self):
        # 25자보다 먼 LOT 낱말은 이 번호의 문맥이 아님
        self.assertEqual([x[:2] for x in self._ids(f"LOT 표기 안내문입니다. 아래는 담당자 정보입니다: {GOOD}")], [("rrn", "sure")])


if __name__ == "__main__":
    unittest.main()


def _ean(body12: str) -> str:
    s = sum(int(x) * (3 if i % 2 else 1) for i, x in enumerate(body12))
    return body12 + str((10 - s % 10) % 10)


class KoreanBarcode(unittest.TestCase):
    """한국 상품 바코드(880, EAN-13)를 주민·외국인 '의심'으로 잡던 오탐 (D-152, BMT 시료 3판 상품 목록 함정)"""

    def setUp(self):
        self.det = Detector(enabled=ALL_TYPES)

    def _ids(self, text):
        return [(f.type_id, f.grade) for f in self.det.scan(text) if f.type_id in ("rrn", "frn")]

    def _barcodes(self, gender_digits):
        out = []
        for g in gender_digits:
            for tail in ("12345", "54321", "90817"):
                d = _ean("880" + "1" + "15" + g + tail)          # 880115-g…: 1988-01-15 생 모양
                if not (rrn_checksum(d) or frn_checksum(d)):
                    out.append(d)
        self.assertTrue(out)
        return out

    def test_bare_barcode_cell_dropped(self):
        for d in self._barcodes("12345678"):
            self.assertEqual(self._ids(d), [], "표 칸 하나에 바코드만 있는 경우")
            self.assertEqual(self._ids(f"사무용 의자 {d} 12,000원"), [])
        self.assertGreater(self.det.dropped["한국 상품 바코드(EAN-13) 모양 + 검증번호 불일치"], 0)

    def test_real_numbers_kept(self):
        good = _rrn("880115123456").replace("-", "")
        self.assertEqual(self._ids(good), [("rrn", "sure")], "검증번호 맞는 1988년생 번호는 그대로")
        bad = self._barcodes("1")[0]
        self.assertEqual(len(self._ids(f"주민등록번호 {bad}")), 1, "주민 표지가 있으면 남김")
        self.assertEqual(len(self._ids(f"{bad[:6]}-{bad[6:]}")), 1, "하이픈 있는 값은 남김")
        not_ean = bad[:12] + str((int(bad[12]) + 1) % 10)
        if not (rrn_checksum(not_ean) or frn_checksum(not_ean)):
            self.assertEqual(len(self._ids(not_ean)), 1, "바코드 검증식이 틀리면 남김")
