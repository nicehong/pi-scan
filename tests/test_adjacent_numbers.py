"""D-173: 붙임표 번호가 나란히 있는 줄(휴대전화 뒤 카드번호 등)에서 진짜 값을 놓치지 않음.
0.5.34~0.5.38 퇴행 — 섞인 구분자 카드 정규식(D-163)이 '…-1181 4570-0533-1886'·'6451-2498 5409-8534'처럼
앞 번호 끝과 뒤 번호 앞을 이어 잡아, 떨어지거나(Luhn) 가짜 카드로 통과해 진짜 휴대전화·카드를 가렸다(BMT 5판 대용량 엑셀).
값은 모두 합성 값."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii.detectors import Detector  # noqa: E402


def kinds(text):
    return sorted(f.type_id for f in Detector().scan(text))


class AdjacentNumbers(unittest.TestCase):
    def test_mobile_then_card(self):
        for row in ("권유진 010-8148-1181 4570-0533-1886-2662",          # 앞 후보가 Luhn 에서 떨어지던 경우
                    "안서현 010-6451-2498 5409-8534-6160-1245",           # 이어 붙인 가짜 카드가 둘을 가리던 경우
                    "2024052822673053\t정다은\t010-5628-3740\t5409-1849-7153-4720\t부산광역시 해운대구 해운대로 83\t8804156625283"):
            k = kinds(row)
            self.assertIn("mobile", k, row)
            self.assertIn("card", k, row)

    def test_mixed_separator_card_still_found(self):
        self.assertIn("card", kinds("카드 5409-1234 5678-9011"))       # D-163 섞인 구분자
        self.assertIn("card", kinds("4570 0533 1886 2662"))

    def test_long_hyphen_code_not_split_into_card(self):
        self.assertNotIn("card", kinds("1234-4570-0533-1886-2662"))
        self.assertNotIn("card", kinds("4570-0533-1886-2662-1234"))


if __name__ == "__main__":
    unittest.main()
