"""D-202: 시설·기관 현황표의 전화·소재지, 공문의 '전송'(팩스), '+' 없는 국가번호 82-10. 값은 모두 합성."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii import settings  # noqa: E402
from pii.detectors import Detector  # noqa: E402
from pii.scanner import scan_file  # noqa: E402

ADDR = "경기도 성남시 분당구 정자로 15"


def scan(rows):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "a.csv")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("\n".join(rows) + "\n")
        return sorted(f["type_id"] for f in scan_file(p, settings.defaults())["findings"])


def text(t):
    return [(f.type_id, f.grade) for f in Detector().scan(t) if f.type_id in ("tel", "mobile")]


class Facility(unittest.TestCase):
    def test_facility_tables(self):
        for h in ("어린이집명,원장명", "유치원명,원장", "학교명,교장", "학교명,학교장", "기관명,기관장", "센터명,센터장", "시설명,시설장 성명",
                  "도서관명,관장", "의료기관명,병원장", "기관명,대표자", "연구소 기관명,소장 성명"):
            self.assertEqual(scan([h + ",전화번호,소재지", f"푸른시설,박서연,031-729-9000,{ADDR}"]), ["name"], h)

    def test_no_person_column(self):
        self.assertEqual(scan(["어린이집명,전화번호,주소", f"푸른어린이집,031-729-9000,{ADDR}"]), [])

    def test_person_rosters_kept(self):
        for h in ("학교명,성명", "기관명,담당자", "기관명,신청인", "학교명,학생명 성명", "학교명,대표자", "센터명,이름"):
            got = scan([h + ",전화번호,주소", f"푸른학교,박서연,031-729-2114,{ADDR}"])
            self.assertIn("tel", got, h)
            self.assertIn("address", got, h)
        # 시설장 말고 다른 사람 열이 더 있으면 누구 번호인지 알 수 없으므로 그대로 둠
        self.assertIn("tel", scan(["기관명,기관장,담당자,전화번호", "푸른센터,박서연,한도윤,031-729-2114"]))
        self.assertIn("address", scan(["학교명,학년,주소", f"푸른학교,3,{ADDR}"]))

    def test_unknown_person_columns_kept(self):
        """제목으로 알 수 없는 사람 열도 칸 값이 이름이면 시설 현황표로 보지 않는다 (GPT 검토)."""
        for h in ("Manager Name", "name", "user_nm", "emp_name", "수신자", "튜터", "받는 분", "연락 받을 분", "피해자", "교수", "선수"):
            got = scan([f"기관명,기관장,{h},전화번호,주소", f"푸른센터,박서연,한도윤,031-729-2114,{ADDR}"])
            self.assertIn("tel", got, h)
            self.assertIn("address", got, h)

    def test_counts_and_departments_are_not_people(self):
        for h in ("담당부서", "소속교육청", "학생수", "교직원 수", "정원", "원아수(명)"):
            self.assertEqual(scan([f"기관명,기관장,{h},전화번호,주소", f"푸른센터,박서연,80,031-729-9000,{ADDR}"]), ["name"], h)

    def test_head_contact_kept(self):
        got = scan(["어린이집명,원장명,원장 연락처,원장 휴대전화", "푸른어린이집,박서연,031-729-2114,010-2345-6789"])
        self.assertEqual(got, ["mobile", "name", "tel"])

    def test_not_names(self):
        for v in ("현금", "공석", "미정", "총계정원장"):
            self.assertEqual(scan(["기관명,원장", f"푸른센터,{v}"]), [], v)
        self.assertEqual(scan(["유물명,소장,개관장소", "청자,이음,서연관"]), [])


class Fax(unittest.TestCase):
    def test_label(self):
        for t in ("문의: 박서연 주무관 / 전송 044-205-8999", "박서연 주무관 전화 044-205-2345 전송 044-205-8999", "박서연 주무관 (전송) 044-205-8999",
                  "박서연 주무관 / 전송번호: (044) 205-8999"):
            self.assertNotIn("8999", "".join(f.masked for f in Detector().scan(t)), t)
        self.assertEqual(len(text("박서연 주무관 전화 044-205-2345 전송 044-205-8999")), 1)
        self.assertEqual(scan(["담당자,직통전화,전송번호", "박서연,031-729-2114,031-729-2999"]), ["name", "tel"])

    def test_lone_column_is_suspect(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.csv")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("성명,전송번호\n박서연,031-729-2999\n")
            got = [(f["type_id"], f["grade"]) for f in scan_file(p, settings.defaults())["findings"]]
        self.assertEqual(got, [("name", "likely"), ("tel", "suspect")])

    def test_not_fax(self):
        for t in ("박서연 주무관 문자 전송 031-729-2114", "박서연 주무관 자료전송 031-729-2114"):
            self.assertEqual(len(text(t)), 1, t)


class Intl(unittest.TestCase):
    def test_labeled(self):
        for t in ("연락처: 82-10-2345-6789", "휴대전화 82 10 2345 6789", "연락처: (82)10-2345-6789", "전화 0082-10-2345-6789",
                  "HP 82-010-2345-6789", "휴대폰 821023456789", "연락처 82.10.2345.6789"):
            f = [x for x in Detector().scan(t) if x.type_id == "mobile"]
            self.assertEqual([x.masked for x in f], ["010-****-6789"], t)
            self.assertNotEqual(f[0].grade, "suspect")

    def test_column(self):
        self.assertEqual(scan(["성명,휴대전화", "박서연,821023456789"]), ["mobile", "name"])

    def test_unlabeled(self):
        self.assertEqual(text("82-10-2345-6789"), [("mobile", "suspect")])
        for t in ("821023456789", "관리번호 82-10-2345-6789", "1982-10-2345-6789", "7-82-10-2345-6789", "82-10-1234-5678", "3.82.10.2345.6789",
                  "연락처 1821023456789", "1982-10-23 4567-8901"):
            self.assertEqual([x for x in text(t) if x[0] == "mobile"], [], t)


if __name__ == "__main__":
    unittest.main()
