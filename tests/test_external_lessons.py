"""D-164: 외부 공개 시료(KDPII 와 표기 변형판)로 잰 뒤 고친 빈틈 — 값은 모두 합성 (docs/EXTERNAL_BENCHMARK.md)"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pii.detectors import Detector  # noqa: E402

D = Detector()
CASES = [  # (문장, 항목, 찾아야 하면 True)
    ("월급은 110234-56-789012 국민로 보내주시겠어요", "account", True),      # 짧은 은행명이 값 뒤
    ("토스뱅킹 1000-1234-5678 안 그래도", "account", True),
    ("회비는 351 1234 5678 91 농협으로 매월", "account", True),            # 띄어 쓴 묶음 + 은행명 뒤
    ("케이뱅크 110234567890로 설정", "account", True),                      # 붙여 쓴 숫자 + 은행명 앞
    ("새마을 9002.1234.5678.9로 해주세요", "account", True),               # 점 구분
    ("110 234 567890 신한은행 저번에", "account", True),
    ("파일 500KB 1234567890 전송", "account", False), ("용량 1234567890 KB", "account", False),
    ("우리 부서 과제 1234567890건", "account", False), ("관리 110 234 567890", "account", False),
    ("주민번호 900101.1234568입니다", "rrn", True),                         # 점 구분은 표지 필수
    ("측정값 900101.1234568 mm", "rrn", False), ("난 900101.1234568인데", "rrn", False),
    ("운전면허 울산 13.19.381726.51", "driver", True), ("면허번호 13.19.381726.51", "driver", True),
    ("값 13.19.381726.51", "driver", False),
    ("전화 0223456789로 주세요", "tel", True), ("연락처 0312345678", "tel", True),     # 붙여 쓴 일반전화는 표지 필수
    ("주문 0223456789", "tel", False), ("관리번호 0312345678", "tel", False),
]


class ExternalLessons(unittest.TestCase):
    def test_cases(self):
        bad = [(t, tid, want) for t, tid, want in CASES
               if bool([f for f in D.scan(t) if f.type_id == tid]) != want]
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
