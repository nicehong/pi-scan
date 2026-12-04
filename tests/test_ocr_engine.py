"""글자 인식 엔진 버전·언어 데이터 감지 (D-138). 리눅스 시험 전용 (Windows 묶음은 Tesseract 5로 고정).

- 지원 최소 버전(5.0) 아래면 검사는 계속하고, 결과에 '일부만 검사'와 버전을 표시 (조용히 정상 완료로 보지 않음)
- 한국어(kor)·영어(eng) 데이터가 없으면 이미지 검사를 실패로 알림
- 실제 글자 인식은 그대로 돌고, 버전·언어 목록 응답만 래퍼로 바꿔 경로를 검증
"""
from __future__ import annotations

import io
import os
import shutil
import stat
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

REAL = shutil.which("tesseract") or "/usr/bin/tesseract"
SKIP = os.name == "nt" or not os.path.isfile(REAL)

from pii.extractors import binary  # noqa: E402
from pii.scanner import scan_file  # noqa: E402
from pii.settings import defaults  # noqa: E402
from _ocr_env import ENGINE_OLD  # noqa: E402

try:
    from PIL import Image, ImageDraw  # noqa: E402
except Exception:  # pragma: no cover
    Image = None


def _wrapper(dirpath: str, name: str, version: str, langs: str) -> str:
    """--version·--list-langs 만 가짜 응답, 나머지(글자 인식)는 실제 Tesseract 그대로."""
    p = os.path.join(dirpath, name)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write("#!/bin/sh\n"
                 'if [ "$1" = "--version" ]; then echo "tesseract %s"; echo " leptonica-1.82.0"; exit 0; fi\n'
                 'if [ "$1" = "--list-langs" ]; then printf "List of available languages (%s):\\n%s\\n"; exit 0; fi\n'
                 'exec "%s" "$@"\n' % (version, len(langs.split()), langs.replace(" ", "\\n"), REAL))
    os.chmod(p, os.stat(p).st_mode | stat.S_IEXEC)
    return p


def _png(path: str, text: str):
    im = Image.new("RGB", (900, 200), "white")
    ImageDraw.Draw(im).text((20, 60), text, fill="black")
    im.save(path, "PNG")


@unittest.skipIf(SKIP or Image is None, "리눅스 Tesseract 필요")
class EngineDetection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.img = os.path.join(self.tmp, "scan.png")
        _png(self.img, "010-3456-7890")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _scan(self, cmd: str):
        s = dict(defaults(), tesseract_path=cmd, _exceptions={}, workers=1)
        return scan_file(self.img, s)

    def test_old_engine_is_reported_and_still_scans(self):
        cmd = _wrapper(self.tmp, "tess41", "4.1.1", "eng kor osd")
        res = self._scan(cmd)
        self.assertEqual(res["status"], "detected", res.get("message"))
        self.assertEqual((res.get("partial") or {}).get("reason"), "ocr_old")
        self.assertEqual(res["partial"]["version"], "4.1")
        self.assertIn("Tesseract 4.1", res.get("message", ""))
        self.assertTrue(res["findings"], "글자 인식 결과는 그대로 나와야 함")

    @unittest.skipIf(ENGINE_OLD, "설치된 엔진이 5.0 아래 — 경고가 나오는 것이 맞음(D-138, 앞 시험이 확인)")
    def test_current_engine_has_no_warning(self):
        res = self._scan(REAL)
        self.assertIsNone(res.get("partial"), res.get("partial"))
        self.assertNotIn("지원 최소 버전", res.get("message", ""))

    def test_missing_korean_data_fails_loudly(self):
        cmd = _wrapper(self.tmp, "tess_eng_only", "5.3.4", "eng osd")
        res = self._scan(cmd)
        self.assertEqual(res["status"], "cannot")
        self.assertIn("kor", res.get("message", ""))

    def test_engine_info_parses_version_and_langs(self):
        cmd = _wrapper(self.tmp, "tess_parse", "4.1.1", "eng kor")
        ver, langs = binary.engine_info(cmd)
        self.assertEqual(ver, (4, 1))
        self.assertEqual(langs, frozenset({"eng", "kor"}))

    def test_unknown_engine_is_not_blocked(self):
        # 실행할 수 없으면 (None, 빈 집합) — 확인되지 않은 것을 실패로 막지 않는다
        ver, langs = binary.engine_info(os.path.join(self.tmp, "없는프로그램"))
        self.assertIsNone(ver)
        self.assertEqual(langs, frozenset())


@unittest.skipIf(SKIP or Image is None, "리눅스 Tesseract 필요")
class EngineInSplitZip(unittest.TestCase):
    """나눠 검사한 zip에서도 낮은 엔진 표시가 합쳐져 남고, 보관본 묶음은 다시 검사 대상이 됨."""

    def test_split_zip_keeps_old_engine_marker(self):
        import zipfile
        from pii import partscan
        from pii.scanner import Scanner
        tmp = tempfile.mkdtemp()
        try:
            cmd = _wrapper(tmp, "tess41", "4.1.1", "eng kor osd")
            png = io.BytesIO()
            Image.new("RGB", (900, 200), "white").save(png, "PNG")
            folder = os.path.join(tmp, "f")
            os.makedirs(folder)
            with zipfile.ZipFile(os.path.join(folder, "a.zip"), "w") as z:
                for i in range(3):
                    z.writestr(f"s{i}.png", png.getvalue())
            saved = partscan.MIN_SPLIT_SEC
            partscan.MIN_SPLIT_SEC = 0.0
            try:
                os.environ["APPDATA"] = os.path.join(tmp, "appdata")
                sc = Scanner()
                sc.start([folder], dict(defaults(), tesseract_path=cmd, workers=2), previous=None)
                sc.wait(600)
            finally:
                partscan.MIN_SPLIT_SEC = saved
            z = next(f for f in sc.files if f["name"] == "a.zip")
            self.assertEqual((z.get("partial") or {}).get("reason"), "ocr_old", z.get("message"))
            self.assertTrue(z.get("zparts"), "낮은 엔진 묶음은 다시 검사할 수 있게 보관")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
