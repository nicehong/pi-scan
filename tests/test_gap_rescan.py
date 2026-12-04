"""글자 인식 응답 없음이 난 zip은 그 묶음만 다시 검사한다 (D-137). 합성 파일만 쓴다.

- 첫 검사: 폭 901 그림 하나가 글자 인식 응답 없음 (시험 전용 설정 _test_ocr_timeout_w)
- 다음 검사(파일 그대로): 응답 없음이 없던 묶음은 보관본을 쓰고, 응답 없음이 난 묶음만 다시 읽음
- 결과는 처음부터 검사한 것과 같아야 함 (검출 목록·건수·등급)
- 파일이 바뀌었으면 전체를 다시 검사
"""
from __future__ import annotations

import io
import json
import logging
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii import partscan  # noqa: E402
from pii.scanner import Scanner  # noqa: E402
from pii.settings import defaults  # noqa: E402
from _ocr_env import engine_settings  # noqa: E402

try:
    from PIL import Image, ImageDraw  # noqa: E402
    import pytesseract  # noqa: E402  (글자 인식 시험은 설치돼 있을 때만)
    HAVE_OCR = True
except Exception:  # pragma: no cover
    HAVE_OCR = False

FLAKY_W = 901
HOOK = {"_test_ocr_timeout_w": FLAKY_W * 2}     # 작은 그림은 글자 인식 전에 2배로 키움 → 확대 뒤 폭으로 지정


def _png(width: int, text: str) -> bytes:
    im = Image.new("RGB", (width, 200), "white")
    ImageDraw.Draw(im).text((20, 60), text, fill="black")
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def make_zip(folder: str, tag: str = "a") -> str:
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "자료.zip")
    with zipfile.ZipFile(path, "w") as z:
        for i in range(4):
            z.writestr(f"메모{i}.txt", ("연락처 010-2345-67%02d 주소 서울시 강남구 테헤란로 %d\n" % (i, i)) * 200)
        z.writestr("스캔1.png", _png(900, "010-3456-7890"))
        z.writestr("스캔2.png", _png(FLAKY_W, "010-4567-8901"))       # 시험 전용 응답 없음 대상
        z.writestr("스캔3.png", _png(902, "010-5678-9012"))
    return path


def scan(folder: str, prev=None, extra=None, workers: int = 3) -> Scanner:
    sc = Scanner()
    s = dict(defaults(), workers=workers, **engine_settings(), **(extra or {}))   # 낮은 엔진 환경 (D-144)
    sc.start([folder], s, previous=prev)
    sc.wait(600)
    return sc


def roundtrip(snap: dict) -> dict:
    """실제 보관 파일로 저장한 뒤 조건 지문이 같을 때 읽는다 (시험은 임시 APPDATA 안에서만 씀)."""
    from pii import session_store
    assert session_store.save(snap), "보관 실패"
    loaded = session_store.load(compact=True, fingerprint=snap["fingerprint"])
    assert loaded is not None, "보관본을 읽지 못함"
    return loaded


def zip_result(sc: Scanner) -> dict:
    return next(f for f in sc.files if f["name"] == "자료.zip")


def comparable(res: dict):
    keys = ("status", "counts", "grade_counts", "record_combos", "masked_count", "a_count", "fp_count", "ok_count")
    found = [dict(x) for x in res.get("findings") or []]           # 메모리 안은 압축 표현(CFinding)이라 풀어 비교
    return {k: res.get(k) for k in keys} | {"findings": json.dumps(found, ensure_ascii=False, sort_keys=True)}


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__(logging.INFO)
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


class GapRescan(unittest.TestCase):
    def setUp(self):
        self._saved = partscan.MIN_SPLIT_SEC
        partscan.MIN_SPLIT_SEC = 0.0          # 작은 시료도 나눠 검사 (실제 큰 zip과 같은 경로)
        self.tmp = tempfile.mkdtemp()
        self._appdata = os.environ.get("APPDATA")
        os.environ["APPDATA"] = os.path.join(self.tmp, "appdata")     # 실제 보관 위치를 건드리지 않게
        self.cap = _Capture()
        self._lvl = logging.getLogger("pi-scan").level
        logging.getLogger("pi-scan").setLevel(logging.INFO)
        logging.getLogger("pi-scan").addHandler(self.cap)

    def tearDown(self):
        logging.getLogger("pi-scan").setLevel(self._lvl)
        if self._appdata is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = self._appdata
        partscan.MIN_SPLIT_SEC = self._saved
        logging.getLogger("pi-scan").removeHandler(self.cap)
        shutil.rmtree(self.tmp, ignore_errors=True)

    @unittest.skipUnless(HAVE_OCR, "글자 인식 준비 없음")
    def test_rescan_redoes_only_timed_out_parts_and_matches_clean(self):
        folder = os.path.join(self.tmp, "폴더")
        make_zip(folder)
        first = scan(folder, extra=HOOK)
        z1 = zip_result(first)
        self.assertEqual((z1.get("partial") or {}).get("reason"), "ocr_timeout")
        self.assertTrue(z1.get("zparts"), "응답 없음이 난 묶음 보관본이 있어야 함")

        self.cap.lines.clear()
        second = scan(folder, prev=roundtrip(first.snapshot()))
        z2 = zip_result(second)
        split = [m for m in self.cap.lines if m.startswith("gap rescan")]
        self.assertEqual(len(split), 1, self.cap.lines)
        parts = int(split[0].split("parts=")[1].split()[0])
        redo = int(split[0].split("redo=")[1])
        self.assertGreaterEqual(parts, 2)
        self.assertGreaterEqual(redo, 1)
        self.assertLess(redo, parts, "멀쩡한 묶음은 다시 읽지 않아야 함")
        self.assertIsNone(z2.get("partial"))

        clean_dir = os.path.join(self.tmp, "깨끗")
        make_zip(clean_dir)
        clean = scan(clean_dir)
        ref = zip_result(clean)
        self.assertTrue(z2.get("findings"), "재검사 결과에 검출이 있어야 비교가 의미 있음")
        self.assertEqual(comparable(z2), comparable(ref))
        # 응답 없음 상태의 결과는 빠진 그림의 검출이 없어 처음부터 검사한 결과와 달라야 함 (비교가 헛돌지 않게)
        self.assertNotEqual(comparable(z1), comparable(ref))

    @unittest.skipUnless(HAVE_OCR, "글자 인식 준비 없음")
    def test_clean_split_scan_keeps_no_parts(self):
        folder = os.path.join(self.tmp, "폴더")
        make_zip(folder)
        sc = scan(folder)
        self.assertNotIn("zparts", zip_result(sc))

    @unittest.skipUnless(HAVE_OCR, "글자 인식 준비 없음")
    def test_changed_zip_is_rescanned_in_full(self):
        folder = os.path.join(self.tmp, "폴더")
        path = make_zip(folder)
        first = scan(folder, extra=HOOK)
        self.assertTrue(zip_result(first).get("zparts"))
        # 같은 이름, 내용 변경 → 보관본 묶음을 쓰면 안 됨
        with zipfile.ZipFile(path, "a") as z:
            z.writestr("새메모.txt", "연락처 010-9999-8888\n")
        self.cap.lines.clear()
        second = scan(folder, prev=roundtrip(first.snapshot()))
        self.assertFalse([m for m in self.cap.lines if m.startswith("gap rescan")], self.cap.lines)
        self.assertIsNone(zip_result(second).get("partial"))


if __name__ == "__main__":
    unittest.main()
