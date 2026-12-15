"""D-164·D-165: 외부 공개 시료(KDPII 와 표기 변형판)로 잰 뒤 고친 빈틈 — 값은 모두 합성 (docs/EXTERNAL_BENCHMARK.md)"""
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
    ("집 전화 0223456789로 주세요", "tel", True), ("자택 연락처 0312345678", "tel", True),     # 붙여 쓴 일반전화는 표지 필수
    ("주문 0223456789", "tel", False), ("관리번호 0312345678", "tel", False),
    # D-165 ④ 자기소개형 이름
    ("99-123456-78이고, 이름은 김재형이에요.", "name", True), ("제 이름이 박지훈입니다", "name", True),
    ("저는 김완수입니다.", "name", True), ("성함은 이서연입니다", "name", True), ("성명: 김재형", "name", True),
    ("저는 학생입니다", "name", False), ("저는 괜찮아요", "name", False), ("이름은 중요합니다", "name", False),
    ("이름은 미정이고", "name", False), ("예쁜 이름이구나 했지.", "name", False), ("나는 김치찌개야", "name", False),
    # D-165 ⑤ 띄어 쓴 차량번호
    ("혹시 앞에 세워진 12 보 3456가 네 차는 아니지", "vehicle", True), ("응, 34 주 5678.", "vehicle", True),
    ("101 호 1200만원", "vehicle", False), ("제 12 조 2026년", "vehicle", False),
    # D-165 ⑥ 한 글자씩 띄운 숫자
    ("연락처 0 1 0 2 3 4 5 6 7 8 9", "mobile", True), ("주민번호 9 0 0 1 0 1 - 1 2 3 4 5 6 8", "rrn", True),
    ("카드 5 4 0 9 2 6 1 8 3 7 4 5 1 0 2 4", "card", True),
    ("응답 5 4 3 5 4 4 5 3 2 1 5 4 3", "rrn", False), ("9 0 0 1 0 1 1 2 3 4 5 6 8", "rrn", False),
]


class ExternalLessons(unittest.TestCase):
    def test_cases(self):
        bad = [(t, tid, want) for t, tid, want in CASES
               if bool([f for f in D.scan(t) if f.type_id == tid]) != want]
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()


class SpacedPositions(unittest.TestCase):
    def test_span_maps_to_original(self):
        t = "주민번호 9 0 0 1 0 1 - 1 2 3 4 5 6 8 입니다"
        f = [x for x in D.scan(t) if x.type_id == "rrn"][0]
        self.assertEqual(t[f.start:f.end], "9 0 0 1 0 1 - 1 2 3 4 5 6 8")
        self.assertIn("글자 사이 빈칸을 붙여 읽음", f.evidence)


class CutoffDate(unittest.TestCase):
    """D-166: '○년 ○월 ○일 이전에 출생한 사람' 같은 기준 날짜는 생년월일이 아님(법령 전문 오탐 14 → 0)"""

    def test_cutoff(self):
        for t, want in (("1990년 12월 31일이전에 출생한 사람", False), ("1990년 12월 31일 이후 출생자부터", False),
                        ("자녀(2020년 12월 31일 현재의 태아", False), ("생년월일 1990.01.15", True),
                        ("생년월일 1990-01-15 기준으로 만 나이", True), ("1990.01.15 출생", True), ("홍길동(1990. 1. 15. 출생)", True)):
            self.assertEqual(bool([f for f in D.scan(t) if f.type_id == "birth"]), want, t)
