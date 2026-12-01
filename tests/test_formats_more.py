"""전자우편(.eml·.msg)·OpenDocument(.odt·.ods·.odp)·RTF·webp/gif (D-65). 합성 자료만."""
from __future__ import annotations

import io
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from cfb_writer import msg_tree, write_cfb  # noqa: E402
from pii.scanner import scan_file  # noqa: E402
from pii.settings import defaults  # noqa: E402

MOB, MOB2, RRN, MAIL = "010-2345-6789", "010-3456-7890", "880101-1234568", "hong.gildong@example.com"


def settings():
    s = defaults()
    s["_exceptions"] = {}
    s["ocr_enabled"] = False
    return s


def finds(res):
    return sorted((x["type_id"], x["location"]) for x in res["findings"])


def xlsx_bytes():
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "명단"
    ws.append(["성명", "연락처"])
    ws.append(["김철수", MOB2])
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


ODF_HEAD = ('<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
            'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
            'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
            'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
            'xmlns:presentation="urn:oasis:names:tc:opendocument:xmlns:presentation:1.0"><office:body>')


def odf(path, mimetype, body, meta_creator=""):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", mimetype)
        z.writestr("content.xml", ODF_HEAD + body + "</office:body></office:document-content>")
        if meta_creator:
            z.writestr("meta.xml", '<office:document-meta xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                                   'xmlns:meta="urn:oasis:names:tc:opendocument:xmlns:meta:1.0" '
                                   'xmlns:dc="http://purl.org/dc/elements/1.1/"><office:meta>'
                                   f"<dc:creator>{meta_creator}</dc:creator></office:meta></office:document-meta>")


class MoreFormatsTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def p(self, name):
        return os.path.join(self.d, name)

    def test_eml_headers_body_attachments(self):
        from email.message import EmailMessage
        m = EmailMessage()
        m["Subject"] = "회원 명단 송부"
        m["From"] = f"홍길동 <{MAIL}>"
        m["To"] = "kim.cs@example.com"
        m.set_content(f"안녕하세요.\n담당자 연락처 {MOB} 입니다.\n")
        m.add_alternative(f"<p>안녕하세요.</p><p>담당자 연락처 {MOB} 입니다.</p>", subtype="html")
        m.add_attachment(f"주민등록번호 {RRN}\n".encode("utf-8"), maintype="text", subtype="plain", filename="명단.txt")
        m.add_attachment(xlsx_bytes(), maintype="application", subtype="octet-stream", filename="연락처.xlsx")
        m.add_attachment(b"\x00" * 10, maintype="application", subtype="octet-stream", filename="그림.xyz")
        path = self.p("메일.eml")
        with open(path, "wb") as fh:
            fh.write(bytes(m))
        r = scan_file(path, settings())
        f = finds(r)
        self.assertIn(("email", "보낸 사람"), f)
        self.assertIn(("mobile", "본문 2번째 줄"), f)
        self.assertTrue(any(t == "rrn" and loc.startswith("첨부 '명단.txt' › 1번째 줄") for t, loc in f), f)
        self.assertTrue(any(t == "mobile" and loc.startswith("첨부 '연락처.xlsx' › 시트 '명단' 2행") for t, loc in f), f)
        self.assertEqual(r["status"], "detected")
        self.assertEqual(r["format"], "전자우편")

    def test_msg_outlook(self):
        body = f"안녕하세요.\r\n회신은 {MOB} 로 주세요.\r\n"
        att = ("명단.txt", (f"주민등록번호 {RRN}\n" + "\n" * 4100).encode("utf-8"))
        path = self.p("메일.msg")
        write_cfb(path, msg_tree("명단 송부", "홍길동", MAIL, body, recipients=[("김철수", "kim.cs@example.com")],
                                 attachments=[att, ("연락처.xlsx", xlsx_bytes())]))
        r = scan_file(path, settings())
        f = finds(r)
        self.assertIn(("email", "보낸 사람 주소"), f)
        self.assertIn(("mobile", "본문 2번째 줄"), f)
        self.assertTrue(any(t == "rrn" and loc.startswith("첨부 '명단.txt' › 1번째 줄") for t, loc in f), f)
        self.assertTrue(any(loc.startswith("첨부 '연락처.xlsx' ›") for t, loc in f), f)
        self.assertIn(("email", "받는 사람(목록)"), f)

    def test_attachment_type_off(self):
        from email.message import EmailMessage
        m = EmailMessage()
        m["Subject"] = "자료"
        m.set_content("본문")
        m.add_attachment(f"연락처 {MOB}\n".encode(), maintype="text", subtype="plain", filename="a.txt")
        path = self.p("b.eml")
        with open(path, "wb") as fh:
            fh.write(bytes(m))
        s = settings()
        s["file_groups"] = ["mail"]                  # 텍스트 묶음을 끔 → 첨부 txt 는 건너뜀
        r = scan_file(path, s)
        self.assertEqual(r["counts"], {})
        self.assertIn("첨부", r["message"])

    def test_odt_ods_odp(self):
        odf(self.p("a.odt"), "application/vnd.oasis.opendocument.text",
            f'<office:text><text:h>제목</text:h><text:p>담당 연락처 {MOB}<text:s text:c="2"/>입니다</text:p>'
            '<table:table><table:table-row><table:table-cell><text:p>성명</text:p></table:table-cell>'
            '<table:table-cell><text:p>주민번호</text:p></table:table-cell></table:table-row>'
            f'<table:table-row><table:table-cell><text:p>홍길동</text:p></table:table-cell><table:table-cell><text:p>{RRN}</text:p>'
            '</table:table-cell></table:table-row></table:table></office:text>', meta_creator="홍길동")
        f = finds(scan_file(self.p("a.odt"), settings()))
        self.assertIn(("mobile", "2번째 문단"), f)
        self.assertIn(("rrn", "표 1의 2행 2열"), f)
        self.assertIn(("name", "표 1의 2행 1열"), f)
        odf(self.p("b.ods"), "application/vnd.oasis.opendocument.spreadsheet",
            '<office:spreadsheet><table:table table:name="명단"><table:table-row>'
            '<table:table-cell office:value-type="string"><text:p>성명</text:p></table:table-cell>'
            '<table:table-cell table:number-columns-repeated="2"/>'
            '<table:table-cell office:value-type="string"><text:p>연락처</text:p></table:table-cell></table:table-row>'
            '<table:table-row><table:table-cell office:value-type="string"><text:p>김철수</text:p></table:table-cell>'
            '<table:table-cell table:number-columns-repeated="2"/>'
            f'<table:table-cell office:value-type="string"><text:p>{MOB2}</text:p></table:table-cell></table:table-row>'
            '</table:table></office:spreadsheet>')
        f = finds(scan_file(self.p("b.ods"), settings()))
        self.assertIn(("mobile", "시트 '명단' 2행 D열 (열 '연락처')"), f)
        self.assertIn(("name", "시트 '명단' 2행 A열 (열 '성명')"), f)
        odf(self.p("c.odp"), "application/vnd.oasis.opendocument.presentation",
            '<office:presentation><draw:page><draw:frame><draw:text-box><text:p>안내</text:p>'
            f'<text:p>문의 {MAIL}</text:p></draw:text-box></draw:frame></draw:page></office:presentation>')
        self.assertIn(("email", "슬라이드 1 2번째 문단"), finds(scan_file(self.p("c.odp"), settings())))

    def test_rtf(self):
        kor = "연락처".encode("cp949")
        hexs = "".join(f"\\'{b:02x}" for b in kor)
        rtf = ("{\\rtf1\\ansi\\ansicpg949\\deff0{\\fonttbl{\\f0 맑은 고딕;}}{\\info{\\author 홍길동}}"
               f"{{\\*\\generator 시험;}}\\pard {hexs} {MOB}\\par "
               "\\uc1\\u51452?\\u48124?\\u48264?\\u54840? " + RRN + "\\par}")
        with open(self.p("a.rtf"), "w", encoding="latin-1", errors="ignore") as fh:
            fh.write(rtf.encode("utf-8").decode("latin-1"))
        f = finds(scan_file(self.p("a.rtf"), settings()))
        self.assertIn(("mobile", "1번째 문단"), f)
        self.assertIn(("rrn", "2번째 문단"), f)

    def test_webp_gif_metadata(self):
        from PIL import Image
        for ext in ("webp", "gif"):
            img = Image.new("RGB", (40, 20), "white")
            p = self.p("a." + ext)
            img.save(p)
            r = scan_file(p, settings())
            self.assertNotEqual(r["message"], "지원하지 않는 파일 형식", ext)
            self.assertEqual(r["format"], "이미지")


if __name__ == "__main__":
    unittest.main()
