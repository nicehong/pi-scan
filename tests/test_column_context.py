"""표의 칸·열 이름으로 거르기 (D-194, 수행사 정형데이터 결과). 값은 모두 합성이다."""
import collections
import csv
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii import settings as cfg          # noqa: E402
from pii.detectors import Detector       # noqa: E402
from pii.scanner import scan_file        # noqa: E402


def rrn(first12: str) -> str:
    s = sum(int(c) * w for c, w in zip(first12, (2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5)))
    return first12 + str((11 - s % 11) % 10)


def luhn(p: str) -> str:
    t = 0
    for i, c in enumerate(reversed(p)):
        v = int(c) * (2 if i % 2 == 0 else 1)
        t += v - 9 if v > 9 else v
    return p + str(-t % 10)


OK13 = rrn("820514123456")
BAD13 = OK13[:12] + str((int(OK13[12]) + 1) % 10)
NEW13 = "2105143123457"                          # 2020.10 이후 출생 — 검증번호 없는 새 체계
CARD = luhn("457005331886266")
C4 = [CARD[i:i + 4] for i in range(0, 16, 4)]


class ColumnContext(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def scan(self, headers, *values):
        p = os.path.join(self.tmp.name, "a.csv")
        with open(p, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(headers)
            for _ in range(3):
                w.writerow(values)
        r = scan_file(p, cfg.defaults())
        return collections.Counter((x["type_id"], x["grade"]) for x in r["findings"])

    def none(self, tid, headers, *values):
        got = self.scan(headers, *values)
        self.assertFalse([k for k in got if k[0] == tid], (headers, got))

    def found(self, tid, headers, *values, grade=None):
        got = self.scan(headers, *values)
        self.assertEqual(sum(n for k, n in got.items() if k[0] == tid and grade in (None, k[1])), 3, (headers, got))

    # ---- 서로 다른 칸을 이어 붙인 것
    def test_numbers_across_cells_are_not_joined(self):
        self.none("card", ["차체길이", "차체너비", "차체높이", "총중량"], *C4)
        self.none("rrn", ["통계기준년월", "값"], OK13[:6], OK13[6:])
        self.none("driver", ["지사명", "코드", "건수", "비율"], "경기", "12", "345678", "90")
        self.none("mobile", ["사건번호", "건수", "금액"], "010", "4821", "7391")

    def test_split_columns_are_still_found(self):
        self.found("mobile", ["휴대전화1", "휴대전화2", "휴대전화3"], "010", "4821", "7391")
        self.found("mobile", ["휴대전화", "", ""], "010", "4821", "7391")
        self.found("mobile", ["앞번호", "중간번호", "뒷번호"], "010", "4821", "7391", grade="suspect")
        self.found("rrn", ["주민번호 앞자리", "주민번호 뒷자리"], OK13[:6], OK13[6:])
        self.found("rrn", ["생년월일", "뒷자리"], OK13[:6], OK13[6:])
        self.found("card", ["카드번호1", "카드번호2", "카드번호3", "카드번호4"], *C4)

    def test_table_text_without_header(self):
        """열 제목이 값과 이어지지 않는 표(탭으로 이은 글)"""
        d = Detector()
        ids = lambda t, near=None: [(f.type_id, f.grade) for f in d.scan(t, near=near)]
        self.assertIn(("mobile", "suspect"), ids("가나다\t010\t4821\t7391"))
        self.assertIn(("rrn", "suspect"), ids(f"{OK13[:6]}\t{OK13[6:]}"))
        self.assertIn("rrn", [t for t, _ in ids(f"{BAD13[:6]}\t{BAD13[6:]}", ["성명\t주민등록번호"])])
        self.assertNotIn("card", [t for t, _ in ids("\t".join(C4))])

    # ---- 좌표·소수점 아래
    def test_fraction_digits(self):
        for h in (["위도", "경도"], ["값", "비고"], ["형상", "비고"]):
            self.none("rrn", h, "37." + OK13, "1")
            self.none("mobile", h, "127.01048217391", "1")
        d = Detector()
        ids = lambda t: [f.type_id for f in d.scan(t)]
        self.assertNotIn("rrn", ids("측정값 37." + OK13))
        self.assertIn("mobile", ids("1.01048217391"))                   # 줄 앞 차례 번호
        self.assertIn("rrn", ids("주민번호 1." + OK13))

    # ---- 코드·ID 열
    def test_code_columns(self):
        for h in ("등록자ID", "집계구_코드", "토지고유번호", "userId", "object_id"):
            self.none("card", [h, "상태"], CARD, "정상")
            self.none("rrn", [h, "상태"], BAD13, "정상")
            self.found("rrn", [h, "상태"], OK13, "정상", grade="suspect")
            self.found("rrn", [h, "상태"], NEW13, "정상", grade="suspect")
        self.none("account", ["사업자등록번호", "은행"], "482-15-90371", "농협")

    def test_real_columns_keep_grade(self):
        for h in ("주민등록번호", "주민번호", "등록번호", "번호", "내용", "신분증번호", "jumin_no"):
            self.found("rrn", [h, "비고"], OK13, "-", grade="sure")
            self.found("rrn", [h, "비고"], BAD13, "-")
        for h in ("카드번호", "결제번호", "cardNo", "번호", "내용"):
            self.found("card", [h, "비고"], CARD, "-")
        for h in ("여권번호", "번호", "신분증번호", "내용"):
            self.found("passport", [h, "비고"], "M48213097", "-")
        self.found("mobile", ["회원ID", "비고"], "01048217391", "-")      # 전화번호를 ID 로 쓰는 곳이 있어 남김

    # ---- 생일·지역 이름
    def test_occurrence_date_is_not_birth(self):
        for h in ("발생일자", "발생일시", "발생년월일", "최초데이터발생일시", "재생일시", "사고발생일"):
            self.none("birth", [h, "내용"], "1988-07-14", "사고")
        for h in ("생년월일", "생일", "학생생년월일", "학생 생년월일", "출생일자", "대표자생년월일", "birth_date"):
            self.found("birth", [h, "내용"], "1988-07-14", "확인")

    def test_place_name_columns(self):
        for h in ("시군구이름", "시도 이름", "정류장이름", "역이름"):
            self.none("name", [h, "건수"], "남양주", "3")
        for h in ("이름", "성명", "담당자이름", "통역 이름", "시설담당자이름", "학생이름"):
            self.found("name", [h, "건수"], "홍길동", "3")


if __name__ == "__main__":
    unittest.main()
