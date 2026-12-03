"""업무 문서 모양 시료 측정 (D-134). 합성 값만.
- 기준(tests/realdoc_baseline.json)보다 항목별 오탐·누락이 늘면 실패 — 규칙을 고칠 때 다른 항목이 나빠지는 것을 막는다.
- 측정으로 찾은 기존 결함 재현: 정식 도 이름 주소, 겹친 표지어 뒤 이름."""
from __future__ import annotations

import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools", "realdoc"))

from pii.detectors import Detector  # noqa: E402
from pii.settings import ALL_TYPES  # noqa: E402


def kinds(text):
    return [f.type_id for f in Detector(enabled=ALL_TYPES).scan(text)]


class FoundByRealdoc(unittest.TestCase):
    def test_full_province_names(self):
        # '전라남도·경상북도·충청북도' 등 정식 이름은 거름 조건(줄임말 '전남·경북')에 걸리지 않아 아예 검사하지 않았음
        for t in ["주소: 전라남도 나주시 빛가람로 123", "주소: 경상북도 김천시 혁신로 45", "주소: 충청북도 진천군 덕산읍 대하로 12",
                  "주소: 전라북도 전주시 덕진구 기린대로 418", "주소: 경상남도 진주시 충의로 19", "주소: 충청남도 아산시 번영로 7"]:
            self.assertIn("address", kinds(t), t)

    def test_stacked_markers(self):
        # '신청인 성명: 이름' — 앞 표지어('신청인')가 '성명'을 이름 자리로 먹어 뒤 '성명:'을 못 봄
        for t in ["신청인 성명: 박서연", "보호자 성명: 한도윤", "예금주 성명 : 최지훈", "담당자 이름: 정다은"]:
            self.assertEqual(kinds(t), ["name"], t)

    def test_marker_alone_unchanged(self):
        self.assertEqual(kinds("성명: 박서연"), ["name"])
        self.assertEqual(kinds("신청인 박서연"), ["name"])
        self.assertEqual(kinds("신청인 성명"), [])


class Baseline(unittest.TestCase):
    def test_not_worse_than_baseline(self):
        import eval as realdoc
        r = realdoc.summary(realdoc.evaluate())
        with open(os.path.join(ROOT, "tests", "realdoc_baseline.json"), encoding="utf-8") as fh:
            base = json.load(fh)
        for kind in ("fp", "fn"):
            for t, n in r[kind].items():
                self.assertLessEqual(n, base[kind].get(t, 0), f"{kind} {t}: {n} > 기준 {base[kind].get(t, 0)}")


if __name__ == "__main__":
    unittest.main()
