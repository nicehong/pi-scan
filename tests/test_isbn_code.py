"""D-185: ISBN 같은 긴 코드 안에 주민번호 모양 13자리가 들어 있어 주민번호로 잡히던 오탐 (2026-12-20 사용자 제보 '20주민번호628').
- 붙임표로 앞뒤 숫자 묶음과 이어진 값('20-…-…-628')은 긴 코드의 일부로 보고 뺌 — 바로 앞에 '주민' 표지가 있으면 그대로 판정
- 'ISBN·ISSN·ISNI·DOI' 표지 바로 뒤 값은 붙임표가 있어도 뺌(전에는 '의심')
값은 모두 합성 값(검증번호를 맞춘 가짜 번호)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii.detectors import Detector, rrn_checksum  # noqa: E402


def fake(front="820301", back6="123456"):
    for c in "0123456789":
        if rrn_checksum(front + back6 + c):
            return f"{front}-{back6}{c}"
    raise AssertionError


R = fake()


def rrn(text):
    d = Detector()
    return [f.grade for f in d.scan(text) if f.type_id == "rrn"], dict(d.dropped)


class LongCode(unittest.TestCase):
    def test_hyphen_chain_dropped(self):
        for t in (f"20-{R}-628", f"{R}-628", f"20-{R}", f"ISBN 20-{R}-628", f"도서번호 20-{R}-628"):
            g, dr = rrn(t)
            self.assertEqual(g, [], t)
            self.assertTrue(dr, t)

    def test_standard_code_label(self):
        for t in (f"ISBN {R}", f"ISBN-13: {R}", f"ISSN {R}", f"DOI {R}"):
            self.assertEqual(rrn(t)[0], [], t)

    def test_real_rrn_kept(self):
        for t in (f"주민등록번호 {R}", f"주민번호: {R}, 연락처 010-2345-6789", f"1. {R}", f"성명 홍길동 {R} 서울",
                  f"20 {R} 628", f"주민번호 {R}-1"):
            self.assertTrue(rrn(t)[0], t)


if __name__ == "__main__":
    unittest.main()
