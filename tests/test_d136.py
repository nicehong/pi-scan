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


if __name__ == "__main__":
    unittest.main()
