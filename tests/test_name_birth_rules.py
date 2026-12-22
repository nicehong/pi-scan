"""성명 열·'…생'·끊긴 주민번호·동 이름 (D-197). 합성 값만 쓴다."""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pii import settings as cfg                      # noqa: E402
from pii.scanner import scan_file                    # noqa: E402

NAMES = ("박서연", "이수민", "최지훈")


def rrn(front7, valid=True, serial="01234"):
    p = front7 + serial
    c = (11 - sum(int(a) * b for a, b in zip(p, (2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5))) % 11) % 10
    return p[:6], p[6:] + str(c if valid else (c + 1) % 10)


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def scan(self, text, ext=".txt"):
        p = os.path.join(self.d, "a" + ext)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        return scan_file(p, cfg.defaults())["findings"]

    def types(self, text, ext=".txt"):
        return sorted((f["type_id"], f["grade"]) for f in self.scan(text, ext))


class NameColumnTest(Base):
    def col(self, hdr, vals=NAMES, other="부서", ov="총무과"):
        return self.types(f"{hdr},{other}\n" + "".join(f"{v},{ov}\n" for v in vals), ".csv")

    def test_role_and_english_headers(self):
        for h in ("강사명", "강사", "강사1", "교육생", "수강생 이름", "참석자", "참석자(성명)", "심사위원", "위원명", "emp_nm", "EMP_NM",
                  "user_name", "userName", "RPRSV_NM", "chrgr_nm"):
            with self.subTest(h):
                self.assertEqual(self.col(h), [("name", "likely")] * 3)

    def test_bare_name_is_suspect_and_strict(self):
        self.assertEqual(self.col("name"), [("name", "suspect")] * 3)
        self.assertEqual(self.col("name", ("정자동", "이천시", "신정동")), [])

    def test_not_person_columns(self):
        for h in ("강사료", "강사수", "강사 소속", "참석자 수", "교육생 지역", "위원회", "위원회명", "참석자 명단 파일명", "org_nm", "dept_name",
                  "file_name", "prdct_nm", "bldg_nm", "sgg_nm", "column_name", "저자", "도서명"):
            with self.subTest(h):
                self.assertEqual(self.col(h), [])

    def test_instructor_does_not_own_course_phone(self):
        rows = "".join(f"요가,{n},031-729-2114\n" for n in NAMES)
        self.assertEqual({t for t, _ in self.types("강좌명,강사명,문의전화\n" + rows, ".csv")}, {"name"})
        rows = "".join(f"{n},031-729-2114\n" for n in NAMES)           # 명부의 번호는 그 사람 것
        self.assertEqual({t for t, _ in self.types("강사명,연락처\n" + rows, ".csv")}, {"name", "tel"})
        rows = "".join(f"{n},031-729-2114,정보화교육\n" for n in NAMES)
        self.assertEqual({t for t, _ in self.types("교육생,연락처,과정\n" + rows, ".csv")}, {"name", "tel"})


class BornTest(Base):
    def test_born_suffix(self):
        for t in ("(1985.3.15.생)", "1985.03.15생", "1985-03-15 생", "1985년 3월 15일생", "85년 3월 15일 생, 남", "1985년 3월 15일생입니다",
                  "1985. 3. 15.생"):
            with self.subTest(t):
                self.assertEqual(self.types("대상자 " + t), [("birth", "suspect")])
        self.assertEqual(self.types("박서연 1985.3.15.생 010-2345-6789"), [("birth", "likely"), ("mobile", "sure")])

    def test_not_born(self):
        for t in ("2024.3.15.생산", "2024년 3월 15일 생산분", "2024.3.15. 생방송", "2024. 3. 15. 생활안전 점검", "1985년생",
                  "1985.1.1.생부터 신청", "1985.1.1.생 이후 출신", "1985.1.1.생까지", "1985.1.1.~1990.12.31.생", "1985.1.1.생 ~ 1990.12.31.생",
                  "1985.13.45.생"):
            with self.subTest(t):
                self.assertEqual(self.types(t), [])


class RrnFragmentTest(Base):
    def test_broken_line(self):
        a, b = rrn("8503151")
        for t in (f"주민등록번호 {a}-\n{b}\n", f"주민등록번호 {a}\n-{b} 박서연\n"):
            with self.subTest(t[:12]):
                self.assertIn(("rrn", "sure"), self.types(t))
        self.assertEqual(self.types(f"신청 {a}-\n{b}\n"), [("rrn", "suspect")])       # 법인번호 검증식도 우연히 맞는 값
        a, b = rrn("8503151", serial="05678")
        self.assertEqual(self.types(f"신청 {a}-\n{b}\n"), [("rrn", "likely")])

    def test_broken_line_needs_proof(self):
        a, b = rrn("8503151")
        bad = rrn("8503151", False)[1]
        for t in (f"번호 {a}-\n{bad}\n", f"번호 {a}\n{b}\n", f"번호 {a}-\n{b}8\n", f"번호 1{a}-\n{b}\n", f"법인등록번호 {a}-\n{b}\n",
                  f"번호 {a}-\n가나다 {b}\n"):
            with self.subTest(t[:14]):
                self.assertNotIn("rrn", [x for x, _ in self.types(t)])

    def test_result_has_no_raw_value(self):
        a, b = rrn("8503151")
        f = next(x for x in self.scan(f"주민등록번호 {a}-\n{b}\n") if x["type_id"] == "rrn")
        self.assertNotIn(b, repr(f))
        self.assertNotIn(b[1:], f["masked"])

    def test_front7(self):
        for t in ("박서연 850315-1", "박서연(850315-2)", "주민번호 850315-1", "주민등록번호 앞 7자리: 850315-1", "박서연 (150315-3)"):
            with self.subTest(t):
                self.assertEqual(self.types(t), [("birth", "suspect")])
        f = self.scan("박서연(850315-2)")[0]
        self.assertEqual(f["masked"], "85****-2")

    def test_front7_not(self):
        for t in ("문서 850315-1", "계약 240315-1 체결", "박서연 240315-1", "박서연 850315-1호", "박서연 850315-12", "박서연 850315-1-2",
                  "박서연 851345-1", "법인등록번호 850315-1", "정보화 850315-1"):
            with self.subTest(t):
                self.assertEqual(self.types(t), [])


class DongTest(Base):
    def test_place_before_phone(self):
        for t in ("성남시 정자동 031-729-2114", "정자동 031-729-2114", "분당구 서현동 (031-729-2114)", "부천시 신흥동 032-625-1234"):
            with self.subTest(t):
                self.assertEqual(self.types(t), [])

    def test_person_still_linked(self):
        for t in ("성남시 홍길동 031-729-2114", "홍길동 031-729-2114", "박서연 031-729-2114"):
            with self.subTest(t):
                self.assertIn(("tel", "likely"), self.types(t))


if __name__ == "__main__":
    unittest.main()
