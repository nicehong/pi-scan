"""글자 인식(Tesseract) 스레드 제한 (B-25): 작업자 여러 개가 동시에 인식할 때 느려지지 않게 OMP_THREAD_LIMIT=1."""
from __future__ import annotations

import os
import shutil
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii.extractors.binary import ocr_lines  # noqa: E402
from pii.settings import defaults  # noqa: E402

SAMPLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "samples", "08_신청서_스캔.png")


@unittest.skipUnless(shutil.which("tesseract") and os.path.isfile(SAMPLE), "tesseract·시료 없음")
class OcrThreadTest(unittest.TestCase):
    def test_limit_set_and_same_text(self):
        from PIL import Image
        saved = os.environ.pop("OMP_THREAD_LIMIT", None)
        try:
            os.environ["OMP_THREAD_LIMIT"] = "64"           # 예전처럼 제한 없음
            before = ocr_lines(Image.open(SAMPLE), defaults())
            del os.environ["OMP_THREAD_LIMIT"]
            after = ocr_lines(Image.open(SAMPLE), defaults())
            self.assertEqual(os.environ.get("OMP_THREAD_LIMIT"), "1")
            self.assertEqual(before, after)                 # 인식 결과는 같음
        finally:
            os.environ.pop("OMP_THREAD_LIMIT", None)
            if saved is not None:
                os.environ["OMP_THREAD_LIMIT"] = saved


if __name__ == "__main__":
    unittest.main()
