"""D-132 검토 반영 (D-133). 합성 값만.
① 비밀번호 표지어 앞에 글자가 붙은 꼴('초기비밀번호'·'DB_PASSWORD')을 다시 찾음
② 숫자와 글자 사이를 띄운 차량번호('12 가 3456')는 '차량' 문맥이 있으면 찾음
③ 문맥 키워드 캐시가 키워드 개수가 아니라 목록 자체로 구분"""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii.detectors import Ctx, Detector  # noqa: E402
from pii.settings import ALL_TYPES  # noqa: E402


def kinds(text):
    return [(f.type_id, f.grade) for f in Detector(enabled=ALL_TYPES).scan(text)]


class PasswordPrefix(unittest.TestCase):
    def test_prefixed_keywords_found(self):
        for text in ["초기비밀번호: Qw!9zx72k", "관리자비밀번호=Tmp4821!a", "임시패스워드: Zx81!qwe",
                     "DB_PASSWORD=Secr3tKey9", "db.password=Secr3tKey9", "db_pwd=Zx81!qwe", "DB_PW=Zx81!qwe",
                     "admin_passwd: Qw!9zx72k"]:
            self.assertEqual(kinds(text), [("password", "likely")], text)

    def test_code_values_still_ignored(self):
        # 다른 개발자가 막은 오탐(D-132)은 값 거르기로 그대로 막힘
        for text in ["reset_password = false # 1", "mypwd = /app/v1", "pwd = /usr/local/bin1", "DB_PASSWORD=null",
                     "password: https://example.com/reset1", "비밀번호: 해당없음"]:
            self.assertEqual(kinds(text), [], text)

    def test_short_keywords_need_boundary(self):
        # 짧은 'pwd'·'PW'는 영문·숫자 낱말 가운데이면 표지어가 아님 ('SPW', 'cwpwd' 등)
        for text in ["SPW: Qw!9zx72k", "xpwd=Qw!9zx72k"]:
            self.assertEqual(kinds(text), [], text)


class VehicleSpaced(unittest.TestCase):
    def test_spaced_with_context(self):
        self.assertEqual(kinds("홍길동 차량 12 가 3456")[-1], ("vehicle", "likely"))      # 이름과 이어짐 (D-191)
        self.assertEqual(kinds("홍길동 차량번호: 123 가 4567")[-1], ("vehicle", "likely"))
        self.assertEqual(kinds("차량 12 가 3456"), [("vehicle", "suspect")])              # 차량번호만 있음

    def test_spaced_without_context(self):
        # D-165: 문맥 없는 띄어 쓴 꼴도 '의심'으로 남김(대화·녹취 글에 흔함, 법령·BMT·공개 저장소 약 7천만 자에서 이 모양 0건)
        self.assertEqual(kinds("목록 12 가 3456"), [("vehicle", "suspect")])
        self.assertEqual(kinds("101 호 1200만원"), [])        # 호실·금액 거름은 그대로

    def test_attached_unchanged(self):
        self.assertEqual(kinds("홍길동 차량 123가 4567")[-1], ("vehicle", "likely"))
        self.assertEqual(kinds("123가4567"), [("vehicle", "suspect")])


class KeywordCache(unittest.TestCase):
    def test_same_type_same_length_different_lists(self):
        pairs = {}
        text = "연락 다라 0000"
        ctx = Ctx(text, lambda p: "", {}, "", pairs)
        s = text.index("0000")
        self.assertIsNone(ctx.keyword("tel", ("가나",), s, s + 4))
        self.assertEqual(ctx.keyword("tel", ("다라",), s, s + 4), "문맥 키워드 '다라'")


if __name__ == "__main__":
    unittest.main()
