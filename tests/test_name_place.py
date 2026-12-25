"""이름이 놓인 자리 (D-252, 외부 검토 ④·⑤).
① '이동은'·'방향은'처럼 '낱말 + 조사'로도 읽히는 세 글자 — 문장이 이어지면 낱말, 직위·표지·부서가 붙거나 번호 앞에 홀로 있으면 이름
② 이름 아래에 여러 줄로 적은 연락처 묶음('담당자: …' / '소속: …' / '전화: …' / '이메일: …')과 편지 맺음말('박서연 드림')
③ 국어사전에 낱말로 실린 이름('지정석'·'채점자'), 목록에 없던 이름('다올'·'로운')
④ 글자를 띄어 쓴 표지('성    명', '생 년 월 일')
⑤ 주민등록번호 바로 옆의 이름
⑥ 전화번호 앞에 오는 지명·기관 줄임말·시설·용도 낱말('경남도'·'권익위'·'문의시'·'구로동')
값은 모두 이 파일에서 만드는 합성 값."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pii.detectors as d  # noqa: E402
from pii.detectors import Detector, common_name, frn_checksum, has_common_name, known_name, rrn_checksum  # noqa: E402
from pii.scanner import scan_file  # noqa: E402
from pii.settings import defaults  # noqa: E402

E, T, T2, M = "abcd12@example.kr", "044-202-1234", "044-205-7391", "010-2345-6789"
NAME = "박서연"
ADDR = "세종특별자치시 한누리대로 2130"


def person(first12, check=rrn_checksum):
    """검증번호가 맞는 13자리 (앞 6자리, 뒤 7자리)"""
    v = next(first12 + c for c in "0123456789" if check(first12 + c))
    return v[:6], v[6:]


def grade(tid, text, near=None):
    got = [f for f in Detector().scan(text, near=near) if f.type_id == tid]
    return got[0].grade if got else None


def why(tid, text):
    return " / ".join(next(f for f in Detector().scan(text) if f.type_id == tid).evidence)


def kinds(text, name="a.txt"):
    """파일로 검사한 결과 [(항목, 등급)] — 앞줄 문맥까지 실제와 같게"""
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, name)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        r = scan_file(p, dict(defaults(), reuse_unchanged=False))
    return [(f["type_id"], f["grade"]) for f in r["findings"]]


def of(tid, text, name="a.txt"):
    return [g for t, g in kinds(text, name) if t == tid]


class WordWithParticle(unittest.TestCase):
    """'이동은'은 사람 이름일 수도, '이동 + 은'일 수도 있다. 공개 글 2,368만 자에서는 이런 꼴 867번이 모두 낱말이었다."""

    WORDS = ("이동은", "방향은", "고민은", "현상은", "지진은", "손상은", "전선은", "임상은", "진동은", "양상은", "유동은", "차선은", "유선은", "신상은",
             "배선은", "구민은", "지병은", "공동은", "성향이", "배송이", "고향이")

    def test_sentence_is_a_word(self):
        for w in self.WORDS:
            for t in (f"관련 {w} {E} 로 보내 주세요.", f"관련 {w} {E}로 회신 바랍니다", f"{w} 메일로 받습니다. {E}", f"{w} 버스로 합니다. 문의 {E}"):
                self.assertEqual(grade("email", t), "suspect", t)
                self.assertIsNone(grade("name", t), t)
            for t in (f"관련 {w} {T} 로 문의 바랍니다.", f"관련 {w} ({T})로 문의 바랍니다", f"차량 {w} {T}에서 안내합니다", f"{w} 버스로 합니다. 문의 {T}",
                      f"담당 {w} 버스로 합니다. {T}"):
                self.assertIsNone(grade("tel", t), t)
                self.assertIsNone(grade("name", t), t)
            for t in (f"차량 {w} {M}로 연락 바랍니다", f"담당 {w} 다음과 같습니다", f"담당자 {w} 따로 알립니다", f"문의 {w} 아래와 같다"):
                self.assertIsNone(grade("name", t), t)

    def test_name_place_is_a_name(self):
        for w in self.WORDS:
            for t in (f"{w} 주무관 {T}", f"{w} 총무과 {T}", f"{w}님 {T}", f"담당 {w} {T}", f"담당자 {w}({T})", f"팀장 {w} {T}", f"총무과 {w} {T}",
                      f"세종시청 {w} {T}", f"성명: {w} {T}", f"{w} {T}", f"{w}({T})", f"{T} {w}", f"{NAME}, {w} {T}", f"{w} 전화 {T}"):
                self.assertEqual(grade("tel", t), "likely", t)
            for t in (f"성명: {w}", f"성명 {w}", f"담당자: {w}", f"{w} 과장", f"작성자 {w} 주무관", f"{w} {M}"):
                self.assertIsNotNone(grade("name", t), t)
            if w[:2] not in d.SENT_STOP:                      # '담당 공동은' — 전부터 '낱말 + 조사'로 버리던 흔한 낱말 (D-61)
                for t in (f"담당 {w}", f"담당 {w} 외 2명", f"담당 {w} 재무과", f"담당 {w}, {NAME}"):
                    self.assertIsNotNone(grade("name", t), t)
            self.assertEqual(grade("email", f"{w} 주무관 {E}"), "sure", w)
            self.assertEqual(grade("email", f"성명: {w} / {E}"), "sure", w)

    def test_unclear_place_is_suspect(self):
        """앞에 보통 낱말이 있고 뒤에는 번호만 있으면 어느 쪽인지 알 수 없음 — 지우지 않고 '의심'"""
        for w in self.WORDS:
            self.assertEqual(grade("tel", f"관련 {w} {T}"), "suspect", w)
            self.assertEqual(grade("email", f"관련 {w} {E}"), "suspect", w)

    def test_person_word_then_number(self):
        """직위 목록에 없는 말이라도 사람을 가리키는 말 바로 뒤가 번호이면 이름일 수 있음 — 지우지 않음. 문장이 이어지면 낱말"""
        for w in ("이동은", "방향은", "고민은", "배송이"):
            for who in ("매니저", "실무관", "팀원", "파트장", "부지점장", "책임", "학생", "상담원", "담당"):
                self.assertEqual(grade("tel", f"{w} {who} {T}"), "suspect", (w, who))
                self.assertEqual(grade("tel", f"{T} {w} {who}"), "likely", (w, who))        # 번호 바로 옆
            self.assertEqual(grade("tel", f"{w} 담당자 {T}"), "likely", w)
            self.assertEqual(grade("tel", f"차량 {w} 담당자 {T}"), "suspect", w)
            for t in (f"{w} 담당자에게 문의 바랍니다 {T}", f"차량 {w} 담당자 {T}로 문의", f"{w} 직원 안내에 따릅니다. {T}", f"{w} 회원 전용 {T}", f"{w} 신청 {T}"):
                self.assertIsNone(grade("tel", t), t)
            self.assertIsNone(grade("tel", T + "로 문의", near=[f"차량 {w} 담당자"]), w)

    def test_contact_word_is_not_a_department(self):
        """'연락처'는 '처'로 끝나지만 부서가 아니라 칸 이름 — '전화번호'와 같게 봄"""
        for lab in ("전화번호", "연락처", "연락처:", "직통"):
            self.assertIn("이어짐", why("tel", f"{NAME} {lab} {T}"), lab)
            self.assertEqual(grade("email", f"{NAME} {lab} {E}"), "sure", lab)
            self.assertEqual(grade("tel", f"이동은 {lab} {T}"), "likely", lab)
        self.assertEqual(grade("email", f"{NAME} 접수처 {E}"), "likely")

    def test_names_read_as_names(self):
        """읽어 보고 이름으로 둔 것 — 앞 두 글자가 낱말('이영'·'박정')이어도 문장 안에서 이름"""
        for n in ("박정은", "이영은", "최정은", "한성은", "서정은", "오순이", "이승은", "김다은", "유지은"):
            self.assertTrue(common_name(n), n)
            self.assertEqual(grade("email", f"관련 {n} {E}"), "sure", n)
        for w in self.WORDS:
            self.assertTrue(known_name(w) and not common_name(w), w)

    def test_roster_line(self):
        """명단의 행인지 볼 때 (loose13) — 문장이면 이름이 적힌 줄로 보지 않음"""
        for t in ("이동은 박서연과 함께", "총무과 이동은", "이동은\t총무과", "이동은님"):
            self.assertTrue(has_common_name(t), t)
        for t in ("차량 이동은 버스로 합니다", "진행 방향은 아래와 같다"):
            self.assertFalse(has_common_name(t), t)

    def test_line_above(self):
        """앞 줄이 문장이면 그 줄의 '이동은'을 이름으로 보지 않음"""
        for w in ("이동은", "방향은", "고민은"):
            self.assertIsNone(grade("tel", T, near=[f"담당 {w} 버스로 합니다"]), w)
            self.assertEqual(grade("tel", T, near=[f"{w} 주무관"]), "likely", w)


class ContactBlock(unittest.TestCase):
    """이름 한 줄 아래에 소속·전화·이메일을 줄마다 적은 것"""

    def test_block(self):
        for text in (f"담당자: {NAME}\n소속: 총무과\n전화: {T}\n이메일: {E}\n",
                     f"담당자: {NAME}\n전화: {T}\n이메일: {E}\n",
                     f"담당자 {NAME}\n부서 총무과\n전화 {T}\n메일 {E}\n",
                     f"팀장 {NAME}\n{T}\n{E}\n",
                     f"{NAME} 주무관\n총무과\nTel: {T}\nEmail: {E}\n",
                     f"{NAME} 드림\n총무과 주무관\nT. {T}\nE. {E}\n",
                     f"{NAME} 드림\n{ADDR}\n총무과\nT. {T} / E. {E}\n",
                     f"보호자: {NAME}\n주소: {ADDR}\n연락처: {T}\n이메일: {E}\n",
                     f"민원인: {NAME}\n주소: {ADDR}\n전화: {T}\n이메일: {E}\n",
                     f"신고자: {NAME}\n전화: {T}\n이메일: {E}\n",
                     f"받는 분: {NAME}\n전화번호: {T}\n이메일: {E}\n",
                     f"담당자: 김담비\n소속: 총무과\n직위: 주무관\n전화: {T}\n팩스: {T2}\n이메일: {E}\n"):          # 목록에 없는 이름이어도 표지가 있음
            got = kinds(text)
            for tid in ("tel", "email"):
                self.assertEqual([g in ("likely", "sure") for t, g in got if t == tid], [True], f"{text!r} {got}")

    def test_sign_off(self):
        for w in ("드림", "올림", "배상", "씀"):
            for text in (f"{NAME} {w}\n{E}\n", f"총무과 {NAME} {w}\n{E}\n", f"{NAME}  {w}\n총무과\n이메일: {E}\n"):
                self.assertIn(of("email", text), (["likely"], ["sure"]), text)
            self.assertEqual(grade("name", f"{NAME} {w}"), "suspect", w)
            self.assertIn(f"맺음말 '{w}'", why("name", f"{NAME} {w}"))

    def test_not_a_sign_off(self):
        for t in ("임직원 일동 드림", "안내해 드림", "배송해 드림", "제보자 드림", "기고자 올림", "조금만 올림", "손해 배상 청구", "공지문 올림", "담당자 드림",
                  "이동해 드림", "소수점 올림", "정산해 드림"):
            self.assertIsNone(grade("name", t), t)
            self.assertEqual(kinds(f"{t}\n{E}\n"), [("email", "suspect")], t)
            self.assertEqual(kinds(f"{t}\n{T}\n"), [], t)
        self.assertIsNone(grade("name", f"{NAME} 배상 청구"))

    def test_not_that_person(self):
        """묶음의 주인이 사람이 아니거나, 사이에 다른 곳의 이름이 있거나, 앞 사람의 번호가 이미 나온 것"""
        for text in (f"담당자: 총무과\n소속: 세종시청\n전화: {T}\n이메일: {E}\n",
                     f"대표자: {NAME}\n소재지: {ADDR}\n전화: {T}\n이메일: {E}\n",                          # 업체 정보 (안 A)
                     f"담당자: {NAME}\n접수처: 시청 민원실\n전화: {T}\n이메일: {E}\n",
                     f"팀장 {NAME}\n붙임 1\n전화: {T}\n이메일: {E}\n",
                     f"민원인: {NAME}\n처리부서: 총무과\n전화: {T}\n이메일: {E}\n",
                     f"담당자: {NAME}\n소속: 총무과\n문의전화: {T}\n대표 이메일: {E}\n",
                     f"강사 {NAME}\n장소: 시청 대강당\n전화: {T}\n이메일: {E}\n"):
            got = kinds(text)
            self.assertEqual([g for t, g in got if t in ("tel", "email")], ["suspect"], f"{text!r} {got}")
        for told in (f"{NAME} 주무관에게 자료를 요청하였고 회신을 받지 못하였음", f"{NAME} 과장이 회의에 참석하였다."):               # 이름이 든 줄이 문장
            self.assertEqual(kinds(f"{told}\n총무과\n전화: {T}\n이메일: {E}\n"), [("name", "suspect"), ("email", "suspect")], told)
            self.assertEqual(of("email", f"{told}\n총무과\n이메일: {E}\n"), ["suspect"], told)
        for ask in (f"문의는 {NAME} 주무관에게 하시기 바랍니다.", f"담당 {NAME} 주무관에게 연락해 주세요."):                            # 문의할 사람을 알리는 문장
            self.assertEqual([g != "suspect" for t, g in kinds(f"{ask}\n총무과\n전화: {T}\n이메일: {E}\n") if t != "name"], [True, True], ask)
        text = f"담당자: {NAME}\n전화: {T}\n이메일: {E}\n재무과\n전화: {T2}\n이메일: ef34@example.kr\n"           # 다음 기록에는 이름이 없음
        got = kinds(text)
        self.assertEqual([g for t, g in got if t == "tel"], ["likely"], got)
        self.assertEqual(sorted(g for t, g in got if t == "email")[-1], "suspect", got)


class TwoSyllableWords(unittest.TestCase):
    """두 글자 이름('허준')은 직위·역할어 옆에서만 찾는데, 목록에 없는 두 글자 낱말도 이름으로 보이던 것 — '배송 문의 02-…' """

    def test_word(self):
        for w in ("배송", "예매", "도매", "소매", "지금", "제가", "추경", "설문", "부천", "전주"):
            for t in (f"{w} 문의 {T}", f"{w} 담당 {T}", f"{w} 신청자 {T}", f"{w} 담당자: {T}", f"담당자 {w} {T}" if w not in ("부천", "전주") else f"{w} {T}"):
                self.assertIsNone(grade("tel", t), t)

    def test_name(self):
        for n in ("허준", "이설", "최영"):
            self.assertEqual(grade("tel", f"{n} 과장 {T}"), "likely", n)
            self.assertEqual(grade("tel", f"성명: {n} {T}"), "likely", n)
        self.assertEqual(grade("tel", f"문경 과장 {T}"), "likely")             # 도시 이름과 같아도 직위가 붙으면 이름
        self.assertEqual(grade("name", "성명: 문경"), "likely")


class PrivateWords(unittest.TestCase):
    """'제 전화'·'내 번호'는 낱말 첫머리에서만 — '국제 전화'·'안내 번호'는 사적인 전화가 아님"""

    def test_inside_a_word(self):
        for w in ("국제 전화", "안내 번호", "국내 번호", "과제 번호", "실제 전화", "어제 전화", "사내 번호", "고객센터 안내 번호", "문의 및 안내 번호"):
            for t in (f"{w} {T}", f"{w}: {T}", f"{w}는 {T}"):
                self.assertIsNone(grade("tel", t), t)

    def test_own_number(self):
        for w in ("제 전화", "제 번호는", "내 번호", "(제 전화)", "저희 집", "연락처(내 번호)"):
            self.assertEqual(grade("tel", f"{w} {T}"), "likely", w)


class DictionaryWords(unittest.TestCase):
    """국어사전에 낱말로 실린 말이 '흔한 성 + 목록의 이름'과 같은 것 — 표지·직위가 붙어야 이름"""

    WORDS = ("문학인", "주제문", "우익수", "백일홍", "공화정", "남성복", "지정석", "공동선", "지진아", "조종석", "민항기", "하한선", "지지선", "채점자", "지용성",
             "정지선", "진동수", "배수진", "장기수", "유복자", "이하선", "신선미", "고정선", "원상태", "조영제",                     # 사전의 낱말
             "안정후", "지정후", "조정후", "정지후", "방학중", "유학중", "노동권", "우승권", "문학성", "전용석",                     # 낱말 + 꼬리
             "우기철", "신임자", "천장재", "백지화", "공정수")

    def test_word(self):
        for w in self.WORDS:
            self.assertIn(w, d._WORD_NAMES)
            for t in (f"{w} {T}", f"{w}({T})", f"{w} 전화 {T}"):
                self.assertNotIn(grade("tel", t), ("likely", "sure"), t)
            self.assertEqual(grade("email", f"{w} {E}"), "suspect", w)
            self.assertEqual(grade("email", f"{w} 관련 자료는 {E} 로 보내 주세요."), "suspect", w)
            for t in (f"{w} 관련 문의 {T}", f"{w} 매장 {T}", f"이번 {w} 안내 {T}"):
                self.assertIsNone(grade("tel", t), t)
                self.assertIsNone(grade("name", t), t)

    def test_name(self):
        for w in self.WORDS:
            for t in (f"성명: {w}", f"담당자: {w}", f"담당 {w} 과장"):
                self.assertEqual(grade("name", t), "likely", t)
            for t in (f"성명: {w} {T}", f"{w} 과장 {T}"):
                self.assertEqual(grade("tel", t), "likely", t)
            self.assertEqual(grade("name", f"{w} {M}"), "suspect", w)

    def test_describing_words(self):
        """'조용한 곳'·'안일한 대응' — 꾸미는 말"""
        for w in ("조용한", "안일한", "진지한", "나태한", "유창한", "이로운"):
            for t in (f"{w} 곳 문의 {T}", f"{w} 태도 {T}"):
                self.assertIsNone(grade("tel", t), t)
                self.assertIsNone(grade("name", t), t)

    def test_label_words(self):
        """'노선명'·'공동명' — 칸 이름이라 번호 옆에 있어도 이름이 아니지만, '성명:' 뒤와 직위 앞에서는 이름"""
        for w in ("노선명", "공동명"):
            for t in (f"성명: {w}", f"담당자: {w}", f"담당자 {w} 주무관 ({T})"):
                self.assertEqual(grade("name", t), "likely", t)
            for t in (f"{w} {M}", f"{w} {T}", f"{w}: 1번 {T}"):
                self.assertIsNone(grade("name", t), t)
                self.assertIsNone(grade("tel", t), t)


class NewNames(unittest.TestCase):
    """요즘 이름 — 외부 검토에서 두 목록 어디에도 없다고 짚은 것"""

    GIVEN = ("로운", "라온", "로이", "루이", "재이", "온유", "로아", "리아", "루아", "채이", "소이", "유이", "노아", "리오", "리우", "로하", "유건", "무진",
             "다올", "마루", "새론", "모세", "엘라", "로빈")

    def test_names(self):
        for g in self.GIVEN:
            for n in ("김" + g, "박" + g):
                self.assertTrue(common_name(n), n)
                self.assertEqual(grade("name", f"성명: {n}"), "likely", n)
                self.assertEqual(grade("email", f"{n} 원아 보호자 연락처 {E}"), "likely", n)

    def test_words(self):
        for w in ("이로운", "주소이", "이유이", "공유건", "정리아", "현재이"):
            self.assertFalse(common_name(w), w)
            self.assertNotEqual(grade("tel", f"{w} 관련 안내 {T}"), "likely", w)


class SpacedLabels(unittest.TestCase):
    """칸 너비를 맞추려고 글자를 띄어 쓴 표지는 붙여 쓴 표지와 결과가 같다"""

    CASES = (("성명", NAME), ("이름", NAME), ("성함", NAME), ("담당자", NAME), ("신청인", NAME), ("보호자", NAME), ("예금주", NAME), ("수령인", NAME),
             ("고객명", NAME), ("생년월일", "1985. 3. 15."), ("생년월일", "850315"), ("주소", "한누리대로 2130"), ("계좌번호", "110-234-567890"),
             ("여권번호", "m123a4567"), ("비밀번호", "abcd1234!"), ("학번", "2024123456"), ("자택전화", T))

    def test_same_as_joined(self):
        for lab, val in self.CASES:
            for gap in (" ", "  ", "    "):
                for sep in (" : ", ": ", "  "):
                    a = f"{lab}{sep}{val}"
                    b = f"{gap.join(lab)}{sep}{val}"
                    fa = [(f.type_id, f.grade, a[f.start: f.end], f.evidence) for f in Detector().scan(a)]
                    fb = [(f.type_id, f.grade, b[f.start: f.end], f.evidence) for f in Detector().scan(b)]
                    self.assertEqual(fa, fb, b)                  # 값의 위치도 원래 글에서 그대로
                    if sep == " : ":
                        self.assertTrue(fa, a)

    def test_record_lines(self):
        """줄마다 적은 기록 — 앞 줄의 띄어 쓴 표지로도 이어짐"""
        self.assertEqual(kinds(f"성    명 : {NAME}\n소    속 : 총무과\n전    화 : {T}\n이 메 일 : {E}\n"),
                         kinds(f"성명 : {NAME}\n소속 : 총무과\n전화 : {T}\n이메일 : {E}\n"))

    def test_several_in_a_line(self):
        self.assertEqual(d.join_labels("성 명   생 년 월 일   주 소"), " 성명      생년월일    주소")
        self.assertEqual(d.join_labels("성 명 박 서 연"), " 성명 박 서 연")
        for t in ("성 명   생 년 월 일   주 소", "연 락 처 : 1", "주 민 등 록 번 호"):
            self.assertEqual(len(d.join_labels(t)), len(t), t)

    def test_not_a_label(self):
        """띄어쓰기가 우연히 표지처럼 보이는 것은 그대로"""
        for t in ("신청 인원이 많음", "구성 명세서", "이 름다운 곳", "주 소득원", "성 명예회장", "전 화물차", "보호 자격", "이 이름은", "각 성 명칭", "담당 자료",
                  "고객 명단", "한 주 소식", "성\n명", "가 성 명나라"):
            self.assertEqual(d.join_labels(t), t)
        for t in (f"신청 인원이 {T}", "신청 인원이 많음", "구성 명세서", "신청 인박스에"):
            self.assertIsNone(grade("name", t), t)

    def test_column_titles(self):
        for lab in ("성 명", "성    명", "이 름", "성 함", "담 당 자", "신 청 인", "성\n명", " 이 름 "):
            text = f'번호,"{lab}",부서\n1,{NAME},총무과\n2,한도윤,재무과\n'
            self.assertEqual(kinds(text, "a.csv"), [("name", "likely")] * 2, lab)
        a, b = person("850315" + "107254")
        for lab in ("주민등록번호", "주 민 등 록 번 호", "주 민 번 호"):
            self.assertEqual(kinds(f"순번,{lab}\n1,{a}{b}\n", "a.csv"), [("rrn", "sure")], lab)
        for lab in ("구성 명세", "신청 인원", "보호 자재"):                              # 표지가 아닌 열
            self.assertEqual(kinds(f"번호,{lab}\n1,{NAME}\n2,한도윤\n", "a.csv"), [], lab)

    def test_title_above_columns(self):
        """첫 줄이 표 제목이고 둘째 줄이 띄어 쓴 열 제목"""
        for title in ("2026년 참석자 명단", "참 석 자 명 단"):
            for cols in ("성명,소속,연락처", "성 명,소 속,연 락 처", "성    명,소    속,연  락  처"):
                text = f"{title},,\n{cols}\n{NAME},총무과,{T}\n한도윤,재무과,{T2}\n"
                self.assertEqual(kinds(text, "a.csv"), [("name", "likely"), ("tel", "likely")] * 2, f"{title} {cols}")

    def test_example_table(self):
        """예시 표의 열 제목이 띄어 쓴 것이어도 그 표는 예시"""
        for cols in ("성명 전화 주소", "성 명   전 화   주 소"):
            text = f"〈 작성 예시 〉\n{cols}\n{NAME} {M} 세종특별자치시 한누리대로 2130\n"
            self.assertEqual(kinds(text), [], cols)

    def test_cells_given_directly(self):
        """칸을 바로 넘길 때도 열 제목의 빈칸을 가리지 않음"""
        for lab in ("이 름", "성  함"):
            got = Detector().scan(NAME, cells=[(0, 3, "", lab)])
            self.assertEqual([(f.type_id, f.grade) for f in got], [("name", "likely")], lab)


class NameBesideNumber(unittest.TestCase):
    """주민등록번호·외국인등록번호 바로 옆에 적은 이름 — 휴대전화 옆 이름과 같게 '의심'으로"""

    def test_beside(self):
        a, b = person("850315" + "107254")
        fa, fb = person("850315" + "507254", frn_checksum)
        for t in (f"{NAME} {a}-{b}", f"{NAME}({a}-{b})", f"{a}-{b} {NAME}", f"{NAME} 주민등록번호 {a}-{b}", f"{NAME}, {fa}-{fb}", f"{NAME} {a}{b}",
                  f"{NAME} 외국인등록번호 {fa}-{fb}"):
            self.assertEqual(grade("name", t), "suspect", t)
            self.assertIn("등록번호 바로 옆", why("name", t))
        self.assertEqual(kinds(f"{NAME} {a}{b}\n")[0], ("name", "suspect"))

    def test_not_a_name(self):
        a, b = person("850315" + "107254")
        for t in (f"주민등록번호 {a}-{b}", f"총무과 {a}-{b}", f"접수번호 {a}-{b}", f"차량 이동은 {a}-{b}로 조회", f"본인 {a}-{b}"):
            self.assertIsNone(grade("name", t), t)
        self.assertEqual(grade("name", f"김담비 {a}-{b}"), "suspect")
        self.assertIsNone(grade("name", f"김담비 {a}{b}"))              # 표지도 붙임표도 없는 13자리 옆에서는 흔한 이름만


class WordBeforeNumber(unittest.TestCase):
    """글자만 보면 이름 모양이지만 사람이 아닌 말이 전화번호 앞에 있을 때 (확인하다 찾음)"""

    def test_not_a_name(self):
        for w in ("경남도", "전남도", "권익위", "공정위", "우주청", "문의시", "우천시", "우리시", "서대문", "남대문", "신림선", "안양천", "사무동", "조선소",
                  "상담용", "시의원", "소식지", "예매가"):
            for t in (f"{w} {T}", f"{w} 문의 {T}", f"{w} : {T}", f"{w}({T})"):
                self.assertIsNone(grade("tel", t), t)
        for w in ("강남", "서초", "정문", "원무"):                           # 두 글자 지역·부서
            for t in (f"{w} 문의 {T}", f"{w} 담당 {T}"):
                self.assertIsNone(grade("tel", t), t)
        for w in ("동방건설", "서문의원", "선우정보", "황보정비", "동방화재"):              # 두 글자 성 + 보통 낱말
            self.assertIsNone(grade("tel", f"{w} {T}"), w)
        for w in ("서문상가", "신정상가", "한남상가"):                         # '신정상' + 조사 '가'가 아님 — 받침 뒤에는 '이'
            self.assertIsNone(grade("tel", f"{w} {T}"), w)
        for w in ("박서연과", "박서연은", "김민수가", "김민수와", "박서연님", "박서연씨"):
            self.assertEqual(grade("tel", f"{w} {T}"), "likely", w)

    def test_unclear(self):
        """사람 이름이기도 하거나 목록에 없는 말은 '의심'까지"""
        for w in ("구로동", "상도동", "길음동", "전문지", "표준지", "국정원", "전용선", "인재원"):
            self.assertEqual(grade("tel", f"{w} {T}"), "suspect", w)

    def test_school_and_office(self):
        """학교·관서를 줄인 말 — '강원대 교수 033-…'·'제주청 과장'에서 사람 이름으로 나오던 것"""
        for w in ("강원대", "제주대", "조선대", "한성대", "이화여", "제주청", "강원청", "안양서", "구로서", "연천중", "강릉중"):
            for t in (f"{w} {T}", f"{w} 교수 {T}", f"{w} 과장 {T}", f"담당 {w} {T}", f"{w} 교수가 발표하였다", f"{w} 산학협력단 {T}"):
                self.assertEqual(kinds(t), [], t)
        for w in ("목동중", "명동초", "강진서", "서영대"):                       # 어느 쪽인지 알 수 없음 — '의심'까지
            self.assertEqual(grade("tel", f"{w} {T}"), "suspect", w)
        for w in ("강진서", "서영대", "김종대", "박현중", "이민서"):              # 직위나 표지가 붙으면 이름
            self.assertEqual(kinds(f"{w} 주무관 {T}"), [("name", "likely"), ("tel", "likely")], w)
        for w in ("조선대", "한성대", "강진서", "서영대"):
            self.assertEqual(grade("name", f"성명: {w}"), "likely", w)
        for w in ("김종대", "박현중", "이민서", "이현서", "백현서", "한기원"):      # '이현동'·'백현동'의 관서로 읽지 않음
            self.assertEqual(grade("tel", f"{w} {T}"), "likely", w)
        for w in ("강서안과", "이지안과", "서울안과"):                          # '강서안' + 조사 '과'가 아님
            self.assertEqual(kinds(f"{w} {T}"), [], w)

    def test_name(self):
        for w in ("홍길동", "김일동", "이영갑", "최종균", "정진갑", "이상용", "이재응", "선우민정", "남궁서연", "황보승준"):
            self.assertEqual(grade("tel", f"{w} {T}"), "likely", w)
        for w in ("국정원", "전용선", "인재원", "이영갑"):
            self.assertEqual(grade("name", f"성명: {w}"), "likely", w)
            self.assertEqual(grade("tel", f"{w} 주무관 {T}"), "likely", w)

    def test_place_column(self):
        """'동명'·'지역' 열의 말은 이름이 아니고, 무엇을 적은 열인지 알 수 없으면 '의심'"""
        rows = "".join(f"{w},02-2620-31{i}4\n" for i, w in enumerate(("구로동", "상도동", "길음동", "이수현")))
        for head in ("동명", "동", "행정동", "읍·면·동", "지역", "지역명", "노선명", "지점"):
            self.assertEqual(of("tel", f"{head},전화번호\n{rows}", "a.csv"), [], head)
        self.assertEqual(of("tel", f"구분,전화번호\n{rows}", "a.csv"), ["suspect"] * 3 + ["likely"])
        self.assertEqual(of("tel", f"성명,전화번호\n{rows}", "a.csv"), ["likely"] * 4)

    def test_place_in_an_address(self):
        for t in (f"구로구 구로동 {T}", f"구로동 주민센터 {T}", f"구로동 행정복지센터 담당 {T}"):
            self.assertIsNone(grade("tel", t), t)


if __name__ == "__main__":
    unittest.main()
