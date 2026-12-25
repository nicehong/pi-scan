"""D-242(B-38): 전화·이메일·주소의 등급이, 이어진 '이름'의 근거보다 높아지지 않게.
'지난주 관련 자료는 …@…'의 '지난주'처럼 모양만 이름인 낱말 때문에 이메일이 '확실'이 되던 문제.

| 이름의 근거                    | 번호 바로 옆 | 떨어져 있음 |   (이메일 기준. 이름과 이어진 일반전화는 '가능성 높음'이 가장 높음)
| 표지('성명:'·성명 열)            | 확실        | 확실 |
| 직위·역할·호칭 + 흔한 이름       | 확실        | 확실 |
| 흔한 이름                       | 확실        | 가능성 높음 (같은 줄에 휴대전화가 있으면 확실) |
| 직위·역할·호칭만                | 가능성 높음  | 가능성 높음 |
| 이름 모양뿐                     | 가능성 높음  | 의심 |
값은 모두 합성 값."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pii.detectors as d  # noqa: E402
from pii.context import apply_record_rules, load_sensitive  # noqa: E402
from pii.detectors import Detector, common_name, near_name_ok, plain_word  # noqa: E402

E, T, M = "abcd12@example.kr", "044-202-1234", "010-2345-6789"
A = "주소 서울특별시 종로구 새문안로 12"
COMMON, SHAPE = "박서연", "김담비"           # 흔한 이름 / 이름 모양이지만 흔한 이름 목록에 없는 것


def grade(tid, text, near=None):
    got = [f for f in Detector().scan(text, near=near) if f.type_id == tid]
    return got[0].grade if got else None


def why(tid, text, near=None):
    return " / ".join(next(f for f in Detector().scan(text, near=near) if f.type_id == tid).evidence)


class OrdinaryWords(unittest.TestCase):
    """이름일 수 없는 일상 낱말은 이름으로 보지 않는다."""

    def test_words_do_not_raise(self):
        for t in (f"지난주 관련 자료는 {E} 로 보내십시오", f"마무리 자료는 {E}", f"이야기 담당 {E}", f"자료는 {E} 로 보내 주시기 바랍니다",
                  f"지난주 {E}", f"예금주 {E}"):
            self.assertEqual(grade("email", t), "suspect", t)
            self.assertIn("이메일만 있음", why("email", t), t)
        for t in (f"고양이 관련 문의 {T}", f"지하철 이용 안내 문의 {T}", f"문의사항은 {T}로 연락 주시기 바랍니다", f"고양이 {T}", f"지하철 {T}"):
            self.assertIsNone(grade("tel", t), t)
        for t in (f"마무리 공사 현장 {A}", f"지난주에 다녀온 곳은 {A}", f"신청서를 {A} 로 보내 주시기 바랍니다"):
            self.assertEqual(grade("address", t), "suspect", t)

    def test_lists_do_not_cross(self):
        """이름이 아닌 낱말 목록과 흔한 이름 목록이 부딪치지 않고, 목록의 낱말이 모두 제 몫을 한다."""
        for w in d._NOT_NAME:                               # '성명:' 뒤에서도 이름으로 보지 않으므로 실제 이름으로 쓰일 말이 섞이면 안 됨
            self.assertTrue(plain_word(w), w)
            self.assertNotIn(w[1:], d._COMMON_GIVEN, w)
        self.assertGreater(len(d._COMMON_GIVEN), 2000)
        for g in d._COMMON_GIVEN:
            self.assertTrue(len(g) == 2 and all(c in d.GIVEN_SYL for c in g), g)
        for w in d._COMMON_GIVEN_NOT:                       # 성 + 흔한 이름이지만 보통 낱말 — 목록에서 빼면 흔한 이름이 되는 것만
            self.assertTrue(w[0] in d._COMMON_SURNAMES and w[1:] in d._COMMON_GIVEN and near_name_ok(w), w)
            self.assertFalse(common_name(w), w)

    def test_words_that_can_be_names(self):
        """'고시원'·'현미경'처럼 실제 이름으로도 쓰일 말은 표지가 있으면 이름으로 보고, 표지가 없으면 '의심'까지만"""
        for w in ("고시원", "현미경", "부서진", "남성용"):
            self.assertEqual(grade("name", f"성명: {w}"), grade("name", f"성명: {COMMON}"), w)
            self.assertEqual(grade("email", f"성명: {w} / {E}"), "sure", w)
            self.assertEqual(grade("email", f"{w} {E}"), "suspect", w)
            self.assertEqual(grade("tel", f"{w} 관련 문의 {T}"), "suspect", w)

    def test_common_name(self):
        for v in (COMMON, "김민수", "한도윤", "남궁민수", "정은지"):
            self.assertTrue(common_name(v), v)
        for v in (SHAPE, "지난주", "조성은", "유동성", "하수인", "신상호", "박서", "서연"):
            self.assertFalse(common_name(v), v)


class SameLine(unittest.TestCase):
    def test_email(self):
        for name, title, want in (
                (COMMON, "", ("sure", "likely")), (COMMON, " 주무관", ("sure", "sure")),
                (SHAPE, "", ("likely", "suspect")), (SHAPE, " 주무관", ("likely", "likely"))):
            self.assertEqual(grade("email", f"{name}{title} {E}"), want[0], name + title)
            self.assertEqual(grade("email", f"{name}{title} 요청 자료 회신 {E}"), want[1], name + title)
        for name in (COMMON, SHAPE):
            self.assertEqual(grade("email", f"성명: {name} 요청 자료 회신 {E}"), "sure", name)

    def test_email_with_mobile(self):
        """흔한 이름과 휴대전화가 한 줄이면 회원 명부 같은 한 사람의 행"""
        self.assertEqual(grade("email", f"{COMMON} 요청 자료 회신 {M} {E}"), "sure")
        self.assertEqual(grade("email", f"{SHAPE} 요청 자료 회신 {M} {E}"), "likely")

    def test_contact_values_between(self):
        """'이름 / 전화 / 이메일' — 사이에 다른 연락처만 있으면 바로 옆으로 봄"""
        self.assertEqual(grade("email", f"{COMMON} / {T} / {E}"), "sure")
        self.assertEqual(grade("email", f"{SHAPE} / {T} / {E}"), "likely")

    def test_tel(self):
        for name in (COMMON, SHAPE):
            for t in (f"{name} {T}", f"{name}({T})", f"{T} {name}", f"{name} 총무과 {T}", f"{name} 주무관 요청 자료 회신 {T}", f"성명: {name} 회신 {T}"):
                self.assertEqual(grade("tel", t), "likely", t)
        self.assertEqual(grade("tel", f"{COMMON} 요청 자료 회신 {T}"), "likely")
        self.assertEqual(grade("tel", f"{SHAPE} 요청 자료 회신 {T}"), "suspect")     # 지우지 않고 '의심'으로 남김
        self.assertEqual(grade("tel", f"{SHAPE} 요청 자료 회신 {T} {M}"), "likely")

    def test_address(self):
        self.assertEqual(grade("address", f"{COMMON} 어제 이사한 {A}"), "likely")
        self.assertEqual(grade("address", f"{SHAPE} 어제 이사한 {A}"), "suspect")
        for t in (f"{SHAPE} {A}", f"{SHAPE} 주무관 요청 {A}", f"성명: {SHAPE} 요청 {A}"):
            self.assertEqual(grade("address", t), "likely", t)

    def test_reason_names_the_word(self):
        """어느 낱말을 이름으로 보았는지 가려서 적는다 — 원래 이름은 남기지 않음"""
        for t, want in ((f"{COMMON} {E}", "같은 줄에 이름 '박*연'(이메일과 이어짐)"),
                        (f"{COMMON} 요청 자료 회신 {E}", "같은 줄에 이름 '박*연'(이메일과 떨어져 있음)"),
                        (f"{SHAPE} 주무관 {E}", "같은 줄에 직위·호칭이 붙은 이름 '김*비'(이메일과 이어짐)"),
                        (f"{SHAPE} {E}", "이메일 바로 옆에 이름 모양 낱말 '김*비'"),
                        (f"{SHAPE} 요청 자료 회신 {E}", "같은 줄에 이름 모양 낱말 '김*비' — 직위·표지가 없고 이메일과 떨어져 있어")):
            got = why("email", t)
            self.assertIn(want, got, t)
            self.assertNotIn(COMMON, got)
            self.assertNotIn(SHAPE, got)


class LinesBefore(unittest.TestCase):
    """앞 줄의 이름 — 표가 한 줄씩 풀린 문서는 칸들을 이어 붙여 한 줄처럼 판단한다."""

    def check(self, near, common, shape):
        for name, want in ((COMMON, common), (SHAPE, shape)):
            lines = [x.replace("○", name) for x in near]
            self.assertEqual(grade("tel", T, lines), want, lines)
            self.assertEqual(grade("email", E, lines), want, lines)

    def test_cells(self):
        self.check(["○"], "likely", "likely")
        self.check(["○", "총무과"], "likely", "likely")                          # 소속만 사이에 있음
        self.check(["○ 주무관"], "likely", "likely")
        self.check(["○", "주무관", "회계"], "likely", "likely")                    # 바로 아래 칸이 직위
        self.check(["성명", "○", "회계", "7급"], "likely", "likely")               # 위 칸이 '성명'
        self.check(["044-202-9999", "○", "회계", "7급"], "likely", "likely")      # 앞 행이 전화번호로 끝나고 이 이름으로 새 행이 시작됨
        self.check(["연락처", "○", "회계", "7급"], "likely", "likely")             # 제목 행이 '연락처'로 끝남
        self.check(["○", M, "회계"], "likely", "likely")                         # 사이에 휴대전화 칸
        self.check(["제목", "○", "회계", "7급"], "likely", "suspect")              # 근거가 이름 모양뿐이고 떨어져 있음

    def test_number_not_at_head(self):
        """번호가 줄 앞머리에 있지 않으면 바로 옆이 아님"""
        self.assertEqual(grade("email", f"요청 자료 회신 {E}", [COMMON]), "likely")
        self.assertEqual(grade("email", f"요청 자료 회신 {E}", [SHAPE]), "suspect")
        self.assertEqual(grade("email", f"이메일: {E}", [SHAPE]), "likely")

    def test_reason_says_line_above(self):
        self.assertIn("앞 줄에 이름 '박*연'", why("tel", T, [COMMON]))
        self.assertIn("앞 줄에 이름 모양 낱말 '김*비'", why("tel", T, [SHAPE]))
        self.assertNotIn("같은 줄", why("address", A, ["제목", SHAPE, "회계", "7급"]))

    def test_birth_line(self):
        """값이 적힌 생년월일 줄 다음의 주소는 한 사람의 기록"""
        self.assertEqual(grade("address", A, ["생년월일 1985.03.15"]), "likely")
        self.assertEqual(grade("address", A, ["생년월일을 적습니다"]), "suspect")


class WeakPartner(unittest.TestCase):
    """그 번호인지부터 확실하지 않은 값은 옆 항목의 근거로 쓰지 않는다 — 날짜와 금액일 수 있음 (D-241)"""

    def test_date_and_amount(self):
        for tid, v in (("tel", T), ("email", E), ("address", A)):
            self.assertEqual(grade(tid, f"250315 3012341 {v}"), "suspect", tid)

    def test_sensitive_words(self):
        sens = load_sensitive()

        def tags(text, mark=""):
            fs = [f for f in Detector().scan(text) if f.type_id in ("rrn", "frn", "name")]
            self.assertTrue(fs, text)
            for f in fs:
                if f.type_id != "name":
                    f.group = mark                          # 검사기가 붙이는 묶음 이름 (loose13)
            return apply_record_rules(fs, text, "행", sens, True)["sensitive"]

        self.assertEqual(tags("250315 3012341 우울증 약제비", "As|"), [])          # 날짜와 금액일 수 있는 번호뿐인 줄
        self.assertEqual(tags("주민등록번호 250315-3012341 우울증"), ["건강"])
        self.assertEqual(tags("성명: 박서연 250315 3012341 우울증", "As|"), ["건강"])


class TableRow(unittest.TestCase):
    def row(self, heads, vals):
        cells, pos = [], 0
        for h, v in zip(heads, vals):
            cells.append((pos, pos + len(v), 1, 1, h))
            pos += len(v) + 1
        return {f.type_id: f.grade for f in Detector().scan("\t".join(vals), cells=cells) if f.type_id in ("tel", "email")}

    def test_department_in_name_column(self):
        """'담당자명' 칸에 적힌 부서 이름은 사람 이름이 아님"""
        self.assertEqual(self.row(["담당자명", "이메일"], ["고객지원팀", E]), {"email": "suspect"})
        self.assertEqual(self.row(["담당자명", "이메일"], [SHAPE, E]), {"email": "sure"})


if __name__ == "__main__":
    unittest.main()
