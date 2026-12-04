"""BMT 시료 5판 생성기 부품 (D-158). 합성 값만. 전체 생성(약 1분)은 BMT_FULL=1 일 때만.

- 같은 씨앗값이면 같은 문서(값)·같은 함정 개수
- 드문 항목 보강 틀은 두 번씩, 함정 틀은 함정 자리표시를 센다
- 새 형식(UTF-16·properties·ini·srt·vtt·bmp·tif·webp)을 PI-Scan 이 읽어 심은 값을 찾는다
- 무결성 검사의 글자 꺼내기: 엑셀 숫자 참조(&#48260;)·오피스가 나눈 조각·압축 안까지
- 정답표: IP 초과 칸, 95% 구간, 함정 값 표
"""
from __future__ import annotations

import collections
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools", "bmt"))
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

import edition5 as e5  # noqa: E402
import make_bmt as mb  # noqa: E402
import verify5  # noqa: E402


class PoolTest(unittest.TestCase):
    def test_same_seed_same_values(self):
        a, b = e5.Pool(7), e5.Pool(7)
        for _ in range(30):
            x, y = a.take(False), b.take(False)
            self.assertEqual((x.title, x.texts()), (y.title, y.texts()))
        self.assertNotEqual(e5.Pool(8).take(False).texts(), e5.Pool(7).take(False).texts())

    def test_boost_and_traps(self):
        p = e5.Pool(1)
        ts = p.titles(False)
        for t in e5.POS5:
            self.assertEqual(ts.count(t), 2, t)
        d = p.make("로트 관리 대장 (함정)")
        self.assertTrue(d.neg)
        self.assertEqual(d.traps, collections.Counter({"lot13": 2, "lotdate": 2}))
        self.assertFalse(d.counts(), "함정 문서에는 개인정보 정답이 없음")
        self.assertTrue(all("(함정)" in p.take(True, trap_only=True).title for _ in range(10)))


class NewFormats(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.doc = e5.Pool(3).make("부서 비상 연락망")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_text_formats_scanned(self):
        from pii.scanner import scan_file
        from pii.settings import defaults
        want = self.doc.counts()
        for ext, fn in (("txt", e5.w_utf16), ("properties", e5.w_props), ("ini", e5.w_ini), ("srt", e5.w_srt),
                        ("vtt", e5.w_vtt)):
            with self.subTest(ext):
                p = os.path.join(self.d, f"a.{ext}")
                fn(p, self.doc)
                c = scan_file(p, dict(defaults(), reuse_unchanged=False)).get("counts") or {}
                self.assertEqual(c.get("tel"), want["tel"], (ext, c))
                self.assertEqual(c.get("mobile"), want["mobile"], (ext, c))

    def test_images_open(self):
        from PIL import Image
        for ext in ("bmp", "tif", "webp", "png", "jpg"):
            p = os.path.join(self.d, f"a.{ext}")
            e5.w_image(p, self.doc, scale=0.6)
            with Image.open(p) as im:
                im.verify()
            self.assertEqual(verify5.open_check(p, ext, False), "")


class VerifyText(unittest.TestCase):
    def test_xlsx_numeric_refs_and_nested(self):
        d = tempfile.mkdtemp()
        try:
            doc = e5.Pool(5).make("운전 자격 확인 명단")
            x = os.path.join(d, "a.xlsx")
            mb.w_xlsx(x, [doc])
            with open(x, "rb") as fh:
                raw = fh.read()
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr("안/a.xlsx", raw)
            blob = verify5.text_of("b.zip", buf.getvalue())
            for _, (_, _, _, v) in doc.spans:
                self.assertIn(v, blob)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_real_kind(self):
        self.assertEqual(verify5.real_kind("08/변조001.jpg", "docx→.jpg"), "docx")
        self.assertEqual(verify5.real_kind("07/백업_01.tar.gz", "tar.gz"), "tar.gz")
        self.assertEqual(verify5.real_kind("05/a.tiff", "이미지(tif)"), "tif")


class AnswerSheet(unittest.TestCase):
    def test_ip_excess_ci_traps(self):
        import openpyxl
        d = tempfile.mkdtemp()
        try:
            key = mb.Key(os.path.join(d, "BMT_시료"))
            pos = e5.Pool(9).make("원격 접속 기록")
            neg = e5.Pool(9).make("시스템 설정 상수 (함정)")
            os.makedirs(os.path.join(d, "BMT_시료", "01"))
            for n, x in (("a.txt", pos), ("b.txt", neg)):
                p = os.path.join(d, "BMT_시료", "01", n)
                mb.w_txt(p, x)
                key.add(p, [("", x)], "시험", fmt="텍스트(UTF-8)")
            ref = {"01/a.txt": {"counts": {"ip": pos.counts()["ip"] + 3}, "counts_sl": {"ip": 1}, "status": "detected"},
                   "01/b.txt": {"counts": {}, "counts_sl": {}, "status": "clean"}}
            mb.apply_ip_split(ref, key)
            other = pos.counts().get("ip_other", 0)          # 사람 연결 없는 IP 정답(내부망 주소)이 먼저 채워짐
            self.assertEqual(ref["01/a.txt"]["counts"].get("ip_excess"), 3 - other, "남는 IP 는 초과 칸으로")
            self.assertEqual(ref["01/a.txt"]["counts"].get("ip"), pos.counts()["ip"])
            mb.write_answer(d, key, ref, 1.0, mb.run_meta(1, key))
            wb = openpyxl.load_workbook(os.path.join(d, "정답표.xlsx"))
            head = [c.value for c in wb["기록표"][1]]
            self.assertTrue(any(str(h).startswith("IP 초과(정답에 배정 안 됨)") for h in head))
            flat = [str(c.value) for r in wb["요약"].iter_rows() for c in r if c.value is not None]
            self.assertTrue(any("95% 구간" in x for x in flat))
            self.assertTrue(any("함정 값 합계" in x for x in flat))
            self.assertTrue(any("등급별" in x for x in flat))
        finally:
            shutil.rmtree(d, ignore_errors=True)


@unittest.skipUnless(os.environ.get("BMT_FULL") == "1", "전체 5판 생성은 BMT_FULL=1 일 때만 (약 1분)")
class FullBuild(unittest.TestCase):
    def test_build_and_verify(self):
        import subprocess
        d = tempfile.mkdtemp()
        try:
            r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "bmt", "make_bmt.py"), d, "--edition", "5",
                                "--no-reference"], capture_output=True, text=True, timeout=1800)
            self.assertIn("문제 0건", r.stdout, r.stdout[-2000:] + r.stderr[-2000:])
            plan = json.load(open(os.path.join(d, "정답.json"), encoding="utf-8"))["plan"]
            for k, (made, target) in plan.items():
                if target:
                    self.assertEqual(made, target, k)
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
