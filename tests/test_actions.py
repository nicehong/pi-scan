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


if __name__ == "__main__":
    unittest.main()
