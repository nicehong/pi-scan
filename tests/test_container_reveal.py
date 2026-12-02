"""압축·메일 첨부 안의 PDF·동영상도 [검출 값 보기]가 그 파일의 그 쪽·화면만 다시 읽는다 (D-95). 합성 자료만."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii import settings as cfg  # noqa: E402
from pii.scanner import Scanner  # noqa: E402

VIDEO = os.path.join(ROOT, "tests", "fixtures", "video", "교육영상.mp4")


@unittest.skipUnless(shutil.which("tesseract") or os.name == "nt", "글자 인식 구성요소 없음")
class ContainerReveal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_part_split import PartSplit
        cls.d = tempfile.mkdtemp()
        src = os.path.join(cls.d, "src")
        os.makedirs(src)
        cls.pdf = os.path.join(src, "섞인.pdf")
        PartSplit._make_pdf(cls.pdf, 9)                     # 글자 쪽과 스캔 쪽(글자 인식)이 섞인 PDF
        cls.scan = os.path.join(cls.d, "scan")
        os.makedirs(cls.scan)
        with zipfile.ZipFile(os.path.join(cls.scan, "자료.zip"), "w") as zf:
            zf.writestr("메모.txt", "담당 연락처 010-2345-6789\n")
            zf.write(cls.pdf, "문서/섞인.pdf")
            zf.write(VIDEO, "영상/교육영상.mp4")
        if shutil.which("7z") or shutil.which("7zz"):
            exe = shutil.which("7z") or shutil.which("7zz")
            subprocess.run([exe, "a", "-bd", "-y", os.path.join(cls.scan, "자료.7z"), cls.pdf, VIDEO],
                           check=True, capture_output=True)
        from email.message import EmailMessage
        m = EmailMessage()
        m["Subject"], m["From"], m["To"] = "자료 송부", "a@example.com", "b@example.com"
        m.set_content("첨부 확인 부탁드립니다. 연락처 010-3456-7890")
        with open(cls.pdf, "rb") as fh:
            m.add_attachment(fh.read(), maintype="application", subtype="pdf", filename="섞인.pdf")
        with open(VIDEO, "rb") as fh:
            m.add_attachment(fh.read(), maintype="video", subtype="mp4", filename="교육영상.mp4")
        with open(os.path.join(cls.scan, "메일.eml"), "wb") as fh:
            fh.write(bytes(m))
        cls.sc = Scanner()
        cls.sc.start([cls.scan], dict(cfg.defaults(), workers=1, ocr_enabled=True, reuse_unchanged=False))
        cls.sc.wait(600)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    def test_every_finding_reveals(self):
        n = 0
        for f in self.sc.files:
            for i, x in enumerate(f["findings"]):
                r = self.sc.reveal(f["index"], i)
                self.assertTrue(r.get("ok"), (f["name"], x["location"], r))
                n += 1
        self.assertGreater(n, 20)

    def test_inner_hints_recorded(self):
        for f in self.sc.files:
            for x in f["findings"]:
                inner_pdf_or_video = ("섞인.pdf" in x["location"] or "교육영상.mp4" in x["location"]) and (
                    "쪽" in x["location"] or "화면" in x["location"])
                if inner_pdf_or_video:
                    self.assertGreaterEqual(x.get("zi", -1), 0, x["location"])
                    self.assertGreaterEqual(x.get("zj", -1), 0, x["location"])

    def test_last_page_reveal_is_fast(self):
        f = next(f for f in self.sc.files if f["name"] == "자료.zip")
        last = max((i for i, x in enumerate(f["findings"]) if "섞인.pdf" in x["location"]),
                   key=lambda i: f["findings"][i].get("zj", -1))
        t = time.time()
        self.assertTrue(self.sc.reveal(f["index"], last).get("ok"))
        self.assertLess(time.time() - t, 5)


if __name__ == "__main__":
    unittest.main()
