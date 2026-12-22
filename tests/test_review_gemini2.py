"""제미나이 2차 검토(2026-12-22)에서 재현된 놓침·오탐 — D-192. 값은 모두 합성."""
import os
import sys
import tempfile
import unittest
import zipfile

os.environ.setdefault("APPDATA", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii.detectors import Detector  # noqa: E402
from pii.scanner import _ctx_line, scan_file  # noqa: E402
from pii.settings import defaults  # noqa: E402

ST = dict(defaults(), reuse_unchanged=False)


def kinds(text, near=None):
    return [f.type_id for f in Detector().scan(text, near=near) if f.type_id != "masked"]


def scan(path):
    return sorted(x["type_id"] for x in scan_file(path, ST)["findings"])


class Files(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.dir = self._t.name

    def tearDown(self):
        self._t.cleanup()

    def f(self, name, body):
        p = os.path.join(self.dir, name)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(body)
        return scan(p)


class PersonPhone(Files):
    def test_name_then_department(self):
        for t in ("담당자: 홍길동 주무관 (기획조정과) 044-215-3456", "홍길동 (인사팀) 02-2345-6789", "홍길동   기획조정과   044-215-3456",
                  "담당자 홍길동 문의처: 044-215-3456", "박서연 접수처: 02-2345-6789"):
            self.assertIn("tel", kinds(t), t)

    def test_officer_with_rare_name(self):
        for x in ("보건정책과 담당자 홍뷁쀍 주무관 전화번호 044) 215-3456", "담당자 홍뷁쀍주무관 전화번호 044-215-3456"):
            self.assertIn("tel", kinds(x), x)
        self.assertNotIn("tel", kinds("담당 정보화 과장 전화번호 044-215-3456"))

    def test_department_number_stays_out(self):
        for t in ("기획조정과 044-215-3000", "담당 홍길동 / 기획조정과 044-215-3000", "홍길동 대표전화 02-2345-6789", "기관 문의처: 044-215-3000"):
            self.assertNotIn("tel", kinds(t), t)

    def test_json_record(self):
        self.assertIn("tel", self.f("a.json", '{"성명": "홍길동",\n "소속": "총무과",\n "전화": "02-2345-6789"}'))
        self.assertIn("tel", self.f("b.json", '{\n  "성명": "홍길동",\n  "부서": "총무과",\n  "직위": "주무관",\n  "직급": "7급",\n'
                                              '  "이메일": "hong@korea.kr",\n  "전화": "044-215-3456"\n}'))

    def test_json_other_record_not_linked(self):
        self.assertNotIn("tel", kinds(' "전화": "02-2345-6789"', near=['{"성명": "홍길동"},', '{']))

    def test_cell_label(self):
        self.assertIn("tel", kinds("044-215-3456", near=["담당자 홍길동", "담당자 연락처"]))
        self.assertNotIn("tel", kinds("044-215-3456", near=["담당자 홍길동", "대표전화"]))

    def test_office_columns(self):
        r = self.f("d.csv", "담당자,직통전화,기관전화,부서전화\n홍길동,044-215-3456,044-215-3000,044-215-3100\n")
        self.assertEqual(r.count("tel"), 1)
        self.assertIn("tel", self.f("e.csv", "성명,직위,행정전화\n홍길동,주무관,044-215-3456\n"))      # 직원별 직통번호


class NotAPerson(unittest.TestCase):
    def test_place_names(self):
        for t in ("124 행복약국 경기도 성남시 분당구 정자동 15 031-712-3456", "126 열린치과 서울특별시 서초구 양재동 102 02-575-2345",
                  "성남시 031-712-3456", "서초동 주민센터 02-575-2345", "강남구 보건소 02-575-2345"):
            self.assertNotIn("tel", kinds(t), t)

    def test_names_that_look_like_places(self):
        for t in ("성남시 홍길동 031-712-3456", "홍길동 02-2345-6789", "서울특별시 강남구 테헤란로 123 홍길동 02-2345-6789"):
            self.assertIn("tel", kinds(t), t)

    def test_english_name_keys(self):
        for t in ('{"org_name": "시민회관", "tel": "02-2345-6789"}', '{"facility_name": "중앙체육", "tel": "031-234-5678"}'):
            self.assertNotIn("tel", kinds(t), t)
        self.assertNotIn("tel", kinds('  "tel": "02-2345-6789"', near=["{", '  "store_name": "종로식당",']))
        for k in ("name", "userName", "cust_name", "patient_name"):
            self.assertIn("tel", kinds('{"%s": "홍길동", "tel": "02-2345-6789"}' % k), k)

    def test_name_belongs_to_next_number(self):
        for t in ("본관 044-215-3000, 담당 홍길동 044-215-3456", "문의 02-2100-3000 / 박서연 02-2100-3456"):
            self.assertEqual(kinds(t).count("tel"), 1, t)
        self.assertEqual(kinds("02-2100-3000 홍길동 02-2100-3456 박서연").count("tel"), 2)     # 번호 먼저, 이름 뒤인 목록
        self.assertIn("tel", kinds("044-215-3456(홍길동)"))

    def test_notice_line_is_not_a_label(self):
        self.assertNotIn("tel", kinds("문의: 044-215-3456", near=["신청인 자격 요건 및 제출 서류 안내"]))
        self.assertIn("tel", kinds("044-215-3456", near=["신청인 연락처"]))


class Codes(Files):
    def test_camel_keys(self):
        for t, w in (("emp01:telNo:010-2345-6789", "mobile"), ("row1:juminNo:820301-1234565", "rrn"),
                     ("pay:acctNo:110-123-456789 신한은행", "account")):
            self.assertIn(w, kinds(t), t)
        self.assertNotIn("rrn", kinds("항로표지 urn:mrn:iala:aton:kr:820301-1234565"))

    def test_rrn_column_with_suffix(self):
        self.assertIn("rrn", self.f("c.csv", "성명,주민등록번호\n홍길동,820301-1234565-1\n"))

    def test_url_path(self):
        for t in ("보도자료 https://www.gov.kr/portal/ntnadmNews/210315-3124567", "참고문헌 https://doi.org/10.1234/820301-1234565",
                  "DOI: 10.1234/820301-1234565"):
            self.assertNotIn("rrn", kinds(t), t)
        for t in ("https://a.kr/apply?jumin=820301-1234565", "https://a.kr/x/820301-1234565"):          # 유출일 수 있는 값은 남김
            self.assertIn("rrn", kinds(t), t)

    def test_wrapped_long_url(self):
        self.assertNotIn("rrn", self.f("e.txt", "참고자료 원문 보기: <https://www.example.co.kr/economy/economy-general/nuclear-safety-policy-review/"
                                                "article/20\n2204262206015>\n"))
        self.assertNotIn("rrn", self.f("f.txt", "<https://ko.example.org/wiki/원자력_(에너지)/article/20\n2204262206015>\n"))
        self.assertIn("https://", _ctx_line("가" * 60 + " https://" + "a" * 150))

    def test_example_words(self):
        for t in ("예)홍길동(820301-1234565)", "예시자료: 010-2345-6789"):
            self.assertEqual([k for k in kinds(t) if k in ("rrn", "mobile")], [], t)
        self.assertIn("mobile", kinds("성명: 예시원, 휴대전화: 010-2345-6789"))


class PageBoundary(Files):
    def test_pptx_slides(self):
        from pptx import Presentation
        from pptx.util import Inches
        box = (Inches(1), Inches(1), Inches(6), Inches(1))
        p = Presentation()
        p.slides.add_slide(p.slide_layouts[6]).shapes.add_textbox(*box).text_frame.text = "〈예시〉"
        p.slides.add_slide(p.slide_layouts[6]).shapes.add_textbox(*box).text_frame.text = "담당자 박서연 010-9876-5432"
        path = os.path.join(self.dir, "s.pptx")
        p.save(path)
        self.assertIn("mobile", scan(path))
        z = os.path.join(self.dir, "s.zip")
        with zipfile.ZipFile(z, "w") as zf:
            zf.write(path, "s.pptx")
        self.assertEqual(scan(path), scan(z))

    def test_pptx_example_paragraphs(self):
        from pptx import Presentation
        from pptx.util import Inches
        p = Presentation()
        tf = p.slides.add_slide(p.slide_layouts[6]).shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(2)).text_frame
        tf.text = "〈예시〉"
        tf.add_paragraph().text = "신청서를 작성할 때 아래와 같이 빠짐없이 기재하여 주시기 바라며 연락이 가능한 번호를 적습니다: 010-2345-6789"
        path = os.path.join(self.dir, "p.pptx")
        p.save(path)
        self.assertEqual(scan(path), [])

    def test_pdf_pages_in_zip(self):
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        from reportlab.pdfgen import canvas
        pdfmetrics.registerFont(UnicodeCIDFont("HYGothic-Medium"))
        path = os.path.join(self.dir, "t.pdf")
        c = canvas.Canvas(path)
        for t in ("〈예시〉", "연락처 010-2345-6789"):
            c.setFont("HYGothic-Medium", 12)
            c.drawString(72, 760, t)
            c.showPage()
        c.save()
        z = os.path.join(self.dir, "t.zip")
        with zipfile.ZipFile(z, "w") as zf:
            zf.write(path, "t.pdf")
        self.assertEqual(scan(path), ["mobile"])
        self.assertEqual(scan(z), ["mobile"])


if __name__ == "__main__":
    unittest.main()
