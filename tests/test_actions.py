"""조치·예외(오탐) 시험 (D-31)."""
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


class ActionsTest(unittest.TestCase):
    def setUp(self):
        self.appdata = tempfile.mkdtemp()
        os.environ["APPDATA"] = self.appdata          # 조치 기록·비밀키를 임시 폴더에
        self.tmp = tempfile.mkdtemp()
        import app
        self.api = app.Api("browser")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        shutil.rmtree(self.appdata, ignore_errors=True)

    def _w(self, name, text):
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        return p

    def _scan(self):
        from pii.settings import defaults
        s = defaults()
        s["workers"] = 1
        self.api._scanner.start([self.tmp], s)
        self.api._scanner.wait()
        return {f["name"]: f for f in self.api._scanner.files}

    def test_wipe_overwrites_and_deletes(self):
        p = self._w("a.txt", "연락처 010-1234-5678\n" * 100)
        files = self._scan()
        r = self.api.act_files([files["a.txt"]["index"]], "wipe")
        self.assertTrue(r["results"][0]["ok"])
        self.assertFalse(os.path.exists(p))
        self.assertEqual(os.listdir(self.tmp), [])                # 임시 이름 파일도 남지 않음
        f = self.api._scanner.files[files["a.txt"]["index"]]
        self.assertEqual((f["status"], f["total"]), ("removed", 0))
        self.assertEqual(r["summary"]["files_removed"], 1)
        h = self.api.get_history()
        self.assertEqual((h[0]["action"], h[0]["result"]), ("wipe", "완료"))

    def test_wipe_refuses_readonly(self):
        p = self._w("b.txt", "연락처 010-1234-5678")
        files = self._scan()
        os.chmod(p, 0o444)
        if os.access(p, os.W_OK):     # 관리자(root) 권한이면 읽기 전용이 무시되어 시험 불가
            self.skipTest("root 권한에서는 읽기 전용 시험을 할 수 없음")
        r = self.api.act_files([files["b.txt"]["index"]], "wipe")
        self.assertFalse(r["results"][0]["ok"])
        self.assertIn("읽기 전용", r["results"][0]["error"])
        self.assertTrue(os.path.exists(p))

    def test_recycle(self):
        p = self._w("c.txt", "연락처 010-1234-5678")
        files = self._scan()
        r = self.api.act_files([files["c.txt"]["index"]], "recycle")
        self.assertTrue(r["results"][0]["ok"])
        self.assertFalse(os.path.exists(p))

    def test_file_exception_and_undo(self):
        self._w("d.txt", "연락처 010-1234-5678")
        files = self._scan()
        i = files["d.txt"]["index"]
        self.api.act_files([i], "keep", "법령 근거 보관 (예시)")
        f = self.api._scanner.files[i]
        self.assertEqual(f["status"], "excepted")
        self.assertIn("보관 근거 있음", f["message"])
        files = self._scan()                                        # 다음 검사에서도 예외
        self.assertEqual(files["d.txt"]["status"], "excepted")
        self.api.act_files([files["d.txt"]["index"]], "unexcept")
        self.assertEqual(self.api._scanner.files[files["d.txt"]["index"]]["status"], "detected")

    def test_file_exception_invalid_when_content_changes(self):
        p = self._w("e.txt", "연락처 010-1234-5678")
        files = self._scan()
        self.api.act_files([files["e.txt"]["index"]], "false_positive")
        with open(p, "a", encoding="utf-8") as fh:
            fh.write("\n주민 900101-1234568")
        files = self._scan()
        self.assertEqual(files["e.txt"]["status"], "detected")      # 내용이 바뀌면 다시 검사

    def test_fp_location(self):
        self._w("f.txt", "대표 연락처 010-1111-2222\n담당 010-3333-4444\n")
        files = self._scan()
        i = files["f.txt"]["index"]
        seq = next(n for n, x in enumerate(self.api._scanner.files[i]["findings"]) if x["location"].startswith("1번째 줄"))
        r = self.api.mark_finding(i, seq, "location", "회사 대표번호")
        f = self.api._scanner.files[i]
        self.assertEqual((f["total"], f["fp_count"]), (1, 1))
        self.assertEqual(r["summary"]["fp_total"], 1)
        fp = [x for x in f["findings"] if x["fp"]]
        self.assertIn("회사 대표번호", fp[0]["fp"])

    def test_fp_value_applies_everywhere_without_raw(self):
        self._w("g1.txt", "고객센터 010-9999-0000\n")
        self._w("g2.txt", "문의 010-9999-0000, 담당 010-1212-3434\n")
        files = self._scan()
        i = files["g1.txt"]["index"]
        self.api.mark_finding(i, 0, "value", "회사 공용 번호")
        files = {f["name"]: f for f in self.api._scanner.files}
        self.assertEqual(files["g1.txt"]["total"], 0)
        self.assertEqual(files["g2.txt"]["total"], 1)              # 같은 값만 빠지고 다른 번호는 남음
        files = self._scan()                                        # 다음 검사에도 적용
        self.assertEqual(files["g2.txt"]["fp_count"], 1)
        with open(os.path.join(self.appdata, "PI-SCAN", "actions.json"), encoding="utf-8") as fh:
            stored = fh.read()
        self.assertNotIn("9999-0000", stored)                       # 원문은 저장하지 않음
        self.assertNotIn("01099990000", stored)
        # 해제
        ex = self.api.list_exceptions()
        self.api.remove_exception("values", ex["values"][0]["hash"])
        files = {f["name"]: f for f in self.api._scanner.files}
        self.assertEqual(files["g1.txt"]["total"], 1)

    def test_neg_keywords_setting(self):
        self._w("h.txt", "접수번호 010-5555-6666\n연락처 010-7777-8888\n")
        from pii.settings import defaults
        s = defaults()
        s["neg_keywords"] = ["접수번호"]
        self.api._scanner.start([self.tmp], s)
        self.api._scanner.wait()
        self.assertEqual(self.api._scanner.files[0]["total"], 1)

    def test_exports_hide_fingerprints_and_include_history(self):
        from pii.exporter import export
        self._w("i.txt", "연락처 010-1234-5678\n")
        files = self._scan()
        self.api.mark_finding(files["i.txt"]["index"], 0, "location", "시험")
        out = export(self.api._scanner, os.path.join(self.appdata, "r.xlsx"))
        import openpyxl
        wb = openpyxl.load_workbook(out, read_only=True)
        xml = "\n".join([str(v) for ws in wb.worksheets for row in ws.iter_rows(values_only=True) for v in row
                         if v is not None] + wb.sheetnames)
        wb.close()
        self.assertIn("조치 이력", xml)
        self.assertIn("오탐(이 위치)", xml)
        self.assertNotIn("1234-5678", xml)
        j = export(self.api._scanner, os.path.join(self.appdata, "r.json"))
        with open(j, encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertNotIn('"vh"', json.dumps(data))
        self.assertNotIn("_exceptions", json.dumps(data["summary"]["options"]))


class EncryptTest(unittest.TestCase):
    PW = "Secret#2026"
    setUp, tearDown, _w, _scan = ActionsTest.setUp, ActionsTest.tearDown, ActionsTest._w, ActionsTest._scan

    def test_encrypt_each_and_rescan_reason(self):
        import pyzipper
        a = self._w("명단1.txt", "성명: 홍길동 연락처 010-1234-5678\n")
        b = self._w("명단2.txt", "연락처 010-2222-3333\n")
        files = self._scan()
        r = self.api.encrypt_files([files["명단1.txt"]["index"], files["명단2.txt"]["index"]], self.PW, False, "보관(시험)")
        self.assertTrue(all(x["ok"] for x in r["results"]), r)
        self.assertFalse(os.path.exists(a) or os.path.exists(b))
        zips = sorted(n for n in os.listdir(self.tmp) if n.endswith("_암호화.zip"))
        self.assertEqual(len(zips), 2)
        with pyzipper.AESZipFile(os.path.join(self.tmp, zips[0])) as z:
            z.setpassword(self.PW.encode())
            self.assertIn("홍길동", z.read("명단1.txt").decode("utf-8"))
        self.assertEqual(r["summary"]["files_removed"], 2)
        files = self._scan()                                        # 다시 검사: 암호 걸린 압축 파일로 표시
        self.assertIn("암호가 걸린 압축 파일", files[zips[0]]["message"])
        with open(os.path.join(self.appdata, "PI-SCAN", "actions.json"), encoding="utf-8") as fh:
            self.assertNotIn(self.PW, fh.read())                    # 비밀번호는 기록하지 않음

    def test_encrypt_bundle(self):
        self._w("x.txt", "연락처 010-1234-5678\n")
        self._w("y.txt", "연락처 010-2222-3333\n")
        files = self._scan()
        r = self.api.encrypt_files([files["x.txt"]["index"], files["y.txt"]["index"]], self.PW, True)
        self.assertTrue(all(x["ok"] for x in r["results"]))
        self.assertEqual(len([n for n in os.listdir(self.tmp) if n.endswith(".zip")]), 1)

    def test_password_policy(self):
        self._w("z.txt", "연락처 010-1234-5678\n")
        files = self._scan()
        for bad in ("short1!", "abcdefgh", "12345678"):
            self.assertIn("error", self.api.encrypt_files([files["z.txt"]["index"]], bad))
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "z.txt")))


class SubtitleVideoTest(unittest.TestCase):
    def test_subtitle_formats(self):
        from pii.extractors import iter_segments
        from pii.settings import defaults
        d = tempfile.mkdtemp()
        try:
            with open(os.path.join(d, "a.vtt"), "w", encoding="utf-8") as fh:
                fh.write("WEBVTT\n\n01:02:03.000 --> 01:02:05.000\n<v 강사>연락처 010-1234-5678\n")
            with open(os.path.join(d, "b.ass"), "w", encoding="utf-8") as fh:
                fh.write("[Events]\nDialogue: 0,0:10:01.00,0:10:04.00,Default,,0,0,0,,메일 a.b@example.com\\N안내\n")
            segs = {n: [(x.base, x.text) for x in iter_segments(os.path.join(d, n), defaults())] for n in os.listdir(d)}
            self.assertEqual(segs["a.vtt"], [("자막 01:02:03 (4번째 줄)", "연락처 010-1234-5678")])
            self.assertEqual(segs["b.ass"], [("자막 00:10:01 (2번째 줄)", "메일 a.b@example.com 안내")])
        finally:
            shutil.rmtree(d)


if __name__ == "__main__":
    unittest.main()
