"""D-242(B-38): 전화·이메일·주소의 등급이, 이어진 '이름'의 근거보다 높아지지 않게.
'지난주 관련 자료는 …@…'의 '지난주'처럼 모양만 이름인 낱말 때문에 이메일이 '확실'이 되던 문제.

| 이름의 근거                    | 번호 바로 옆 | 떨어져 있음 |   (이메일 기준. 이름과 이어진 일반전화는 '가능성 높음'이 가장 높음)
| 표지('성명:'·성명 열)            | 확실        | 확실 |
| 직위·역할·호칭 + 흔한 이름       | 확실        | 확실 |
| 흔한 이름                       | 확실        | 가능성 높음 (같은 줄에 휴대전화가 있으면 확실) |
| 직위·역할·호칭만                | 가능성 높음  | 가능성 높음 |
| 이름 모양뿐                     | 가능성 높음  | 의심 |

D-246(B-60·B-37): 이름 글자 목록에 없는 글자가 든 이름('형준'·'병국'·'하늘')과, 앞 두 글자가 보통 낱말인 이름('이상원'·'이미나')을 놓치던 문제.
D-245(B-65): '주시길'·'하시지'·'여기서'·'전화해'도 이름이 아님. 값은 모두 합성 값."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pii.detectors as d  # noqa: E402
from pii.context import apply_record_rules, load_sensitive  # noqa: E402
from pii.detectors import Detector, common_name, is_korean_name, listed_name, near_name_ok, plain_word  # noqa: E402
from pii.scanner import scan_file  # noqa: E402
from pii.settings import defaults  # noqa: E402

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
                  f"지난주 {E}", f"예금주 {E}", f"자료는 {E} 로 보내주시길 바랍니다", f"{E} 로 보내 주시길 바랍니다", f"여기서 내려받아 {E} 로 회신",
                  f"궁금하면 전화해 주시고 {E}", f"그렇게 하시지 않으면 {E}"):
            self.assertEqual(grade("email", t), "suspect", t)
            self.assertIn("이메일만 있음", why("email", t), t)
        for t in (f"고양이 관련 문의 {T}", f"지하철 이용 안내 문의 {T}", f"문의사항은 {T}로 연락 주시기 바랍니다", f"고양이 {T}", f"지하철 {T}",
                  f"문의해 주시길 {T}", f"여기서 신청 {T}", f"미리 전화해 주세요 {T}", f"노숙자 지원 {T}", f"현지인 안내 {T}"):
            self.assertIsNone(grade("tel", t), t)
        for t in (f"마무리 공사 현장 {A}", f"지난주에 다녀온 곳은 {A}", f"신청서를 {A} 로 보내 주시기 바랍니다"):
            self.assertEqual(grade("address", t), "suspect", t)

    def test_words_in_a_name_place(self):
        """이름 자리에 이름 대신 적은 말 — '보호자: 조모', '담당자: 공석', '예금주: 구청', '성명' 열의 '상동' (D-245)"""
        words = ("조모", "이모", "장남", "사위", "지인", "공석", "공백", "부재", "상동", "변경후", "구청", "노인정", "국문명", "한국인")
        for w in words:
            for k in ("보호자", "담당자", "예금주", "성명", "신청인"):
                self.assertIsNone(grade("name", f"{k}: {w}"), f"{k}: {w}")
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "a.csv")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("성명,비고\n" + "\n".join(f"{w},-" for w in words + ("박서연",)) + "\n")
            r = scan_file(p, dict(defaults(), reuse_unchanged=False))
        self.assertEqual([x["masked"] for x in r["findings"] if x["type_id"] == "name"], ["박*연"])
        self.assertEqual(grade("name", "보호자: 이모세"), "likely")

    def test_lists_do_not_cross(self):
        """이름이 아닌 낱말 목록과 흔한 이름 목록이 부딪치지 않고, 목록의 낱말이 모두 제 몫을 한다."""
        words = d._load_words("given_names_ko.txt")
        self.assertEqual(len(words), len(set(words)))
        self.assertGreater(len(d._COMMON_GIVEN), 4000)
        for g in d._COMMON_GIVEN:
            self.assertTrue(len(g) == 2 and all("가" <= c <= "힣" for c in g), g)
        for w in d._NOT_NAME:                               # 이름일 수 없는 일상 낱말
            self.assertTrue(plain_word(w), w)
            self.assertFalse(near_name_ok(w), w)
            # 흔한 성 + 이름 목록의 이름과 같은 말은 '~'를 붙여 '성명:' 뒤에서는 이름으로 둔다 ('공석중'은 빈자리 표시).
            # 덜 흔한 이름과 같거나('구소유'·'전용석') 성이 드문 말('국정원')은 읽어 보고 정한다 (D-252)
            alike = len(w) == 3 and w[0] in d._COMMON_SURNAMES and w[1:] in d._COMMON_GIVEN and w != "공석중"
            marked = w in d._WORD_NAMES | d._LABEL_ONLY
            self.assertTrue(marked if alike else w not in d._WORD_NAMES or w[1:] in d._LESS_GIVEN | d._COMMON_GIVEN, w)
            self.assertEqual(is_korean_name(w), marked, w)
        self.assertFalse(d._WORD_NAMES & d._LABEL_ONLY)
        elsewhere = d._ADJ_STOP | d._DONG_NAMES | d._CITY_NAMES
        for w in d._COMMON_GIVEN_NOT:                       # 성 + 목록의 이름이지만 보통 낱말 — 여기서 빼면 목록의 이름이 되는 것만
            self.assertTrue(w[0] in d._COMMON_SURNAMES and w not in elsewhere and not d._known_word(w), w)
            self.assertTrue(w[1:] in d._COMMON_GIVEN or w[1:] in d._LESS_GIVEN and w[:2] not in d._NAME_HEADS, w)
            self.assertFalse(listed_name(w) or common_name(w), w)
        for w in d._NAME_ANYWAY:                            # 앞 두 글자가 보통 낱말이지만 읽어 보고 이름으로 둔 것
            self.assertTrue(common_name(w) and is_korean_name(w), w)
        for w in d._LABEL_NAMES:                            # '성명:' 바로 뒤에서만 이름
            self.assertTrue(is_korean_name(w) and not near_name_ok(w) and not d.name_shaped(w), w)

    def test_less_common_names(self):
        """덜 흔한 이름은 근거를 더하는 데만 쓴다 — 새 글자를 이름으로 보게 하지 않고, 앞 두 글자가 보통 낱말이면(유명+인) 근거로 쓰지 않는다"""
        for w in ("given_names_more_ko.txt", "name_heads_ko.txt"):
            words = d._load_words(w)
            self.assertEqual(len(words), len(set(words)), w)
        self.assertGreater(len(d._LESS_GIVEN), 3000)
        self.assertFalse(d._LESS_GIVEN & d._COMMON_GIVEN)
        for g in d._LESS_GIVEN:
            self.assertTrue(len(g) == 2 and g[0] in d.GIVEN_SYL and g[1] in d.GIVEN_SYL, g)
        for w in d._load_words("name_heads_ko.txt"):
            self.assertTrue(len(w) == 2 and w[0] in d._COMMON_SURNAMES and w not in d.COMMON2 and w not in d.LAW_WORDS, w)
        for n in ("김경은", "박강호", "최경혜", "남궁경은"):
            self.assertTrue(common_name(n), n)
            for t in (f"{n} 원아. 자세한 내용은 {T}", f"{n} 원아. 자세한 내용은 {E}"):
                self.assertEqual([f.grade for f in Detector().scan(t) if f.type_id in ("tel", "email")], ["likely"], t)
        for w in ("유명인", "우주인", "안경은", "배경은", "신경은", "전기인", "한명은", "송나라", "손재주", "이경우"):
            self.assertFalse(common_name(w), w)
            self.assertNotEqual(grade("email", f"{w} 관련 자료는 메일로 받습니다. {E}"), "likely", w)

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


class MissedNames(unittest.TestCase):
    """D-246: 이름 글자 목록에 없는 글자가 든 이름과, 앞 두 글자가 보통 낱말인 이름"""

    RARE = ("김형준", "이성구", "박병국", "최제훈", "정하늘", "강은별", "조가을", "윤인표", "장일환", "임영만", "한판석", "남궁형")      # 뒤 한 개는 두 글자 성
    WORDY = ("이상원", "이미나", "정원일", "최종식", "이용식", "안정란", "정한별", "이동건", "이상일", "이유나")       # 이상+원, 이미+나 …

    def test_every_place(self):
        for n in self.RARE[:-1] + self.WORDY:
            for t in (f"성명: {n} {T}", f"담당 {n} {T}", f"{n} 주무관 {T}", f"담당자 {n}({T})"):
                self.assertEqual(grade("tel", t), "likely", t)
            for t in (f"성명: {n}", f"담당 {n}", f"문의는 {n} 주무관에게", f"작성 {n} 과장"):
                self.assertIsNotNone(grade("name", t), t)
            self.assertEqual(grade("email", f"{n} {E}"), "sure", n)

    def test_words_stay_words(self):
        """새로 넣은 이름이 성과 붙어 보통 낱말이 되는 것 — 옆의 업무 전화를 개인정보로 만들지 않는다."""
        for w in ("유성구", "이정표", "이동형", "정보국", "홍보국", "공연실", "지정일", "주관식", "정상화", "이동식", "이용권", "정보화",
                  "전용기", "공동관", "이상도", "주차장", "신청서", "안전국"):
            self.assertIsNone(grade("tel", f"{w} 안내 {T}"), w)
            self.assertIsNone(grade("name", f"{w} 010-5274-3618"), w)

    def test_department_words(self):
        """'양정국'·'전형실'은 부서 이름, '정국'·'형국'이 이름 목록에 있어도 '담당: 양정국'은 이름이 아님"""
        for w in ("양정국", "공연국", "노인국", "전형실", "우정관"):
            for t in (f"담당: {w}", f"문의: {w} {T}", f"{w} {T}"):
                self.assertIsNone(grade("name", t), t)
                self.assertIsNone(grade("tel", t), t)

    def test_clear_place_only(self):
        """앞 두 글자가 보통 낱말인 것은 '성명:' 뒤·'성명' 열·'담당 … 과장'처럼 자리가 분명할 때만 이름"""
        for w in ("정상화", "이동식", "이동권", "정정자", "이용원"):
            self.assertEqual(grade("name", f"성명: {w}"), "likely", w)
            self.assertEqual(grade("name", f"담당 {w} 과장"), "likely", w)
            self.assertIsNone(grade("name", f"{w} 관련 회의"), w)
        for w in ("이동한", "이수한", "이상은", "조성하"):      # 문장에서는 늘 낱말 — '이동한 거리'
            self.assertEqual(grade("name", f"성명: {w}"), "likely", w)
            self.assertIsNone(grade("name", f"{w} 과장 회의"), w)

    def test_if_phrase(self):
        """'이상일 경우'·'이상일 때'는 이름 '이상일'이 아님"""
        for t in (f"30도 이상일 경우 {T}", f"이상일 때 {T}", f"이상일 가능성 {T}"):
            self.assertNotEqual(grade("tel", t), "likely", t)
            self.assertIsNone(grade("name", t), t)
        self.assertEqual(grade("tel", f"이상일 과장 {T}"), "likely")

    def test_rank_not_in_the_list(self):
        """'김영일 수석'의 '수석'은 '이상일 수도'의 '수'가 아님 — 직위 목록에 없는 직위 앞에서도 번호를 놓치지 않는다"""
        for t in (f"김영일 수석 {T}", f"박상일 수사관 {T}", f"정태일 수의사 {T}", f"이동건 계장 {T}", f"이하나 지점장 {T}", f"최종인 수석({T})",
                  f"김영일 경우회 {T}"):
            self.assertEqual(grade("tel", t), "likely", t)
        for t in (f"30명 이상일 수도 있으니 문의 {T}", f"3명 이상일 수 있음 {T}", f"인사 이동건 담당 {T}"):
            self.assertIsNone(grade("tel", t), t)

    def test_word_reading(self):
        """'그 이유나 증거'·'정지나 취소'는 낱말, '이유나 주무관'·'이유나 044-…'는 이름"""
        for t in (f"그 이유나 증거는 {T}", f"영업 정지나 취소 문의 {T}", f"시설의 유지나 보수 {T}", f"정관철 정리 {T}", f"정치범 수용 {T}",
                  f"인사 이동건 문의 {T}", f"공원 조성건 협의 {T}", f"조성일 확인 {T}"):
            self.assertIsNone(grade("tel", t), t)
        for t in (f"이유나 주무관 {T}", f"담당 이유나 {T}", f"이유나 {T}", f"이유나 전화 {T}", f"정지나님 {T}", f"이동건 총무과 {T}",
                  f"이동건 / {T}", f"총무과 이동건 {T}", f"이하나 과장 {T}"):
            self.assertEqual(grade("tel", t), "likely", t)

    def test_name_ending_like_particle(self):
        """조사처럼 끝나는 이름(김영만·박가을·유지은)과 낱말+조사(목록은·공간이)"""
        for n in ("김영만", "박가을", "유지은", "정보은"):
            self.assertIsNotNone(grade("name", f"담당 {n}"), n)
        for w in ("목록은", "공간이", "정보는", "방법은"):
            self.assertIsNone(grade("name", f"담당 {w}"), w)

    def test_verb_form_hae(self):
        """'문의해'·'방문해'는 문의+해 — 안내문의 대표 전화를 개인정보로 만들지 않는다. '장은해'·'성명: 이동해'는 이름"""
        for w in ("문의해", "방문해", "신청해", "지원해", "주문해", "전달해", "이용해", "조정해", "지정해"):
            self.assertIsNone(grade("tel", f"{w} 주시기 바랍니다 {T}"), w)
            self.assertIsNone(grade("name", f"담당 {w}"), w)
        for n in ("김동해", "장은해", "한지해", "박윤해"):
            self.assertEqual(grade("tel", f"{n} 주무관 {T}"), "likely", n)
        self.assertEqual(grade("name", "성명: 이동해"), "likely")

    def test_verb_form_hae_by_label(self):
        """'성명:' 바로 뒤의 '이수해'·'정서해'는 이름, '성명: 기재해 주십시오'는 안내문"""
        for t in ("성명: 이수해", "신청인: 정서해", "성명: 이수해 주소: 서울", f"성명 이수해 {M}"):
            self.assertEqual(grade("name", t), "likely", t)
        for t in ("성명: 기재해 주십시오", "성명: 기재해 주시기 바랍니다", "과정을 이수해 드립니다", f"과정을 이수해 {T}"):
            self.assertIsNone(grade("name", t), t)

    def test_word_that_is_also_a_name(self):
        """'주문수'·'방정식'은 낱말이지만 사람 이름이기도 함 — 표지·직위가 붙었을 때 이름, 번호가 바로 이어질 뿐이면 '의심'"""
        self.assertGreater(len(d._WORD_NAMES), 50)
        for w in ("주문수", "방정식", "노숙자", "공지용"):
            for t in (f"성명: {w}", f"담당자: {w}", f"담당 {w} 과장", f"이름은 {w}입니다", f"성명 {w} {M}"):
                self.assertEqual(grade("name", t), "likely", t)
            self.assertEqual(grade("tel", f"{w} 과장 {T}"), "likely", w)
            for t in (f"{w} {T}", f"{w}({T})"):                              # 번호가 바로 이어질 뿐이면 어느 쪽인지 알 수 없음 (D-252)
                self.assertEqual(grade("tel", t), "suspect", t)
            self.assertEqual(grade("name", f"{w} {M}"), "suspect")
            for t in (f"{w} 지원 안내 {T}", f"이번 달 {w} 정리 {T}", f"{w} 10개, 문의 {T}", f"{w} 전화 상담 {T}"):
                self.assertIsNone(grade("name", t), t)
                self.assertIsNone(grade("tel", t), t)
        self.assertIsNone(grade("name", "주문수, 방문수, 채용수"))               # 항목 이름을 늘어놓은 것
        self.assertEqual(sum(f.type_id == "name" for f in Detector().scan("김형준, 방정식, 박서연")), 3)

    def test_unlisted_name_after_particle(self):
        """이름 목록에 없고 '인·한·라·해'로 끝나는 이름 — 꾸밈을 받는 말이 이어질 때만 꾸미는 말로 본다"""
        for n in ("이채인", "정솔라", "김시한", "박도해"):
            self.assertFalse(listed_name(n), n)
            for t in (f"이름은 {n} 입니다", f"이름은 {n}", f"이름이 {n} 전화 {T}", f"성함은 {n}, 부서는 총무과", f"이름이 {n} 과장", f"이름이 {n} 씨"):
                self.assertEqual(grade("name", t), "likely", t)
        for t in ("이름이 유명한 곳", "이름이 이상한 파일", "이름은 유명한 카페"):
            self.assertIsNone(grade("name", t), t)

    def test_words_after_particle(self):
        """'이름이 유명한 곳'·'이름이 하나인 경우'는 꾸미는 말 — '이름은 김재형이에요'는 이름"""
        for w in ("이상한", "유명한", "유일한", "현명한", "고상한", "하나인", "하나라", "공란인", "정상화", "이동한"):
            for k in ("이름이", "이름은"):
                self.assertIsNone(grade("name", f"{k} {w} 경우"), f"{k} {w}")
        for t in ("이름은 이상일입니다", "제 이름은 박가을이고", "이름은 김요한입니다", "이름이 박해인이고"):
            self.assertEqual(grade("name", t), "likely", t)

    def test_header_unknown_row(self):
        """열 제목이 없는 행의 칸 — 이름이면 사람의 행, 보통 낱말이면 아님"""
        self.assertTrue(d._row_person("김형준\t서울"))
        for w in ("정상화", "이정표", "이상한", "유성구"):
            self.assertFalse(d._row_person(f"{w}\t서울"), w)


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
