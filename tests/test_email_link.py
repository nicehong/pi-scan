"""D-188: 이메일은 특정인을 유추할 수 있을 때 개인정보 (사용자 원칙 2026-12-21 — '이메일 정보 하나만 있을 경우 개인정보로 보기 어렵지만,
다른 정보와 조합해서 특정인을 특정할 수 있으면 개인정보', 개인정보 보호법 제2조제1호 나목).
- 공유 역할 주소(info@·webmaster@·help_desk@ 등): 제외
- 주소에 이름이 드러남(hong.gildong@): '가능성 높음'
- 같은 줄의 이름: '확실' / 같은 행·기록의 휴대전화 등·바로 앞 줄의 이름·휴대전화: '가능성 높음'
- 혼자: '의심'(근거 '이메일만 있음')
값은 모두 합성 값."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii.detectors import Detector  # noqa: E402


def em(text, near=None):
    d = Detector()
    return [(f.grade, f.evidence[-1]) for f in d.scan(text, near=near) if f.type_id == "email"], dict(d.dropped)


class EmailLink(unittest.TestCase):
    def test_role_addresses_dropped(self):
        for t in ("info@nia.or.kr", "help_desk@nia.or.kr", "webmaster@test.co.kr", "noreply@example.com"):
            g, dr = em(t)
            self.assertEqual(g, [], t)
            self.assertTrue(any("공유 역할" in k for k in dr), t)

    def test_name_in_address(self):
        self.assertEqual(em("hong.gildong@korea.kr")[0][0][0], "likely")
        self.assertEqual(em("kim.data@test.kr")[0][0][0], "suspect")     # 'data' 는 이름이 아님

    def test_linked(self):
        self.assertEqual(em("홍길동 abc123@naver.com")[0][0][0], "sure")
        self.assertEqual(em("담당자 홍길동 주무관 (02-2345-6789, abc123@korea.kr)")[0][0][0], "sure")
        self.assertEqual(em("010-2345-6789 abc123@naver.com")[0][0][0], "likely")
        self.assertEqual(em("이메일: abc123@korea.kr", near=["담당자 홍길동"])[0][0][0], "likely")
        self.assertEqual(em("이메일: abc123@test.co.kr", near=["연락처: 010-2345-6789"])[0][0][0], "likely")

    def test_alone_is_suspect(self):
        g, _ = em("문의 abc123@korea.kr", near=["회의 결과 보고"])
        self.assertEqual(g[0][0], "suspect")
        self.assertIn("이메일만 있음", g[0][1])


if __name__ == "__main__":
    unittest.main()
