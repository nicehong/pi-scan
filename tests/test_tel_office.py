"""D-180·D-181: 일반전화 개인정보 판단 (사용자 기준표 2026-12-15, 수행사 실제 공공데이터 결과 — 일반전화가 검출의 92%).
- 기관 대표전화·부서 대표번호·민원실·팩스 번호: 제외
- 담당자 이름과 명시적으로 이어진 업무 전화: 포함, '가능성 높음'(근거에 '담당자 업무 연락처') — D-181
- 부서·기관 이름 바로 뒤의 번호(부서 공용번호), 이름이 몇 줄 위에만 있는 번호: 제외 — D-181
- 이름 없는 일반전화(담당자 직통만, 표지 없음): 제외 / 자택·신청인·보호자 등 사적 표지: 포함
- 같은 행에 휴대전화·카드·주민번호 등이 있으면 개인 연락처 행으로 보고 포함
- 1920년 이전 출생 주민번호 모양: '주민' 표지가 없으면 '의심'
값은 모두 합성 값."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii.detectors import Detector, rrn_checksum  # noqa: E402


def tels(text, near=None):
    return [(f.grade, f.evidence) for f in Detector().scan(text, near=near) if f.type_id == "tel"]


class OfficeNumbers(unittest.TestCase):
    def test_office_labels_excluded(self):
        for t in ("대표전화 02-2345-6789", "부서 대표번호 044-215-2345", "민원실 044-215-3000", "콜센터 02-2345-6789",
                  "팩스 02-2345-6790", "TEL 02-2345-6789 FAX 02-2345-6790", "고객센터 031-234-5678"):
            self.assertEqual(tels(t), [], t)

    def test_unnamed_work_numbers_excluded(self):
        for t in ("02-2345-6789", "연락처 02-2345-6789", "담당 기획팀 044-215-3456", "기획재정부 정책조정과 044-215-2345 문의"):
            self.assertEqual(tels(t), [], t)


class NamedNumbers(unittest.TestCase):
    def test_name_with_tel(self):
        g = tels("김민수 02-2345-6789 서울시")
        self.assertEqual(len(g), 1)
        self.assertEqual(g[0][0], "likely")

    def test_staff_name_linked_is_likely(self):
        for t in ("담당자 주무관 홍길동 (044-215-3456)", "담당자 홍길동 주무관 044-215-3456"):
            g = tels(t)
            self.assertEqual(len(g), 1, t)
            self.assertEqual(g[0][0], "likely", t)
            self.assertTrue(any("업무 연락처" in e for e in g[0][1]), t)

    def test_name_on_lines_before(self):
        # 표 칸이 한 줄씩 풀린 문서: 성명 · 면허번호 · 차종 · 연락처
        self.assertEqual(len(tels("031-265-6421", near=["홍채윤", "경기 31-519669-68", "2종 보통"])), 1)
        self.assertEqual(tels("031-265-6421", near=["경기도청", "2종 보통"]), [])
        # 문서 위쪽의 관련 없는 이름(이름 한 줄이 아님·긴 줄이 사이에 있음)은 연결이 아님
        self.assertEqual(tels("044-215-3456", near=["작성자 홍길동", "1. 추진 배경", "2. 추진 내용", "3. 기대 효과", "문의처"]), [])
        self.assertEqual(tels("044-215-3456", near=["홍길동", "이번 사업은 데이터 품질을 높이기 위해 여러 기관과 협업하여 추진한다", "문의"]), [])

    def test_department_and_office_numbers_even_with_name(self):
        for t in ("담당 홍길동, 정책과 044-215-2345", "담당자 홍길동 주무관, 대표번호 044-215-2000",
                  "행정안전부 02-2100-3399", "상담실 044-215-3000", "안내데스크 044-215-3001", "당직실 044-215-3002",
                  "홍길동 02-2345-6789, 02-2345-6790"):
            got = tels(t)
            self.assertLessEqual(len(got), 1 if t.startswith("홍길동 02") else 0, t)

    def test_private_labels(self):
        for t in ("자택 02-2345-6789", "신청인 연락처 031-234-5678", "보호자 전화 02-2345-6789"):
            g = tels(t)
            self.assertEqual(len(g), 1, t)
            self.assertEqual(g[0][0], "likely", t)

    def test_same_row_personal_id(self):
        self.assertEqual(len(tels("GEA 3712-355977-09909 051-985-8617 010-8345-7790")), 1)    # 같은 행 휴대전화
        self.assertEqual(len(tels("사용자 5409-0226-9311-2591 02-8783-6375")), 1)               # 같은 행 카드번호


class OldBirthRrn(unittest.TestCase):
    def _rrn(self, front):
        for c in "0123456789":
            d = front + "123456" + c
            if rrn_checksum(d):
                return f"{front}-123456{c}"
        raise AssertionError

    def test_before_1920_is_suspect_without_label(self):
        v = self._rrn("150301")          # 1915년 3월 1일 (뒷자리 1 → 1900년대)
        g = [f.grade for f in Detector().scan(f"번호 {v}") if f.type_id == "rrn"]
        self.assertEqual(g, ["suspect"])
        g = [f.grade for f in Detector().scan(f"주민등록번호 {v}") if f.type_id == "rrn"]
        self.assertEqual(g, ["likely"])


class ScanFileDropped(unittest.TestCase):
    def test_dropped_reasons_counted(self):
        from pii.scanner import scan_file
        from pii.settings import defaults
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "공문.txt")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("대표전화 02-2345-6789\n문의 044-215-3456\n담당자 주무관 홍길동 (044-215-3457)\n")
            res = scan_file(p, dict(defaults(), reuse_unchanged=False))
        self.assertEqual(res["counts"].get("tel"), 1)
        dr = res.get("dropped") or {}
        self.assertGreaterEqual(sum(v for k, v in dr.items() if "기관 번호" in k), 1)
        self.assertGreaterEqual(dr.get("이름과 이어지지 않은 일반전화(기관·업무 번호로 봄)", 0), 1)



class HeaderOfficeLabel(unittest.TestCase):
    """D-182 (GPT 검토 1번): 값의 열 제목이 '대표전화' 같은 기관 표지면 앞 칸의 '담당' 표지보다 먼저 따른다"""
    def _csv(self, body):
        from pii.scanner import scan_file
        from pii.settings import defaults
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "표.csv")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(body)
            r = scan_file(p, dict(defaults(), reuse_unchanged=False))
        return [(x["grade"], x["evidence"][-1]) for x in r["findings"] if x["type_id"] == "tel"]

    def test_office_header_wins(self):
        self.assertEqual(self._csv("담당자,대표전화\n담당 홍길동,02-2345-6789\n"), [])
        self.assertEqual(self._csv("성명,부서 대표번호\n홍길동,044-215-2345\n"), [])

    def test_linked_and_private_kept(self):
        self.assertEqual([g for g, _ in self._csv("성명,담당자 직통\n홍길동,044-215-3456\n")], ["likely"])
        self.assertEqual([g for g, _ in self._csv("성명,자택 전화\n홍길동,02-2345-6789\n")], ["likely"])
        self.assertEqual([g for g, _ in self._csv("성명,대표전화\n홍길동,자택 02-2345-6789\n")], ["likely"])   # 같은 칸의 사적 표지


class OfficeInquiry(unittest.TestCase):
    """D-187 (GPT 검토): '기관 문의 전화'·'문의처' 는 기관 공용번호 — 같은 줄의 무관한 이름과 이어지지 않음.
    단 '문의처: 담당 홍길동 02-…' 처럼 표지와 번호 사이에 이름이 있으면 그 사람의 번호. 대표전화는 이름이 있어도 제외"""
    def test_cases(self):
        self.assertEqual(tels("참석자 홍길동, 기관 문의 전화 02-2345-6789"), [])
        self.assertEqual(tels("기관 문의: 044-215-3000 (담당 박서연)"), [])
        self.assertEqual(tels("문의처 02-2345-6789"), [])
        self.assertEqual(tels("대표전화 홍길동 02-2345-6789"), [])
        self.assertEqual([g for g, _ in tels("문의처: 담당 홍길동 02-2345-6789")], ["likely"])
        self.assertEqual([g for g, _ in tels("담당 홍길동 직통 044-215-3456")], ["likely"])


if __name__ == "__main__":
    unittest.main()
