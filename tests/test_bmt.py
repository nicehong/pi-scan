"""비교 시험(BMT) 시료 생성기의 정답이 맞는지 (D-140). 파일은 만들지 않고 값·위치만 확인."""
from __future__ import annotations

import os
import random
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools", "bmt"))
sys.path.insert(0, ROOT)

import make_bmt as mb  # noqa: E402
from pii.detectors import corp_checksum, frn_checksum, rrn_checksum  # noqa: E402


class AnswerKey(unittest.TestCase):
    def test_spans_point_at_values(self):
        for d in mb.make_docs(20261204, 2):
            for t, sp in d.lines:
                for kind, s, e, v in sp:
                    self.assertEqual(t[s:e], v, (d.title, kind))
                    self.assertIn(kind, mb.TYPE_NAME, kind)

    def test_trap_and_new_scheme_values(self):
        r = random.Random(1)
        for _ in range(200):
            c = mb._corp(r).replace("-", "")
            self.assertTrue(corp_checksum(c))
            self.assertFalse(rrn_checksum(c), "법인번호 함정은 주민번호 검증식에 맞지 않아야 함")
            n = mb._rrn_new(r).replace("-", "")
            self.assertIn(n[6], "34")
            self.assertGreaterEqual(n[:6], "201001")
            self.assertFalse(rrn_checksum(n), "새 체계 시료는 옛 검증식에 맞지 않아야 함")
            self.assertTrue(frn_checksum(mb._frn(r).replace("-", "")))

    def test_aux_types_are_not_counted_as_pii(self):
        docs = mb.make_docs(20261204, 1)
        trap = next(d for d in docs if d.title.startswith("법인 거래처"))
        self.assertTrue(trap.neg)
        self.assertEqual(set(trap.counts()), {"corp", "bizno"})
        self.assertFalse(set(trap.counts()) & {t for t, _ in mb.MAIN})


if __name__ == "__main__":
    unittest.main()
