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


if __name__ == "__main__":
    unittest.main()
