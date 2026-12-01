"""가린 주민·외국인등록번호의 검증과 결합 판단 (사용자 지시 2026-12-01, D-82). 합성 값만."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from pii.detectors import Detector, masked_rrn_kind  # noqa: E402

D = Detector()


def kinds(t):
    return [(f.type_id, f.masked) for f in D.scan(t)]


class MaskedRrnValidation(unittest.TestCase):
    def test_valid_front_digits(self):
        self.assertEqual(masked_rrn_kind("790908-1******"), "national")
        self.assertEqual(masked_rrn_kind("000229-3******"), "national")      # 2000년은 윤년
        self.assertEqual(masked_rrn_kind("790908-5******"), "foreign")       # 외국인등록번호도 고유식별정보
        self.assertEqual(masked_rrn_kind("790908-*******"), "unknown")       # 성별까지 가림 → 날짜만 봄

    def test_invalid_front_digits(self):
        for v in ["991399-1******",   # 13월
                  "790932-1******",   # 32일
                  "790231-1******",   # 2월 31일
                  "010229-3******",   # 2001년은 윤년 아님
                  "790908-9******",   # 1800년대 출생 — 살아 있는 사람 아님
                  "790908-0******",
                  "300101-3******"]:  # 2030년 → 미래
            self.assertIsNone(masked_rrn_kind(v), v)
            self.assertEqual(kinds(v), [], v)                                  # '가려진 값'으로도 세지 않음
        self.assertEqual(kinds("법인등록번호 110111-1******"), [])

    def test_alone_stays_masked_and_hides_birth(self):
        self.assertEqual(kinds("790908-1******"), [("masked", "79****-1******")])
        self.assertEqual(kinds("주민등록번호: 790908-1******"), [("masked", "79****-1******")])


class MaskedRrnWithPartner(unittest.TestCase):
    def test_with_name_becomes_birth(self):
        for t in ["성명: 홍길동, 주민등록번호: 790908-1******", "홍길동 790908-1******", "790908-1****** 홍길동",
                  "홍길동\t790908-1******\t010-2345-6789"]:
            got = kinds(t)
            self.assertIn(("birth", "79****-1******"), got, t)
            self.assertIn(("name", "홍*동"), got, t)
            self.assertNotIn("masked", [k for k, _ in got], t)

    def test_with_other_identifier(self):
        f = [x for x in D.scan("연락처 010-2345-6789 / 790908-2******") if x.type_id == "birth"][0]
        self.assertEqual(f.grade, "likely")
        self.assertIn("같은 줄·행에 휴대전화번호 함께 있음", f.evidence)
        self.assertIn("주민등록번호 뒷자리가 가려졌지만 생년월일·성별이 남음", f.evidence)

    def test_word_next_to_number_is_not_name(self):
        self.assertEqual(kinds("주민 790908-1******"), [("masked", "79****-1******")])
        self.assertEqual(kinds("번호 790908-1******"), [("masked", "79****-1******")])

    def test_table_file_counts(self):
        from pii import settings as cfg
        from pii.scanner import scan_file
        d = tempfile.mkdtemp()
        p = os.path.join(d, "명단.csv")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("성명,주민등록번호,비고\n")
            for i in range(30):
                fh.write(f"김민{'준서우'[i % 3]},{790101 + i:06d}-{1 + i % 2}******,메모\n")
            fh.write("홍길동,991399-1******,잘못된 번호\n")
        r = scan_file(p, cfg.normalize(cfg.defaults()))
        self.assertEqual(r["counts"].get("birth"), 30)
        self.assertEqual(r["masked_count"], 0)
        self.assertTrue(all("*" in x["masked"] and x["masked"][2:6] == "****" for x in r["findings"] if x["type_id"] == "birth"))


if __name__ == "__main__":
    unittest.main()
