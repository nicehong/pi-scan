"""민감정보 낱말이 다른 말의 일부이거나 그 사람 이야기가 아니면 표시하지 않음 (D-224, 사용자 제보 2026-12-24). 값은 모두 합성."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii import settings as cfg  # noqa: E402
from pii.context import load_sensitive, sensitive_categories  # noqa: E402
from pii.scanner import scan_file  # noqa: E402

SENS = load_sensitive()


def cats(text):
    return [c for c, _ in sensitive_categories(text, SENS)]


def scan(*lines):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "a.txt")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        return scan_file(p, cfg.normalize(cfg.defaults()))


class PartOfOtherWord(unittest.TestCase):
    def test_not_marked(self):
        for t in ("시민안전과 담당자", "안전과장", "지역 발전과 협력", "이전과 같이", "종전과 같음", "전과 같이 처리", "도전과제", "전과정 평가", "전과목 이수",
                  "학교회계 담당", "학교회의실", "외교회의", "교회직렬", "작성당시 주소", "구입당시 가격", "박탈당한 사람", "이탈당한", "편입원서 제출", "신입원생", "투입원가",
                  "책임신고", "유한책임신탁", "선임신고서", "위임신청", "수질환경 기사", "임상병리사", "대처방안", "전국적으로", "다국적 기업", "개인종합소득세", "법인종류",
                  "각종교육", "최종교육 이수", "품종교체", "특수형태근로자", "수형목 관리", "배당원천징수", "담당원", "장병명단", "여성생활", "봉사정신과 책임감", "민족문화",
                  "전통사찰보존법"):
            self.assertEqual(cats(t + " 연락처 010-5111-2223"), [], t)

    def test_still_marked(self):
        for t, c in (("전과 있음", "범죄경력"), ("전과기록 조회", "범죄경력"), ("전과자", "범죄경력"), ("동종전과 2범", "범죄경력"), ("전과: 없음", "범죄경력"), ("전과 3범", "범죄경력"),
                     ("범죄경력조회 회신", "범죄경력"), ("수형자 번호", "범죄경력"), ("벌금형을 받음", "범죄경력"), ("재입원 환자", "건강"), ("입원기간", "건강"), ("정신질환자", "건강"),
                     ("처방전", "건강"), ("임신 12주", "건강"), ("위기임신", "건강"), ("임신한 직원", "건강"), ("신경정신과 진료", "건강"), ("질병명", "건강"), ("상병코드", "건강"),
                     ("외국국적동포", "인종·민족"), ("국적: 베트남", "인종·민족"), ("복수국적자", "인종·민족"), ("종교: 불교", "사상·신념"), ("무종교", "사상·신념"),
                     ("가나교회 집사", "사상·신념"), ("소속 가나교회", "사상·신념"), ("입당원서", "노조·정당"), ("권리당원", "노조·정당"), ("탈당 처리", "노조·정당"),
                     ("노동조합 가입", "노조·정당"), ("성생활 상담", "성생활"), ("유전자검사 결과", "유전정보")):
            self.assertIn(c, cats(t + " 연락처 010-5111-2223"), t)

    def test_later_word_is_found(self):
        self.assertEqual(cats("시민안전과 접수, 전과 있음 010-5111-2223"), ["범죄경력"])

    def test_user_added_word_kept(self):
        self.assertEqual([c for c, _ in sensitive_categories("가나다라 010-5111-2223", {"건강": ["나다"]})], ["건강"])


class Gene(unittest.TestCase):
    def test_research_text(self):
        for t in ("가나대학교 김가상 교수 연구팀은 주형가닥 없이 DNA를 합성하는 효소를 개발했다",
                  "6개 조사지역에 대한 DNA를 추출하였으며 증폭 후 시퀀싱을 수행하였다. 각 개체의 염기서열은 부산광역시 금정구 금성동 1곳으로 확인되었다",
                  "유전체 정보 분석 기술 연구 담당", "DNA 정보로 품종을 가려냄"):
            self.assertEqual(cats(t), [], t)

    def test_person_test(self):
        for t in ("DNA 검사, 연락처 010-5234-5678", "DNA 감정 결과 일치", "DNA시료 채취 대상자", "친자 확인 DNA", "DNA: 채취 완료", "유전체 검사 연구 참여자 김가상"):
            self.assertEqual(cats(t), ["유전정보"], t)


class Places(unittest.TestCase):
    def test_building_name_in_address(self):
        r = scan("주소: 경기도 평택시 가나로 12 (가나교회)", "", "담당자: 김가상, 연락처 010-5111-2223, 주소: 서울특별시 종로구 새문안로 12 가나교회 2층", "",
                 "담당자: 김가상, 연락처 010-5111-2224, 가나교회 앞 정류장")
        self.assertTrue(r["counts"].get("address"))
        self.assertEqual(r["sensitive"], [])

    def test_member_record(self):
        for line in ("성명: 김가상, 연락처 010-5111-2223, 출석: 가나교회", "성명: 김가상, 주소: 서울특별시 종로구 새문안로 12, 가나교회 집사", "성명: 김가상, 연락처 010-5111-2223, 종교: 가나교회"):
            self.assertEqual(scan(line)["sensitive"], ["사상·신념"], line)

    def test_common_words_are_not_faith(self):
        """'모집사항'(집사)·'증권사'(권사)·'수신자'(신자)·'광장로 12'(장로) 는 신도·직분이 아님."""
        for w in ("모집사항", "증권사", "수신자", "신도시", "학교인근"):
            self.assertEqual(scan(f"{w} 안내 주소: 경기도 평택시 가나로 12 (가나교회)")["sensitive"], [], w)


class LeadingExample(unittest.TestCase):
    def test_line_starting_with_example_mark(self):
        self.assertEqual(scan("(예) 출생 원본정보(1974.9.23.) → 연령대로 범주화(40대)")["counts"], {})
        self.assertEqual(scan("(예) (아니오) 연락처 010-5111-2223")["counts"].get("mobile"), 1)
        self.assertEqual(scan("(예)", "연락처 010-5111-2223")["counts"].get("mobile"), 1)


if __name__ == "__main__":
    unittest.main()
