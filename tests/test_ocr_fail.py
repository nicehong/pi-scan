"""글자 인식이 한 쪽에서 실패해도 파일의 나머지는 끝까지 검사하고, 못 읽은 쪽을 결과에 적음 (D-222, 사용자 제보 2026-12-24).
전에는 TesseractError 가 RuntimeError 로 먼저 잡혀 다시 던져지면서 그 파일의 뒷부분이 모두 사라졌음. 값은 모두 합성."""
import csv
import io
import os
import sys
import tempfile
import unittest
import zipfile
from email.message import EmailMessage
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytesseract  # noqa: E402
import pytesseract.pytesseract as pt  # noqa: E402

from pii import exporter, partscan, settings as cfg  # noqa: E402
from pii.extractors import archive, binary  # noqa: E402
from pii.scanner import scan_file  # noqa: E402


def pdf_bytes(blank=(2,), n=6):
    from PIL import Image
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    b = io.BytesIO()
    k = canvas.Canvas(b)
    for i in range(n):
        if i in blank:
            k.drawImage(ImageReader(Image.new("RGB", (60, 60), "white")), 50, 300)
        else:
            k.drawString(50, 800, f"Tel 010-{5000 + i}-{1234 + i * 7}")
        k.showPage()
    k.save()
    return b.getvalue()


def fail(*a, **k):
    raise pytesseract.TesseractError(1, "error in C:\\Users\\hong\\x.png")


def has_ocr():
    try:
        binary.tesseract_cmd({})
        return True
    except Exception:
        return False


@unittest.skipUnless(has_ocr(), "글자 인식 프로그램 없음")
class OnePageFails(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = t.name
        self.opts = cfg.normalize(cfg.defaults())

    def write(self, name, data):
        p = os.path.join(self.d, name)
        with open(p, "wb") as fh:
            fh.write(data)
        return p

    def zip(self, files):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            for n, data in files:
                z.writestr(n, data)
        return b.getvalue()

    def test_rest_of_pdf_is_scanned(self):
        for err in (fail, mock.Mock(side_effect=PermissionError(13, "x")), mock.Mock(side_effect=FileNotFoundError(2, "x"))):
            with mock.patch("pytesseract.image_to_string", err):
                r = scan_file(self.write("a.pdf", pdf_bytes()), self.opts)
            self.assertEqual(r["counts"], {"mobile": 5})
            self.assertEqual((r["partial"]["reason"], r["partial"]["count"], r["partial"]["where"]), ("ocr_fail", 1, ["3쪽"]))
            self.assertIn("3쪽", r["message"])
            self.assertNotIn("hong", str(r))                         # 오류 문구의 경로는 남기지 않음

    def test_containers_name_the_inner_file(self):
        z = self.zip([("가.pdf", pdf_bytes()), ("나.zip", self.zip([("다.pdf", pdf_bytes((1, 3)))])), ("라.pdf", pdf_bytes(()))])
        m = EmailMessage()
        m["Subject"] = "x"
        m.set_content("본문")
        m.add_attachment(z, maintype="application", subtype="zip", filename="마.zip")
        want = ["가.pdf › 3쪽", "나.zip › 다.pdf › 2쪽", "나.zip › 다.pdf › 4쪽"]
        with mock.patch("pytesseract.image_to_string", fail):
            r = scan_file(self.write("a.zip", z), self.opts)
            e = scan_file(self.write("a.eml", bytes(m)), self.opts)
        self.assertEqual((r["counts"], r["partial"]["where"], r["zip_skipped"]), ({"mobile": 15}, want, []))
        self.assertEqual((e["counts"], e["partial"]["where"]), ({"mobile": 15}, ["첨부 '마.zip' › " + w for w in want]))

    def test_split_scan_gives_same_result(self):
        p = self.write("a.pdf", pdf_bytes((2, 9), 12))
        z = self.write("a.zip", self.zip([(f"{i}.pdf", pdf_bytes()) for i in range(4)]))
        with mock.patch("pytesseract.image_to_string", fail):
            for path, key, n in ((p, "_pdf_pages", 12), (z, "_zip_members", 4)):
                whole = scan_file(path, self.opts)
                parts = [scan_file(path, dict(self.opts, **{key: frozenset(range(i, n, 2))})) for i in range(2)]
                merged = partscan.merge(parts, self.opts, 0.0, "pdf" if key == "_pdf_pages" else "zip")
                for r in (whole, merged):
                    r.pop("elapsed")
                self.assertEqual(merged, whole)

    def test_all_pages_fail_is_cannot(self):
        with mock.patch("pytesseract.image_to_string", fail):
            r = scan_file(self.write("a.pdf", pdf_bytes(range(3), 3)), self.opts)
        self.assertEqual(r["status"], "cannot")
        self.assertIn("글자 인식 실패", r["message"])

    def test_broken_page_does_not_lose_the_rest(self):
        import pypdfium2 as pdfium
        real = pdfium.PdfDocument.__getitem__

        def get(doc, i):
            if i == 1:
                raise pdfium.PdfiumError("Failed to load page.")
            return real(doc, i)
        with mock.patch.object(pdfium.PdfDocument, "__getitem__", get):
            r = scan_file(self.write("a.pdf", pdf_bytes(())), self.opts)
        self.assertEqual((r["counts"], r["partial"]["where"]), ({"mobile": 5}, ["2쪽"]))

    def test_exported(self):
        with mock.patch("pytesseract.image_to_string", fail):
            r = scan_file(self.write("a.zip", self.zip([("가.pdf", pdf_bytes())])), self.opts)
        sc = SimpleNamespace(files=[dict(r, index=0)], _value_index=lambda: {}, _gkey=lambda x: None, value_files=lambda v, k: {})
        out = os.path.join(self.d, "r.csv")
        exporter.export_csv(sc, out)
        with open(out, encoding="utf-8-sig", newline="") as fh:
            last = list(csv.DictReader(fh))[-1]
        self.assertEqual((last["항목"], last["위치"]), ("일부만 검사", "가.pdf › 3쪽"))
        self.assertIn("TesseractError 1", last["근거"])

    # ---- 글자 인식 부르기
    def image(self):
        from PIL import Image, ImageDraw
        img = Image.new("RGB", (220, 40), "white")
        ImageDraw.Draw(img).text((10, 12), "TEL 010-5234-5678", fill="black")
        return img.resize((880, 160), Image.LANCZOS)

    def test_no_temp_file_written(self):
        """그림과 인식 결과를 파일로 쓰지 않음 — 보안 프로그램이 잠그거나 암호화할 것이 없음."""
        binary._ocr_patch(pt)
        with mock.patch.object(pt, "NamedTemporaryFile", side_effect=AssertionError("임시 파일을 씀")):
            text = pt.image_to_string(self.image(), lang="eng", config="--psm 4")
            data = pt.image_to_data(self.image(), lang="eng", config="--psm 4", output_type=pt.Output.DICT)
        self.assertIn("5234", text)
        self.assertTrue(any("5234" in w for w in data["text"]))

    def test_retries_then_succeeds(self):
        binary._ocr_patch(pt)
        real, calls = binary._run_piped, []

        def flaky(*a):
            calls.append(1)
            if len(calls) == 1:
                raise pt.TesseractError(3221225794, "")
            return real(*a)
        with mock.patch.object(binary, "_run_piped", flaky), mock.patch.object(binary.time, "sleep"):
            self.assertIn("5234", pt.image_to_string(self.image(), lang="eng", config="--psm 4"))
        self.assertEqual(len(calls), 1)                                # 두 번째는 전처럼 파일로 넘겨 성공

    def test_timeout_still_reported(self):
        binary._ocr_patch(pt)
        with self.assertRaisesRegex(RuntimeError, "timeout"):
            pt.image_to_string(self.image(), lang="eng", timeout=0.0001)


class ZipReadRetry(unittest.TestCase):
    def test_member_read_again(self):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            z.writestr("a.txt", "x")
        zf = zipfile.ZipFile(b)
        real, n = zf.open, []

        def flaky(i):
            n.append(1)
            if len(n) < 3:
                raise OSError(22, "x")
            return real(i)
        with mock.patch.object(zf, "open", flaky), mock.patch.object(archive.time, "sleep"):
            self.assertEqual(archive._read_member(zf, zf.infolist()[0]), b"x")


if __name__ == "__main__":
    unittest.main()
