"""C단계 블라인드 세트 채우기 도구 (tools/blind/fill_forms.py, D-160). 개발 쪽이 만든 가짜 양식으로만 시험한다. 합성 값만.

- 워드가 칸 이름을 여러 덩어리로 나눠 저장해도 채움, 표·머리글, 같은 칸 이름은 같은 값
- 엑셀·파워포인트·한글(hwpx)·CP949 글·CSV, 함정 칸, 함정만 있는 양식은 '음성'
- 정답 수 = 넣은 값 수, 남은 '{{' 없음, PI-Scan 이 실제로 찾음
- 모르는 칸 이름·모양은 멈추고 알림, 대응표, 실물 스캔 등록
- 화면에 값을 내지 않음(블라인드)
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools", "blind"))
sys.path.insert(0, os.path.join(ROOT, "tools", "bmt"))
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

import fill_forms as ff  # noqa: E402
import make_bmt as mb  # noqa: E402
import verify5  # noqa: E402


def make_forms(d):
    from docx import Document
    doc = Document()
    doc.sections[0].header.paragraphs[0].text = "신청인 {{성명}}"
    p = doc.add_paragraph("신청인 ")
    for part in ("{{성", "명}}", " 연락처 {{휴대", "전화:점}}"):     # 칸 이름이 여러 덩어리로 나뉨
        p.add_run(part)
    t = doc.add_table(rows=3, cols=3)
    for i, row in enumerate([("성명", "주민등록번호", "이메일"), ("{{성명_1}}", "{{주민등록번호_1}}", "{{이메일_1}}"),
                             ("{{성명_2}}", "{{주민등록번호_2:신규}}", "{{이메일_2}}")]):
        for j, v in enumerate(row):
            t.cell(i, j).text = v
    doc.add_paragraph("문서번호 {{함정:####-######}}")
    doc.save(os.path.join(d, "신청서.docx"))
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["성명", "계좌", "카드번호", "보호자 연락처"])
    for i in range(1, 4):
        ws.append([f"{{{{성명_{i}}}}}", f"{{{{계좌_{i}}}}}", f"{{{{카드번호_{i}:붙여씀}}}}", f"{{{{보호자연락처_{i}}}}}"])
    wb.save(os.path.join(d, "급여대장.xlsx"))
    from pptx import Presentation
    pr = Presentation()
    s = pr.slides.add_slide(pr.slide_layouts[1])
    s.shapes.title.text = "담당"
    s.placeholders[1].text_frame.text = "담당 {{성명}} 메일 {{이메일:기관}} 사무실 {{전화번호}}"
    pr.save(os.path.join(d, "발표.pptx"))
    mb.w_hwpx(os.path.join(d, "민원.hwpx"), mb.Doc("민원 접수", "txt", False,
                                                  [("민원인 {{성명}} 주민등록번호 {{주민등록번호}}", []), ("접속 기록 사용자 {{접속IP}} 서버 {{서버IP}}", []),
                                                   ("운전면허 {{운전면허번호:지역}} 여권 {{여권번호:신형}}", [])], 0))
    with open(os.path.join(d, "메모.txt"), "w", encoding="cp949") as fh:
        fh.write("성명: {{성명}}\n주민번호 {{주민등록번호:붙여씀}}\n외국인 {{외국인등록번호}}\n")
    with open(os.path.join(d, "목록.csv"), "w", encoding="utf-8-sig") as fh:
        fh.write("이름,휴대폰,주소\n{{이름_1}},{{휴대폰_1}},{{주소_1}}\n{{이름_2}},{{휴대폰_2:붙여씀}},{{주소_2}}\n")
    with open(os.path.join(d, "품목.txt"), "w", encoding="utf-8") as fh:      # 함정만 있는 양식
        fh.write("품목코드 {{함정:AA-######}}\n계약번호 {{함정:####-####-####}}\n")


class FillForms(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp()
        cls.forms = os.path.join(cls.d, "양식")
        os.makedirs(cls.forms)
        make_forms(cls.forms)
        with open(os.path.join(cls.d, "대응표.csv"), "w", encoding="utf-8") as fh:
            fh.write("칸 이름,항목\n보호자연락처,휴대전화\n")
        cls.out = os.path.join(cls.d, "출력")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cls.key = ff.make(cls.forms, cls.out, variants=3, seed=7, mapping=os.path.join(cls.d, "대응표.csv"),
                              pdf_ratio=0.5, wrap_ratio=0.5)
        cls.printed = buf.getvalue()
        cls.ans = json.load(open(os.path.join(cls.out, "정답.json"), encoding="utf-8"))
        cls.det = json.load(open(os.path.join(cls.out, "정답상세.json"), encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    def test_no_placeholder_left_and_values_present(self):
        base = os.path.join(self.out, "BMT_시료")
        for rel, info in self.ans["files"].items():
            with open(os.path.join(base, rel), "rb") as fh:
                blob = verify5.text_of(rel, fh.read())
            self.assertNotIn("{{", blob, rel)
            for _, _, _, t, v in self.det[rel]:
                self.assertIn(v.replace(" ", ""), blob.replace(" ", "").replace("\n", ""), (rel, t))
        with open(os.path.join(self.out, "무결성검사.txt"), encoding="utf-8-sig") as fh:
            self.assertIn("문제 0건", fh.read())

    def test_counts(self):
        F = self.ans["files"]
        doc = F["01_양식/신청서_001.docx"]["counts"]
        self.assertEqual(doc.get("rrn"), 2)
        self.assertEqual(doc.get("email"), 2)
        self.assertEqual(doc.get("mobile"), 1)
        self.assertEqual(doc.get("name"), 4, "머리글·본문 '성명' 2번 + 표 2개")
        self.assertEqual(F["01_양식/신청서_001.docx"]["traps"], {"양식 함정": 1})
        x = F["01_양식/급여대장_001.xlsx"]["counts"]
        self.assertEqual((x.get("account"), x.get("card"), x.get("mobile")), (3, 3, 3), "대응표의 '보호자연락처' → 휴대전화")
        h = F["01_양식/민원_001.hwpx"]["counts"]
        self.assertEqual((h.get("ip"), h.get("ip_other"), h.get("driver"), h.get("passport")), (1, 1, 1, 1))
        self.assertTrue(F["01_양식/품목_001.txt"]["neg"], "함정만 있는 양식은 개인정보 없는 파일")
        self.assertTrue(any(k.startswith(("03_압축/", "04_전자우편/")) for k in F))
        if shutil.which("soffice") or shutil.which("libreoffice"):       # PDF 변환은 LibreOffice 가 있을 때만 (Windows 빌드 PC 에는 없음)
            self.assertTrue(any(k.startswith("02_PDF/") for k in F))
        else:
            self.assertIn("LibreOffice", self.printed, "PDF 를 못 만들었으면 화면에 알림")

    def test_same_field_same_value(self):
        rows = self.det["01_양식/신청서_001.docx"]
        names = [v for _, _, _, t, v in rows if t == "name"]
        self.assertEqual(len(names), 4)
        self.assertEqual(len(set(names)), 3, "머리글·본문의 '성명'은 같은 값, 표의 성명_1·성명_2 는 따로")

    def test_pi_scan_finds(self):
        from pii.scanner import scan_file
        from pii.settings import defaults
        base = os.path.join(self.out, "BMT_시료")
        for rel in ("01_양식/신청서_001.docx", "01_양식/급여대장_001.xlsx", "01_양식/민원_001.hwpx", "01_양식/메모_001.txt",
                    "01_양식/목록_001.csv"):
            want = self.ans["files"][rel]["counts"]
            got = scan_file(os.path.join(base, rel), dict(defaults(), reuse_unchanged=False)).get("counts") or {}
            for t in ("rrn", "frn", "mobile", "email", "card", "account"):
                if want.get(t):
                    self.assertEqual(got.get(t), want[t], (rel, t, got))

    def test_blind_output_has_no_values(self):
        for rows in self.det.values():
            for _, _, _, t, v in rows:
                if len(v) >= 6:
                    self.assertNotIn(v, self.printed, "화면에 값을 내지 않음")

    def test_reproducible(self):
        out2 = os.path.join(self.d, "출력2")
        with contextlib.redirect_stdout(io.StringIO()):
            ff.make(self.forms, out2, variants=3, seed=7, mapping=os.path.join(self.d, "대응표.csv"), pdf_ratio=0.5, wrap_ratio=0.5)
        a2 = json.load(open(os.path.join(out2, "정답.json"), encoding="utf-8"))
        self.assertEqual(a2["meta"]["answer_digest"], self.ans["meta"]["answer_digest"])

    def test_scans(self):
        sd = os.path.join(self.d, "스캔")
        os.makedirs(sd)
        from PIL import Image
        Image.new("RGB", (60, 40), "white").save(os.path.join(sd, "메모_002_스캔.jpg"))
        Image.new("RGB", (60, 40), "white").save(os.path.join(sd, "모르는파일.jpg"))
        out3 = os.path.join(self.d, "출력3")
        shutil.copytree(self.out, out3)
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            ff.add_scans(out3, sd)
        a3 = json.load(open(os.path.join(out3, "정답.json"), encoding="utf-8"))
        info = a3["files"]["05_실물스캔/메모_002_스캔.jpg"]
        self.assertEqual(info["counts"], a3["files"]["01_양식/메모_002.txt"]["counts"])
        self.assertTrue(info["fmt"].startswith("이미지(jpg)"))
        self.assertIn("뺀 파일 1개", buf.getvalue())


class Errors(unittest.TestCase):
    def test_unknown_field_and_style(self):
        d = tempfile.mkdtemp()
        try:
            for body, msg in (("{{보호자연락처}}", "모르는 칸 이름"), ("{{주민등록번호:이상한}}", "모르는 모양"),
                              ("{{이메일:붙여씀}}", "쓸 수 없음"), ("칸 없음", "표시가 하나도 없음")):
                with open(os.path.join(d, "a.txt"), "w", encoding="utf-8") as fh:
                    fh.write(body)
                with self.assertRaises(ff.FormError) as cm, contextlib.redirect_stdout(io.StringIO()):
                    ff.make(d, os.path.join(d, "o"), variants=1)
                self.assertIn(msg, str(cm.exception))
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
