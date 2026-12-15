"""문장 속 이름 (D-61). 합성 이름·합성 문장만."""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii.detectors import Detector, sentence_names  # noqa: E402


def names(text):
    return [(text[s:e], g) for s, e, g, *_ in sentence_names(text)]


class SentenceNameTest(unittest.TestCase):
    def test_found(self):
        cases = {
            "정보화담당관실 최지훈 사무관이 발표했다.": [("최지훈", "suspect")],
            "담당 김철수가 처리합니다": [("김철수", "suspect")],
            "작성자: 정다은": [("정다은", "suspect")],          # 이름 끝 '은'은 조사로 떼지 않음
            "박민수님께서 오셨습니다": [("박민수", "suspect")],
            "홍길동 씨는 참석했다": [("홍길동", "suspect")],
            "남궁현우 과장님께": [("남궁현우", "suspect")],      # 두 글자 성
            "담당: 이영희 과장": [("이영희", "likely")],         # 앞 역할어 + 뒤 직위
        }
        for text, want in cases.items():
            self.assertEqual(names(text), want, text)

    def test_not_found(self):
        for text in ["작성 방법은 아래와 같습니다", "문의 사항이 있으면", "가장 대표적인 사례", "인사 팀장이 결정",
                     "담당 부서는", "문의하세요", "선생님께 드림", "정보원 과장이 보고", "신청인 씨는", "소비자님께",
                     "담당 차량을 확인", "가나다라홍길동 과장", "정보화담당관실 최지훈", "보고 홍길동",
                     "공정성 팀장이", "문화재 과장이"]:
            self.assertEqual(names(text), [], text)

    def test_grade_with_contact(self):
        f = [x for x in Detector().scan("회의 결과는 홍길동 주무관(010-2345-6789)에게 문의") if x.type_id == "name"]
        self.assertEqual([(x.masked, x.grade) for x in f], [("홍*동", "likely")])
        self.assertIn("같은 줄에 연락처", f[0].evidence)

    def test_off_when_name_disabled(self):
        f = Detector(enabled=["mobile"]).scan("홍길동 주무관(010-2345-6789)")
        self.assertEqual([x.type_id for x in f], ["mobile"])

    def test_marker_rule_unchanged(self):
        f = [x for x in Detector().scan("성명: 홍길동") if x.type_id == "name"]
        self.assertEqual([(x.masked, x.grade) for x in f], [("홍*동", "likely")])


class PlainWordTest(unittest.TestCase):
    """사용자 제보 오탐(D-70·D-71)이 다시 생기지 않게."""

    def test_reported_words_not_names(self):
        d = Detector()
        for t in ["이름이나 소속을 PPTX에서", "성명 추천", "이름 한다", "성명: 위임인", "성명: 동기화", "성명: 승인",
                  "성명: 반려", "성명: 정보에", "성명: 진행중", "이름 모양", "성명 표지"]:
            self.assertEqual([f.masked for f in d.scan(t) if f.type_id == "name"], [], t)
        for w in ["추진내용", "동기화", "반려", "승인"]:
            self.assertEqual([f.masked for f in d.scan(w, near=["담당자"])], [], w)
        # D-72: 이나·이며·길이·기반·조회수·반부패·오행의·위하여·지명한·사람이·기상청 — 모든 규칙에서
        for w in ["이나", "이며", "이면", "길이", "기반", "심사", "조회", "조회수", "반부패", "오행의", "주민번호",
                  "위하여", "인하여", "지명한", "송달한", "사람이", "당시의", "하여금", "기상청", "권한을"]:
            for t in ("성명: {}", "이름 {} 확인", "{} 팀장이 말했다", "담당 {} 주무관"):
                self.assertEqual([f.masked for f in d.scan(t.format(w)) if f.type_id == "name"], [], t.format(w))
            self.assertEqual([f.masked for f in d.scan(w, near=["담당자"])], [], w)
            row = "x\t" + w
            self.assertEqual([f.masked for f in d.scan(row, lambda p: "성명", [(0, 1, "번호"), (2, len(row), "성명")])
                              if f.type_id == "name"], [], w)

    def test_object_name_column(self):
        d = Detector()
        row = "1\t김철수"
        cells = [(0, 1, "번호"), (2, len(row), "파일 이름")]
        self.assertEqual([f.masked for f in d.scan(row, lambda p: "파일 이름", cells) if f.type_id == "name"], [])
        cells = [(0, 1, "번호"), (2, len(row), "성명")]
        self.assertEqual([f.masked for f in d.scan(row, lambda p: "성명", cells) if f.type_id == "name"], ["김*수"])

    def test_real_names_kept(self):
        d = Detector()
        for t, want in [("성명: 우하늘", "우*늘"), ("성명: 가은별", "가*별"), ("성명: 김새봄", "김*봄"), ("성명: 한결", "한*"),
                        ("성명: 홍길동", "홍*동"), ("성명 홍길동", "홍*동"), ("성명: 이하은", "이*은"), ("성명: 김대중", "김*중"),
                        ("성명: 남궁민수", "남**수"), ("성명: 이순", "이*"), ("신청인: 박은중", "박*중")]:
            self.assertEqual([f.masked for f in d.scan(t) if f.type_id == "name"], [want], t)
        self.assertEqual([f.masked for f in d.scan("홍길동", near=["담당자"])], ["홍*동"])


class UserReport20261201Test(unittest.TestCase):
    """사용자 제보 (2026-12-01 검사 중): 범위·설명·소재지 이름 오탐, 010-0000-0000 휴대전화 오탐 (D-80)."""

    def setUp(self):
        self.d = Detector()

    def types(self, t):
        return [(f.type_id, f.masked) for f in self.d.scan(t)]

    def test_words_after_colon_marker(self):
        for t in ["※ 사이트 담당자 : 범위 · 일정 확정, IP 예외 · 계정 등 사전 조치", "담당자 : 설명", "성명 : 설명",
                  "담당자 : 소재지 확인", "이름: 소재지", "신청인 : 소재지", "담당자: 가산세 납부"]:
            self.assertEqual([x for x in self.types(t) if x[0] == "name"], [], t)

    def test_names_after_colon_still_found(self):
        for t, m in [("담당자 : 홍길동", "홍*동"), ("성명: 김민", "김*"), ("신청인 : 정지원", "정*원"), ("담당자 : 이서연", "이*연")]:
            self.assertIn(("name", m), self.types(t), t)

    def test_mobile_unassigned_ranges(self):
        # 010 은 010-ABYY-YYYY (A=2～9) 에서만 부여 (전기통신번호관리세칙 제20조제4항제1호)
        for t in ["연락처 010-0000-0000", "010-1234-5678", "휴대전화 01012345678", "+82-10-1234-5678"]:
            self.assertEqual([x for x in self.types(t) if x[0] == "mobile"], [], t)
        for t in ["연락처 010-2000-0000", "010-9999-1234", "+82-10-2345-6789"]:
            self.assertEqual([x[0] for x in self.types(t)], ["mobile"], t)


class TelVsAccountTest(unittest.TestCase):
    """사용자 제보 (2026-12-01): 043-931-5499 를 계좌번호로 검출 — 전화번호 모양이면 전화번호 (D-87)."""

    def setUp(self):
        self.d = Detector()

    def types(self, t):
        return [x.type_id for x in self.d.scan(t)]

    def test_tel_shape_is_not_account(self):
        for t in ["계좌 043-931-5499", "국민은행 043-931-5499", "환불 계좌 02-523-4567", "입금 031-2345-5678"]:
            self.assertNotIn("account", self.types(t), t)                 # 전화 모양은 계좌가 아님 (전화 자체는 D-180 이름 규칙)
            self.assertEqual(self.types("홍길동 " + t), ["tel"], t)

    def test_real_accounts_still_found(self):
        for t in ["계좌 110-123-456789", "국민은행 123456-01-234567", "농협 302-1234-5678-91"]:
            self.assertEqual(self.types(t), ["account"], t)

    def test_bizno_with_context_is_not_account(self):
        self.assertEqual(self.types("사업자등록번호 123-45-67891 계좌 입금"), [])   # 검증번호 맞는 사업자등록번호 (D-89)
        self.assertEqual(self.types("입금 계좌 123-45-67891"), ["account"])          # '사업자' 문맥이 없으면 계좌 그대로

    def test_vehicle_class_code(self):
        self.assertEqual(self.types("차량 00가1234"), [])            # 차종 분류기호 01~99 (D-89)
        self.assertEqual(self.types("차량 12가3456"), ["vehicle"])

    def test_exchange_first_digit(self):
        self.assertEqual(self.types("전화 043-031-5499"), [])          # 국번 첫 자리 0 → 전화번호 아님
        self.assertEqual(self.types("전화 02-123-4567"), [])           # 국번 첫 자리 1 → 특수번호(112·119 등)와 겹쳐 쓰지 않음
        self.assertEqual(self.types("자택 전화 02-523-4567"), ["tel"])


class CardBrandTest(unittest.TestCase):
    """신용카드: Luhn 에 더해 카드 종류별 앞자리(IIN)·자리 수가 맞아야 함 (사용자 지시 2026-12-01, D-88)."""

    def setUp(self):
        self.d = Detector()

    def test_brands(self):
        from pii.detectors import card_brand
        for n, b in [("5409123456789011", "마스터카드"), ("4123456789012349", "비자(VISA)"), ("378282246310005", "아메리칸 익스프레스"),
                     ("3569123456789012", "JCB"), ("6212345678901232", "은련(UnionPay)"), ("9410123456789010", "국내 전용"),
                     ("2221001234567896", "마스터카드")]:
            self.assertEqual(card_brand(n), b, n)
            self.assertEqual([x.type_id for x in self.d.scan("카드 " + n)], ["card"], n)

    def test_luhn_only_is_not_card(self):
        for n in ["1234-5678-9012-3452", "8123-4567-8901-2340", "7012-3456-7890-1232", "3712-3456-7890-1234"]:   # 마지막: 37 인데 16자리
            self.assertNotIn("card", [x.type_id for x in self.d.scan("카드 " + n)], n)


class PassportTest(unittest.TestCase):
    """여권번호 형식 (사용자 제안 2026-12-01, D-90)."""

    def setUp(self):
        self.d = Detector()

    def kinds(self, t):
        return [(x.type_id, x.grade) for x in self.d.scan(t)]

    def test_formats(self):
        self.assertEqual(self.kinds("여권번호 M12345678"), [("passport", "likely")])
        self.assertEqual(self.kinds("M12345678"), [("passport", "suspect")])
        self.assertEqual(self.kinds("여권번호 M123A4567"), [("passport", "likely")])     # 2021.12~ 새 형식
        self.assertEqual(self.kinds("여권번호 JR1234567"), [("passport", "likely")])     # 옛 형식
        self.assertEqual(self.kinds("여권 A12345678"), [("passport", "likely")])

    def test_generic_shapes_need_passport_context(self):
        self.assertEqual(self.kinds("모델 AB1234567"), [])
        self.assertEqual(self.kinds("주문 A12345678"), [])
        self.assertEqual(self.kinds("m12345678"), [])                                # 소문자는 보지 않음


if __name__ == "__main__":
    unittest.main()
