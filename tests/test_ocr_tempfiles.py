"""D-174: 글자 인식 임시 파일(이미지·인식 글자)이 시스템 임시 폴더에 남지 않고 전용 폴더에서 덮어써 지워짐. 값은 합성."""
import glob
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii.extractors import binary  # noqa: E402


def _ocr_available():
    try:
        binary.tesseract_cmd({})
        import pytesseract  # noqa: F401
        return True
    except Exception:
        return False


class OcrTempFiles(unittest.TestCase):
    def test_private_dir_and_shred(self):
        import pytesseract.pytesseract as pt
        binary._ocr_patch(pt)
        from pii.extractors import archive
        with binary._OcrTmp() as d:
            self.assertTrue(os.path.basename(d).startswith("piscan_"))
            with pt.NamedTemporaryFile(prefix="tess_", delete=False) as f:
                f.write(b"x")
            self.assertEqual(os.path.dirname(f.name), d)
            with open(f.name + ".txt", "w", encoding="utf-8") as fh:
                fh.write("홍길동 010-1234-5678")
            with mock.patch.object(archive, "_shred", wraps=archive._shred) as sh:
                pt.cleanup(f.name)
            self.assertEqual(sh.call_count, 2)            # 기준 파일·결과 글자 파일 모두 덮어써 지움
            self.assertFalse(glob.glob(f.name + "*"))
        self.assertFalse(os.path.exists(d))               # 글자 인식이 끝나면 전용 폴더도 지움

    @unittest.skipUnless(_ocr_available(), "글자 인식 프로그램 없음")
    def test_real_ocr_leaves_nothing_in_system_temp(self):
        from PIL import Image, ImageDraw
        img = Image.new("RGB", (900, 120), "white")
        ImageDraw.Draw(img).text((10, 40), "010-1234-5678", fill="black")
        before = set(glob.glob(os.path.join(tempfile.gettempdir(), "tess_*")))
        binary.ocr_lines(img, {})
        after = set(glob.glob(os.path.join(tempfile.gettempdir(), "tess_*")))
        self.assertEqual(after - before, set())


if __name__ == "__main__":
    unittest.main()
