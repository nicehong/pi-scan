"""법인등록번호를 외국인등록번호로 잘못 잡던 오탐 (D-136, 사용자 제보 2026-12-04). 합성 값만.
원인: 외국인등록번호 문맥 낱말 '등록번호'가 '법인등록번호'에도 들어 있고, 외국인 쪽에는 법인 표지 제외 규칙이 없었음."""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii.detectors import Detector  # noqa: E402
from pii.settings import ALL_TYPES  # noqa: E402

CORP = "120111-5234567"      # 합성: 형식만 외국인등록번호와 같고 일곱째 자리가 5


def frn(text):
    return [f.type_id for f in Detector(enabled=ALL_TYPES).scan(text) if f.type_id == "frn"]


class CorpLabelIsNotForeign(unittest.TestCase):
    def test_reported_shape(self):
        self.assertEqual(frn(f"사업자등록번호 468-88-00077 법인등록번호 {CORP}"), [])

    def test_corp_labels(self):
        for label in ("법인등록번호", "법인번호", "법인 등록번호", "법인등록"):
            self.assertEqual(frn(f"{label} {CORP}"), [], label)
            self.assertEqual(frn(f"{label}: {CORP}"), [], label + ":")

    def test_foreign_label_still_found(self):
        self.assertEqual(frn(f"외국인등록번호 {CORP}"), ["frn"])
        self.assertEqual(frn(f"외국인 등록번호: {CORP}"), ["frn"])

    def test_plain_registration_number_unchanged(self):
        # 표지 없이 '등록번호'만 있는 경우는 이전과 같이 찾음 (외국인 쪽 문맥)
        self.assertEqual(frn(f"등록번호 {CORP}"), ["frn"])


RRN_LABELED = "900101-1234567"   # 합성 주민등록번호 형식 (주민 표지가 있으면 주민번호로 검출)


def rrn(text):
    return [f.type_id for f in Detector(enabled=ALL_TYPES).scan(text) if f.type_id == "rrn"]


class CorpLabelBoundary(unittest.TestCase):
    """표지와 번호 사이 경계 문자(줄바꿈·탭·괄호·표 칸 경계)는 같은 문맥으로 본다 (피드백 P2)."""

    def test_separators_between_label_and_number(self):
        for sep in ("\n", "\t", "(", " | ", "|", " = ", "\r\n"):
            self.assertEqual(frn(f"법인등록번호{sep}{CORP}"), [], repr(sep))

    def test_label_beyond_window_is_ignored(self):
        # 법인 표지가 번호에서 20자를 넘게 떨어져 있으면 문맥으로 보지 않는다 (창 크기 규칙, D-136 명세)
        far = "법인등록번호 관련 자료를 확인하여 주시기 바랍니다 "
        self.assertEqual(frn(far + CORP), ["frn"])

    def test_label_inside_window_is_used(self):
        self.assertEqual(frn("법인등록번호 확인 " + CORP), [])


class NearestLabelWins(unittest.TestCase):
    """같은 창에 외국인·법인 표지가 함께 있으면 번호에 더 가까운 표지를 따른다 (D-137 결정)."""

    FOREIGN = "111111-5234567"  # 합성: 외국인 번호 형식 (일곱째 자리 5)

    def test_corp_label_nearest_wins_over_foreign_label(self):
        # '외국인등록번호' 뒤에 '법인등록번호'가 바로 붙은 번호는 법인 번호
        self.assertEqual(frn(f"외국인등록번호 법인등록번호 {CORP}"), [])

    def test_foreign_label_nearest_wins_over_corp_label(self):
        self.assertEqual(frn(f"법인등록번호 외국인등록번호 {self.FOREIGN}"), ["frn"])

    def test_two_numbers_each_with_own_label(self):
        self.assertEqual(frn(f"외국인등록번호 {self.FOREIGN} 법인등록번호 {CORP}"), ["frn"])
        self.assertEqual(frn(f"법인등록번호 {CORP} 외국인등록번호 {self.FOREIGN}"), ["frn"])


class CrossRrn(unittest.TestCase):
    """D-136 변경이 주민등록번호 검출을 바꾸지 않음."""

    def test_rrn_label_unchanged(self):
        self.assertEqual(rrn(f"주민등록번호 {RRN_LABELED}"), ["rrn"])
        self.assertEqual(rrn(f"주민번호: {RRN_LABELED}"), ["rrn"])

    def test_corp_label_does_not_create_rrn(self):
        self.assertEqual(rrn(f"법인등록번호 {CORP}"), [])
        self.assertEqual(rrn(f"사업자등록번호 468-88-00077 법인등록번호 {CORP}"), [])


if __name__ == "__main__":
    unittest.main()
