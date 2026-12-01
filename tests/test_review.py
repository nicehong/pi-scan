"""사람 검토 '개인정보 맞음' (D-84). 등급은 그대로 두고 검토 결과만 적는다. 합성 값만."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


class ReviewTest(unittest.TestCase):
    def setUp(self):
        self.appdata = tempfile.mkdtemp()
        os.environ["APPDATA"] = self.appdata
        self.tmp = tempfile.mkdtemp()
        import app
        self.api = app.Api("browser")

    def tearDown(self):
        self.api._flush_save()
        shutil.rmtree(self.tmp, ignore_errors=True)
        shutil.rmtree(self.appdata, ignore_errors=True)

    def _w(self, name, text):
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        return p

    def _scan(self):
        from pii import settings as cfg
        r = self.api.start_scan([self.tmp], dict(cfg.defaults(), workers=1))
        self.assertTrue(r.get("ok"), r)
        t = time.time()
        while self.api._scanner.running and time.time() - t < 60:
            time.sleep(0.05)
        self.api._scanner.wait(10)
        return {f["name"]: f for f in self.api._scanner.files}

    def idx(self, name):
        return next(f["index"] for f in self.api._scanner.files if f["name"] == name)

    def test_location_confirm_turns_need_check_into_detected(self):
        self._w("a.txt", "회의에 박서연 주무관 참석\n다음 주 일정 공지\n")
        f = self._scan()["a.txt"]
        self.assertEqual(f["status"], "need_check")
        x = f["findings"][0]
        self.assertEqual((x["type_id"], x["grade"]), ("name", "suspect"))
        r = self.api.confirm_finding(f["index"], 0, "location", "담당자 확인")
        self.assertTrue(r.get("ok"), r)
        f = self.api._scanner.files[self.idx("a.txt")]
        self.assertEqual(f["status"], "detected")
        self.assertEqual(f["findings"][0]["grade"], "suspect")                 # 등급은 그대로
        self.assertTrue(f["findings"][0]["ok"].startswith("개인정보 맞음(이 위치)"))
        self.assertEqual(self.api.get_summary()["ok_total"], 1)
        # 다시 검사해도(재사용·새로 읽기 모두) 남는다
        self.assertEqual(self._scan()["a.txt"]["ok_count"], 1)
        from pii import settings as cfg
        cfg.save(dict(cfg.load(), reuse_unchanged=False))
        self.assertEqual(self._scan()["a.txt"]["ok_count"], 1)
        # 거름: 검토 결과
        fi = self.idx("a.txt")
        self.assertEqual(self.api.get_findings(fi, review="ok")["total"], 1)
        self.assertEqual(self.api.get_findings(fi, review="todo")["total"], 0)
        # 이력에 남고, 취소할 수 있다
        self.assertTrue(any(h["action"] == "ok_location" for h in self.api.get_history()))
        ex = self.api.list_exceptions()["ok_locations"][0]
        self.api.remove_exception("ok_locations", f"{ex['sha']}|{ex['type_id']}|{ex['location']}")
        self.assertEqual(self._scan()["a.txt"]["status"], "need_check")

    def test_value_confirm_applies_everywhere_without_raw(self):
        self._w("a.txt", "회의에 박서연 주무관 참석\n")
        self._w("b.txt", "보고: 박서연 주무관 작성\n")
        self._scan()
        r = self.api.confirm_finding(self.idx("a.txt"), 0, "value")
        self.assertTrue(r.get("ok"), r)
        files = {f["name"]: f for f in self.api._scanner.files}
        self.assertTrue(all(f["ok_count"] == 1 for f in files.values()), files)
        self.assertTrue(files["b.txt"]["findings"][0]["ok"].startswith("개인정보 맞음(어디서나)"))
        with open(os.path.join(self.appdata, "PI-SCAN", "actions.json"), encoding="utf-8") as fh:
            self.assertNotIn("박서연", fh.read())                               # 원래 값은 저장하지 않음

    def test_file_confirm_and_fp_switch(self):
        self._w("c.txt", "회의에 박서연 주무관 참석\n김민준 과장이 보고했다\n")
        fi = self._scan()["c.txt"]["index"]
        self.api.confirm_finding(fi, 0, "file")
        f = self.api._scanner.files[self.idx("c.txt")]
        self.assertEqual(f["ok_count"], 2)
        self.assertTrue(all(x["ok"].startswith("개인정보 맞음(파일 전체)") for x in f["findings"]))
        # 맞음으로 확인한 위치를 오탐으로 바꾸면 그 자리는 오탐(오탐이 우선)
        self.api.mark_finding(self.idx("c.txt"), 1, "location", "")
        f = self.api._scanner.files[self.idx("c.txt")]
        self.assertEqual((f["ok_count"], f["fp_count"]), (1, 1))
        # 오탐 처리한 자리를 다시 '맞음'으로 바꾸면 오탐이 풀린다
        seq = next(i for i, x in enumerate(f["findings"]) if x.get("fp"))
        self.api.confirm_finding(self.idx("c.txt"), seq, "location")
        f = self.api._scanner.files[self.idx("c.txt")]
        self.assertEqual((f["ok_count"], f["fp_count"]), (2, 0))

    def test_exports_include_review(self):
        self._w("a.txt", "회의에 박서연 주무관 참석\n김민준 과장이 보고했다\n")
        fi = self._scan()["a.txt"]["index"]
        self.api.confirm_finding(fi, 0, "location")
        from pii import exporter
        rows = list(exporter.detail_rows(self.api._scanner))
        self.assertIn("검토 결과", exporter.DETAIL_COLS)
        col = exporter.DETAIL_COLS.index("검토 결과")
        self.assertEqual(sorted(r[col] for r in rows), ["개인정보 맞음(이 위치)", "검토 전"])
        p = os.path.join(self.tmp, "out.json")
        exporter.export_json(self.api._scanner, p)
        with open(p, encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertEqual(data["summary"]["ok_total"], 1)


if __name__ == "__main__":
    unittest.main()
