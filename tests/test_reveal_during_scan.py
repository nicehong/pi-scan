"""검사 중 [검출 값 보기] (D-75): 이미 검사가 끝난 파일은 검사 도중에도 원래 값을 보여 준다.
작업자 1개(같은 프로세스에서 PDF 를 읽음)로 PDF 여러 개를 검사하는 동안 PDF 의 값을 반복해서 불러 PDFium 동시 사용이
없는지(멈춤·오류 없이 값이 맞는지) 본다. 합성 시료만."""
from __future__ import annotations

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
from pii import settings as cfg  # noqa: E402

PDF = os.path.join(ROOT, "tests", "samples", "06_재직증명서.pdf")


@unittest.skipUnless(os.path.isfile(PDF), "시료 PDF 없음 (tests/make_samples.py)")
class RevealDuringScan(unittest.TestCase):
    def test_reveal_while_scanning(self):
        d = tempfile.mkdtemp()
        try:
            for i in range(40):
                shutil.copy(PDF, os.path.join(d, f"p{i:02d}.pdf"))
            api = app.Api("browser")
            r = api.start_scan([d], dict(cfg.load(), workers=1, ocr_enabled=False))
            self.assertTrue(r.get("ok"), r)
            got, errors, during = [], [], 0
            t0 = time.time()
            while time.time() - t0 < 120:
                files = list(api._scanner.files)
                running = api._scanner.running
                for f in files[:3]:
                    if f["findings"]:
                        rv = api.reveal_value(f["index"], 0)
                        (got if rv.get("value") else errors).append(rv)
                        during += running
                if not running:
                    break
            api._scanner.wait(30)
            self.assertGreater(during, 0, "검사 중에 불러 본 적이 없음")
            self.assertEqual(errors, [])
            self.assertEqual(len({g["value"] for g in got}), 1)     # 같은 값
            self.assertEqual(len(api._scanner.files), 40)
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
