"""화면 연결부(Api) 시험 — pywebview 없이 개발용 모드로 확인."""
import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["APPDATA"] = tempfile.mkdtemp()   # 사용자 설정을 건드리지 않게 임시 폴더 사용

import app  # noqa: E402

for _s in (sys.stdout, sys.stderr):  # 콘솔 인코딩과 관계없이 한글 출력 (Windows cp1252 대응)
    if _s is not None and hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.api = app.Api("browser")

    def test_init_payload(self):
        info = self.api.init()
        self.assertEqual(info["app"], "PI-SCAN")
        self.assertEqual(len(info["catalog"]), 19)
        self.assertIn("A", info["categories"])
        self.assertIn("rrn", info["guidance"])

    def test_settings_roundtrip(self):
        s = self.api.get_settings()
        s["min_grade"] = "likely"
        s["enabled_types"] = ["rrn", "mobile"]
        self.api.save_settings(s)
        self.assertEqual(self.api.get_settings()["min_grade"], "likely")
        self.assertEqual(self.api.get_settings()["enabled_types"], ["rrn", "mobile"])

    def test_scan_flow_and_events(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "memo.txt")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("성명: 김민수\n연락처 010-1234-5678\n")
        self.assertIn("error", self.api.start_scan([os.path.join(d, "없음.txt")]))
        self.assertEqual(self.api.start_scan([p]), {"ok": True})
        names = []
        for _ in range(100):
            names += [e[0] for e in self.api.poll_events()]
            if "onDone" in names:
                break
            time.sleep(0.05)
        self.assertIn("onDone", names)
        s = self.api.get_summary()
        self.assertEqual(s["files_detected"], 1)
        top = self.api.get_top_findings(20)
        self.assertEqual({x["type_id"] for x in top}, {"name", "mobile"})
        page = self.api.get_findings(0, "mobile", "", 0, 60, "")
        self.assertEqual(page["total"], 1)
        self.assertEqual(page["items"][0]["masked"], "010-****-5678")
        # 검사 결과에 없는 경로는 열지 않는다
        self.assertIn("error", self.api.open_file("/etc/passwd"))


if __name__ == "__main__":
    unittest.main()
