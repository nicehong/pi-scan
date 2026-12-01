"""아이폰 사진(HEIC)·7z·rar (D-68). 합성 시료만 (tests/fixtures/heic, tests/fixtures/archive)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii.scanner import scan_file  # noqa: E402
from pii.settings import defaults  # noqa: E402

FX = os.path.join(ROOT, "tests", "fixtures")
try:
    import pi_heif  # noqa: F401
    HAVE_HEIF = True
except ImportError:
    HAVE_HEIF = False
HAVE_7Z = bool(shutil.which("7z") or shutil.which("7zz"))


def settings(ocr=False):
    s = defaults()
    s["_exceptions"] = {}
    s["ocr_enabled"] = ocr
    return s


def finds(r):
    return sorted((x["type_id"], x["location"]) for x in r["findings"])


@unittest.skipUnless(HAVE_HEIF, "pi-heif 없음")
class HeicTest(unittest.TestCase):
    def test_heic_meta(self):
        r = scan_file(os.path.join(FX, "heic", "현장사진.heic"), settings(ocr=False))
        self.assertIn(("geo", "부가 정보 '촬영 위치'"), finds(r))
        self.assertEqual(r["format"], "이미지")

    def test_not_heic(self):
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "가짜.heic")
            with open(p, "wb") as fh:
                fh.write(b"\x00" * 64)
            r = scan_file(p, settings())
            self.assertEqual(r["status"], "cannot")
        finally:
            shutil.rmtree(d, ignore_errors=True)


@unittest.skipUnless(HAVE_7Z, "7-Zip 없음")
class SevenZipTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def seven(self, *args):
        subprocess.run([shutil.which("7z") or shutil.which("7zz"), *args], check=True, capture_output=True)

    def test_7z_member(self):
        r = scan_file(os.path.join(FX, "archive", "보관자료.7z"), settings())
        self.assertTrue(any(t == "mobile" and loc.startswith("자료/명단.txt › 2번째 줄") for t, loc in finds(r)), finds(r))
        self.assertEqual(r["format"], "압축(7z)")

    def test_encrypted(self):
        src = os.path.join(self.d, "s")
        os.makedirs(src)
        with open(os.path.join(src, "a.txt"), "w", encoding="utf-8") as fh:
            fh.write("연락처 010-2345-6789\n")
        for name, extra in (("h.7z", ["-mhe=on"]), ("f.7z", [])):
            self.seven("a", "-bd", "-y", "-pSECRET", *extra, os.path.join(self.d, name), os.path.join(src, "a.txt"))
            r = scan_file(os.path.join(self.d, name), settings())
            self.assertEqual(r["status"], "cannot", name)
            self.assertIn("암호", r["message"], name)

    def test_nested_and_cleanup(self):
        inner = os.path.join(FX, "archive", "보관자료.7z")
        z = os.path.join(self.d, "묶음.zip")
        with zipfile.ZipFile(z, "w") as zf:
            zf.write(inner, "안/보관자료.7z")
        before = set(os.listdir(tempfile.gettempdir()))
        r = scan_file(z, settings())
        self.assertTrue(any(loc.startswith("안/보관자료.7z › 자료/명단.txt ›") for _, loc in finds(r)), finds(r))
        left = [n for n in set(os.listdir(tempfile.gettempdir())) - before if n.startswith("piscan_")]
        self.assertEqual(left, [])

    def test_type_off(self):
        s = settings()
        s["file_groups"] = ["zip"]                   # 텍스트를 끄면 안의 txt 는 건너뜀
        r = scan_file(os.path.join(FX, "archive", "보관자료.7z"), s)
        self.assertEqual(r["status"], "cannot")
        self.assertIn("건너뛴", r["message"])


if __name__ == "__main__":
    unittest.main()
