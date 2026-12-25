"""큰 zip 나눠 검사 (D-77): 나눠 검사한 결과가 나누지 않은 결과와 같고, [검출 값 보기]가 그대로 동작한다. 합성 값만."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import unittest
import zipfile
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

import app  # noqa: E402
from pii import settings as cfg  # noqa: E402
from pii import partscan as zipsplit  # noqa: E402
from pii.extractors import iter_segments  # noqa: E402
from pii.scanner import scan_file  # noqa: E402

SAMPLES = os.path.join(ROOT, "tests", "samples")


def phone(i):
    return f"010-{2000 + i % 7000:04d}-{(i * 37) % 10000:04d}"


def text_member(i, lines=40):
    out = []
    for j in range(lines):
        if j % 3 == 0:
            out.append(f"담당자 연락처 {phone(i * 100 + j)} 입니다")
        elif j % 3 == 1:
            out.append(f"메일 user{i}_{j}@example.com 로 보내 주세요")
        else:
            out.append("회의는 다음 주 화요일 오후에 엽니다")
    return "\n".join(out) + "\n"


def strip(r):
    r = dict(r)
    for k in ("elapsed", "_part"):
        r.pop(k, None)
    return r


class ZipSplit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp()
        cls.opts = dict(cfg.normalize(cfg.defaults()), ocr_enabled=False)
        # ① 파일 수가 많은 zip (작은 글자 파일 300개 + 건너뛸 파일)
        cls.many = os.path.join(cls.d, "많은파일.zip")
        with zipfile.ZipFile(cls.many, "w", zipfile.ZIP_DEFLATED) as zf:
            for i in range(300):
                zf.writestr(f"폴더/메모{i:03d}.txt", text_member(i, 6))
                if i % 50 == 0:
                    zf.writestr(f"폴더/프로그램{i}.exe", b"MZ" + b"\0" * 100)      # 지원하지 않는 형식(조용히 건너뜀)
                    zf.writestr(f"폴더/영상{i}.mp4", b"\0" * 64)                  # 동영상 → 건너뛴 사유
                    zf.writestr(f"폴더/빈{i}.txt", b"")                          # 빈 파일
        # ② 크기가 큰 zip (큰 글자 파일 몇 개 + 시료 문서들)
        cls.big = os.path.join(cls.d, "큰파일.zip")
        with zipfile.ZipFile(cls.big, "w", zipfile.ZIP_DEFLATED) as zf:
            for i in range(4):
                zf.writestr(f"큰메모{i}.txt", text_member(i, 3000))
            for name in sorted(os.listdir(SAMPLES)):
                p = os.path.join(SAMPLES, name)
                if os.path.isfile(p) and not name.endswith((".zip", ".json")):
                    zf.write(p, f"시료/{name}")
        # ③ 이미지(글자 인식 대상)가 섞인 zip
        cls.img = os.path.join(cls.d, "이미지.zip")
        with zipfile.ZipFile(cls.img, "w", zipfile.ZIP_DEFLATED) as zf:
            for i in range(6):
                for name in ("08_신청서_스캔.png", "15_현장사진.jpg"):
                    p = os.path.join(SAMPLES, name)
                    if os.path.isfile(p):
                        zf.write(p, f"사진{i}_{name}")
                zf.writestr(f"설명{i}.txt", text_member(i, 9))
        # 안에 압축이 든 zip → 나누지 않음
        cls.nested = os.path.join(cls.d, "안에압축.zip")
        with zipfile.ZipFile(cls.nested, "w") as zf:
            zf.write(cls.many, "안.zip")
            zf.writestr("a.txt", text_member(1))
            zf.writestr("b.txt", text_member(2))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    def split_scan(self, path, opts, workers=4):
        members = zipsplit.plan(path, opts, workers)
        self.assertTrue(members and len(members) >= 2, members)
        parts = [scan_file(path, dict(opts, **m)) for m in members]
        return zipsplit.merge(parts, opts, 0.0), [m["_zip_members"] for m in members]

    def check_same(self, path, opts):
        whole = scan_file(path, opts)
        merged, members = self.split_scan(path, opts)
        # 모든 안의 파일을 정확히 한 부분이 맡음
        n = len(zipfile.ZipFile(path).infolist())
        self.assertEqual(sorted(k for m in members for k in m), list(range(n)))
        self.assertEqual(strip(merged), strip(whole))
        return whole

    def setUp(self):
        self._min = zipsplit.MIN_SPLIT_SEC
        zipsplit.MIN_SPLIT_SEC = 0.0           # 시험용 작은 zip 도 나눠 봄

    def tearDown(self):
        zipsplit.MIN_SPLIT_SEC = self._min

    def test_many_members_same_result(self):
        whole = self.check_same(self.many, self.opts)
        self.assertEqual(whole["status"], "detected")
        self.assertTrue(whole["zip_skipped"])                # 동영상 사유가 같은 순서로 남음

    def test_big_members_same_result(self):
        whole = self.check_same(self.big, self.opts)
        self.assertGreater(whole["total"], 1000)

    def test_image_members_same_result(self):
        self.check_same(self.img, self.opts)

    def test_cap_and_truncation_same(self):
        most = max(Counter(x["zi"] for x in scan_file(self.many, self.opts)["findings"]).values())
        for cap in (1, 7, 50, 400):
            w = self.check_same(self.many, dict(self.opts, max_findings_per_file=cap))
            self.assertEqual(w["truncated"], most > cap)
            per = Counter(x["zi"] for x in w["findings"])           # 상한은 안의 파일마다 (D-215)
            self.assertLessEqual(max(per.values()), cap)
            self.assertGreater(len(per), 1)

    def test_nothing_scannable_same(self):
        """검사할 수 있어 보였지만 모두 보호(DRM)된 파일 → 나눠도 같은 '검사할 수 있는 파일이 없음'."""
        p = os.path.join(self.d, "모두보호.zip")
        with zipfile.ZipFile(p, "w") as zf:
            for name in ("96_DRM문서.docx", "97_DRM메모.txt", "98_DRM명단.csv"):
                zf.write(os.path.join(SAMPLES, name), name)
            zf.writestr("프로그램.exe", b"\0" * 10)                    # 지원하지 않는 형식은 세지 않음
        whole = self.check_same(p, self.opts)
        self.assertEqual(whole["status"], "cannot")
        self.assertIn("검사할 수 있는 파일이 없음 (건너뛴 파일 3개)", whole["message"])
        self.assertEqual(len(whole["zip_skipped"]), 3)

    def test_nothing_readable_same(self):
        """깨진 문서만 든 zip → '이상 없음'이 아니라 '검사 못함'이고, 파일마다 까닭이 남는다 (D-248)."""
        p = os.path.join(self.d, "모두깨짐.zip")
        doc = os.path.join(self.d, "깨짐.docx")
        with zipfile.ZipFile(doc, "w") as zf:
            zf.writestr("[Content_Types].xml", "<Types/>")
            zf.writestr("word/document.xml", "<w:document><w:body>")
        with zipfile.ZipFile(p, "w") as zf:
            for i in range(4):
                zf.write(doc, f"깨짐{i}.docx")
        whole = self.check_same(p, self.opts)
        self.assertEqual((whole["status"], [x["name"] for x in whole["zip_skipped"]]), ("cannot", [f"깨짐{i}.docx" for i in range(4)]))

    def test_ocr_images_same_result(self):
        from pii.extractors import CannotScan
        from pii.extractors.binary import tesseract_cmd
        try:
            tesseract_cmd(self.opts)
        except CannotScan:
            self.skipTest("글자 인식 구성요소 없음")
        self.check_same(self.img, dict(self.opts, ocr_enabled=True))

    def test_no_split_cases(self):
        self.assertIsNone(zipsplit.plan(self.nested, self.opts, 4))        # 안에 압축
        self.assertIsNone(zipsplit.plan(self.many, self.opts, 1))          # 작업자 1개
        zipsplit.MIN_SPLIT_SEC = self._min
        small = os.path.join(self.d, "작은.zip")
        with zipfile.ZipFile(small, "w") as zf:
            zf.writestr("a.txt", text_member(1))
            zf.writestr("b.txt", text_member(2))
        self.assertIsNone(zipsplit.plan(small, self.opts, 4))              # 예상 시간이 짧음

    def test_balanced_by_estimate(self):
        members = [m["_zip_members"] for m in zipsplit.plan(self.big, self.opts, 3)]
        infos = [i for i in zipfile.ZipFile(self.big).infolist() if not i.is_dir()]
        loads = [sum(zipsplit.estimate(os.path.splitext(infos[k].filename)[1].lower(), infos[k].file_size, self.opts)
                     for k in m) for m in members]
        self.assertLess(max(loads) - min(loads), max(loads) * 0.6 + 0.5)

    def test_old_result_reveal_compat(self):
        """0.5.14 이전 결과(zip 전체에서 이어 센 레코드 번호, zi 없음)도 [검출 값 보기]가 동작."""
        api = app.Api("browser")
        sc = api._scanner
        whole = scan_file(self.many, dict(self.opts, _exceptions=sc.options.get("_exceptions") or {}))
        glob = {}
        for n, seg in enumerate(iter_segments(self.many, self.opts), 1):
            glob[(seg.zidx, seg.record_id)] = n
        for x in whole["findings"]:
            x["record_id"] = glob[(x.pop("zi"), x["record_id"])]
        sc.options = dict(self.opts)
        whole["index"] = 0
        sc.files = [whole]
        for seq in (0, 5, len(whole["findings"]) - 1):
            rv = sc.reveal(0, seq)
            self.assertTrue(rv.get("ok"), rv)
            self.assertEqual(rv["type_name"], whole["findings"][seq]["type_name"])

    def test_end_to_end_with_workers_and_reveal(self):
        api = app.Api("browser")
        sub = os.path.join(self.d, "e2e")
        os.makedirs(sub, exist_ok=True)
        shutil.copy(self.many, os.path.join(sub, "많은파일.zip"))
        ref = scan_file(os.path.join(sub, "많은파일.zip"), self.opts)
        calls = []
        real = zipsplit.plan
        zipsplit.plan = lambda *a: calls.append(real(*a)) or calls[-1]
        self.addCleanup(setattr, zipsplit, "plan", real)
        r = api.start_scan([sub], dict(cfg.load(), workers=3, ocr_enabled=False, reuse_unchanged=False))
        self.assertTrue(r.get("ok"), r)
        t0 = time.time()
        while api._scanner.running and time.time() - t0 < 300:
            time.sleep(0.05)
        api._scanner.wait(10)
        files = api._scanner.files
        self.assertTrue(calls and calls[0] and len(calls[0]) == 3, calls)   # 실제로 셋으로 나눠 검사함
        self.assertEqual(len(files), 1)
        f = files[0]
        self.assertEqual(f["total"], ref["total"])
        self.assertEqual([(x["location"], x["masked"]) for x in f["findings"]],
                         [(x["location"], x["masked"]) for x in ref["findings"]])
        for seq in (0, 1, len(f["findings"]) // 2, len(f["findings"]) - 1):
            rv = api.reveal_value(f["index"], seq)
            self.assertTrue(rv.get("ok"), rv)
            self.assertEqual(rv["type_name"], f["findings"][seq]["type_name"])
        # 같은 레코드의 다른 검출은 같은 안의 파일 것만
        rows = api.get_findings(0)
        items = rows["items"] if isinstance(rows, dict) else rows
        for it in items[:20]:
            for o in it["same_record"]:
                self.assertEqual(o["location"].split(" › ")[0], it["location"].split(" › ")[0])

    def test_pause_resume_during_split(self):
        """나눠 검사하는 도중 일시 중지·재개해도 부분이 빠지거나 두 번 들어가지 않는다."""
        api = app.Api("browser")
        sub = os.path.join(self.d, "pause")
        os.makedirs(sub, exist_ok=True)
        dst = os.path.join(sub, "많은파일.zip")
        shutil.copy(self.many, dst)
        ref = scan_file(dst, self.opts)
        r = api.start_scan([sub], dict(cfg.load(), workers=2, ocr_enabled=False, reuse_unchanged=False))
        self.assertTrue(r.get("ok"), r)
        for _ in range(3):
            time.sleep(0.05)
            api._scanner.pause()
            time.sleep(0.2)
            api._scanner.resume()
        t0 = time.time()
        while api._scanner.running and time.time() - t0 < 300:
            time.sleep(0.05)
        api._scanner.wait(10)
        self.assertEqual(len(api._scanner.files), 1)
        f = api._scanner.files[0]
        self.assertEqual((f["total"], len(f["findings"])), (ref["total"], len(ref["findings"])))


if __name__ == "__main__":
    unittest.main()
