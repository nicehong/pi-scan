"""큰 파일 나눠 검사 (D-78): PDF(쪽)·CSV·텍스트·엑셀(레코드 묶음).
나눠 검사한 결과가 나누지 않은 결과와 같고, [검출 값 보기]가 그대로 동작한다. 합성 값만."""
from __future__ import annotations

import csv
import os
import shutil
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

import app  # noqa: E402
from pii import partscan  # noqa: E402
from pii import settings as cfg  # noqa: E402
from pii.extractors import CannotScan, iter_segments  # noqa: E402
from pii.scanner import scan_file  # noqa: E402

SAMPLES = os.path.join(ROOT, "tests", "samples")
SCAN_PNG = os.path.join(SAMPLES, "08_신청서_스캔.png")
SURNAMES = "김이박최정강조윤장임"
GIVEN = ["민준", "서연", "도윤", "하은", "지호", "수아", "예준", "지유"]


def phone(i):
    return f"010-{2000 + i % 7000:04d}-{(i * 37) % 10000:04d}"


def person(i):
    return SURNAMES[i % len(SURNAMES)] + GIVEN[(i // 3) % len(GIVEN)]


def has_ocr(opts):
    from pii.extractors.binary import tesseract_cmd
    try:
        tesseract_cmd(opts)
        return True
    except CannotScan:
        return False


def strip(r):
    r = dict(r)
    for k in ("elapsed", "_part"):
        r.pop(k, None)
    return r


class PartSplit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp()
        cls.opts = dict(cfg.normalize(cfg.defaults()), ocr_enabled=False)
        cls.ocr = has_ocr(cls.opts)
        # CSV: 머리글, 여러 줄에 걸친 칸(따옴표), 개인정보파일로 볼 만큼 반복
        cls.csv = os.path.join(cls.d, "명단.csv")
        with open(cls.csv, "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["성명", "연락처", "메일", "비고"])
            for i in range(3000):
                note = "줄바꿈\n있는 메모" if i % 97 == 0 else ("주민번호 880101-1234568" if i % 501 == 0 else "")
                w.writerow([person(i), phone(i), f"u{i}@example.com", note])
        # 텍스트: 앞 줄 문맥(D-36)이 필요한 이름, 빈 줄, 긴 줄
        cls.txt = os.path.join(cls.d, "메모.txt")
        with open(cls.txt, "w", encoding="utf-8") as fh:
            for i in range(4000):
                if i % 5 == 0:
                    fh.write("담당자\n")
                    fh.write(f"{person(i)}\n")
                elif i % 5 == 1:
                    fh.write(f"연락처 {phone(i)} 로 전화\n")
                elif i % 5 == 2:
                    fh.write("\n")
                elif i % 977 == 3:
                    fh.write(("가나다 " * 40000) + f" {phone(i)}\n")
                else:
                    fh.write("회의는 다음 주에 엽니다\n")
        # 엑셀: 시트 3개(크기 다름)
        from openpyxl import Workbook
        cls.xlsx = os.path.join(cls.d, "직원.xlsx")
        wb = Workbook()
        for si, rows in enumerate((1500, 40, 900)):
            ws = wb.active if si == 0 else wb.create_sheet()
            ws.title = f"부서{si}"
            ws.append(["성명", "휴대전화", "메일"])
            for i in range(rows):
                ws.append([person(i + si), phone(i + si * 7), f"s{si}_{i}@example.com"])
        wb.save(cls.xlsx)
        # PDF: 글자 쪽과 글자 없는(스캔) 쪽이 섞임
        cls.pdf = os.path.join(cls.d, "섞인.pdf")
        cls._make_pdf(cls.pdf, 14)

    @classmethod
    def _make_pdf(cls, path, pages):
        from reportlab.lib.utils import ImageReader
        from reportlab.pdfgen import canvas
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        import make_samples
        kr = make_samples._pdf_font()
        c = canvas.Canvas(path)
        img = ImageReader(SCAN_PNG)
        for p in range(pages):
            if p % 3 == 2:
                c.drawImage(img, 40, 500, width=520, height=114)          # 글자 없는 쪽 → 글자 인식
            else:
                c.setFont(kr, 12)
                for j in range(20):
                    c.drawString(60, 780 - j * 24, f"{p + 1}쪽 담당 {person(p * 20 + j)} 연락처 {phone(p * 20 + j)}")
            c.showPage()
        c.save()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    def setUp(self):
        self._min, self._block = partscan.MIN_SPLIT_SEC, partscan.BLOCK
        partscan.MIN_SPLIT_SEC = 0.0            # 시험용 작은 파일도 나눠 봄

    def tearDown(self):
        partscan.MIN_SPLIT_SEC, partscan.BLOCK = self._min, self._block

    def check_same(self, path, opts, workers=4):
        whole = scan_file(path, opts)
        extras = partscan.plan(path, opts, workers)
        self.assertTrue(extras and len(extras) >= 2, extras)
        parts = [scan_file(path, dict(opts, **x)) for x in extras]
        merged = partscan.merge(parts, opts, 0.0, partscan.kind_of(extras[0]))
        self.assertEqual(strip(merged), strip(whole))
        for x in whole["findings"]:
            self.assertNotIn("_o", x)
        return whole, extras

    # ---- CSV·텍스트·엑셀
    def test_csv_same(self):
        for block in (256, 7, 1):
            partscan.BLOCK = block
            w, _ = self.check_same(self.csv, self.opts)
        self.assertTrue(w["is_pii_file"])
        self.assertGreater(w["total"], 6000)

    def test_text_same_with_context(self):
        for block in (256, 3):
            partscan.BLOCK = block
            w, _ = self.check_same(self.txt, self.opts, workers=3)
        self.assertIn("name", w["counts"])                    # 앞 줄 '담당자' 문맥으로 찾는 이름

    def test_excel_same(self):
        for block in (256, 5):
            partscan.BLOCK = block
            self.check_same(self.xlsx, self.opts)
        for name in ("02_직원정보.xlsx", "03_명단_구형.xls"):
            self.check_same(os.path.join(SAMPLES, name), self.opts, workers=2)

    def test_cap_same(self):
        partscan.BLOCK = 11
        for cap in (1, 13, 500):
            for p in (self.csv, self.txt, self.xlsx, self.pdf):
                w, _ = self.check_same(p, dict(self.opts, max_findings_per_file=cap))
                self.assertEqual(w["truncated"], w["total"] > cap)

    # ---- PDF
    def test_pdf_same(self):
        w, extras = self.check_same(self.pdf, self.opts)
        pages = sorted(p for x in extras for p in x["_pdf_pages"])
        self.assertEqual(pages, list(range(14)))               # 모든 쪽을 정확히 한 부분이 맡음
        self.assertTrue(all("zi" in x for x in w["findings"]))
        self.check_same(os.path.join(SAMPLES, "06_재직증명서.pdf"), self.opts, workers=2)

    def test_pdf_ocr_same(self):
        if not self.ocr:
            self.skipTest("글자 인식 구성요소 없음")
        w, _ = self.check_same(self.pdf, dict(self.opts, ocr_enabled=True))
        self.assertTrue(any("글자 인식" in " ".join(x["evidence"]) for x in w["findings"]), "글자 인식 쪽 검출 없음")

    def test_pdf_only_scans_without_ocr(self):
        p = os.path.join(self.d, "스캔만.pdf")
        from reportlab.lib.utils import ImageReader
        from reportlab.pdfgen import canvas
        c = canvas.Canvas(p)
        for _ in range(4):
            c.drawImage(ImageReader(SCAN_PNG), 40, 500, width=520, height=114)
            c.showPage()
        c.save()
        w, _ = self.check_same(p, self.opts)
        self.assertEqual(w["message"], "읽을 수 있는 글자가 없음")

    def test_no_split_cases(self):
        self.assertIsNone(partscan.plan(self.csv, self.opts, 1))
        partscan.MIN_SPLIT_SEC = self._min
        self.assertIsNone(partscan.plan(os.path.join(SAMPLES, "01_고객명부.csv"), self.opts, 4))   # 작은 파일
        self.assertIsNone(partscan.plan(os.path.join(SAMPLES, "04_입사지원서.docx"), self.opts, 4))  # 나누지 않는 형식
        self.assertIsNone(partscan.plan(os.path.join(SAMPLES, "91_암호문서.pdf"), dict(self.opts, ocr_enabled=True), 4))

    def test_pdf_plan_estimates_scanned_pages(self):
        partscan.MIN_SPLIT_SEC = self._min
        self.assertIsNone(partscan.plan(self.pdf, self.opts, 4))          # 글자 인식 끔 → 짧음
        if self.ocr:
            self.assertIsNotNone(partscan.plan(self.pdf, dict(self.opts, ocr_enabled=True), 4))   # 스캔 쪽 → 김

    def test_old_pdf_result_reveal(self):
        """0.5.14 이전 PDF 결과(문서 전체에서 이어 센 레코드 번호, zi 없음)도 [검출 값 보기]가 동작."""
        api = app.Api("browser")
        sc = api._scanner
        whole = scan_file(self.pdf, self.opts)
        glob = {(seg.zidx, seg.record_id): n for n, seg in enumerate(iter_segments(self.pdf, self.opts), 1)}
        for x in whole["findings"]:
            x["record_id"] = glob[(x.pop("zi"), x["record_id"])]
        sc.options, whole["index"], sc.files = dict(self.opts), 0, [whole]
        for seq in (0, 7, len(whole["findings"]) - 1):
            rv = sc.reveal(0, seq)
            self.assertTrue(rv.get("ok"), rv)

    # ---- 실제 검사 관리자(작업자 프로세스)로
    def test_end_to_end_all_kinds(self):
        sub = os.path.join(self.d, "e2e")
        os.makedirs(sub, exist_ok=True)
        for p in (self.csv, self.txt, self.xlsx, self.pdf):
            shutil.copy(p, sub)
        refs = {os.path.basename(p): scan_file(os.path.join(sub, os.path.basename(p)), self.opts)
                for p in (self.csv, self.txt, self.xlsx, self.pdf)}
        calls = []
        real = partscan.plan
        partscan.plan = lambda *a: calls.append((os.path.basename(a[0]), real(*a))) or calls[-1][1]
        self.addCleanup(setattr, partscan, "plan", real)
        api = app.Api("browser")
        r = api.start_scan([sub], dict(cfg.load(), workers=3, ocr_enabled=False, reuse_unchanged=False))
        self.assertTrue(r.get("ok"), r)
        t0 = time.time()
        while api._scanner.running and time.time() - t0 < 300:
            time.sleep(0.05)
        api._scanner.wait(10)
        self.assertEqual(sorted(n for n, x in calls if x), sorted(refs))   # 넷 모두 나눠 검사함
        files = api._scanner.files
        self.assertEqual(len(files), 4)
        for f in files:
            ref = refs[f["name"]]
            self.assertEqual((f["total"], f["is_pii_file"], f["message"]), (ref["total"], ref["is_pii_file"], ref["message"]))
            self.assertEqual([(x["location"], x["masked"]) for x in f["findings"]],
                             [(x["location"], x["masked"]) for x in ref["findings"]])
            for seq in (0, len(f["findings"]) // 2, len(f["findings"]) - 1):
                rv = api.reveal_value(f["index"], seq)
                self.assertTrue(rv.get("ok"), (f["name"], rv))
                self.assertEqual(rv["type_name"], f["findings"][seq]["type_name"])


if __name__ == "__main__":
    unittest.main()
