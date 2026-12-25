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
        self.assertEqual(info["app"], "PI-Scan")
        self.assertEqual(len(info["catalog"]), 21)      # 법인등록번호·건강보험증번호 추가 (D-150)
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
            fh.write("성명: 김민수\n연락처 010-5234-5678\n")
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


class ApiV3Test(unittest.TestCase):
    def setUp(self):
        self.api = app.Api("browser")

    def test_drives_and_describe(self):
        drives = self.api.list_drives()
        self.assertTrue(drives and all({"path", "name", "kind", "ready"} <= set(d) for d in drives))
        d = tempfile.mkdtemp()
        f = os.path.join(d, "a.txt")
        open(f, "w").close()
        kinds = {x["path"]: x["kind"] for x in self.api.describe_paths([d, f, os.path.join(d, "없음")])}
        self.assertEqual(kinds[d], "폴더")
        self.assertEqual(kinds[f], "파일")
        self.assertEqual(kinds[os.path.join(d, "없음")], "없음")

    def test_pause_resume_api_and_theme_setting(self):
        self.assertEqual(self.api.pause_scan()["paused"], False)     # 검사 중이 아니면 일시 중지 안 됨
        s = self.api.get_settings()
        s["theme"] = "dark"
        self.assertEqual(self.api.save_settings(s)["theme"], "dark")
        s["theme"] = "이상한값"
        self.assertEqual(self.api.save_settings(s)["theme"], "auto")

    def test_explorer_select_command_quotes_path(self):
        # 쉼표·괄호·+ 가 든 경로(0.3.0 버그 리포트)도 한 덩어리로 넘어가야 한다
        p = os.path.join(tempfile.gettempdir(), "261106+(11.6.+16시+보도)+위원회,+제3차+회의.html")
        cmd = app.explorer_select_command(p)
        self.assertTrue(cmd.startswith('explorer.exe /select,"'))
        self.assertTrue(cmd.endswith('회의.html"'))
        self.assertEqual(cmd.count('"'), 2)

    @unittest.skipUnless(os.name == "nt", "Windows 전용 (GitHub Windows 빌드에서 실행)")
    def test_shell_api_accepts_comma_path(self):
        import ctypes
        from ctypes import wintypes
        d = tempfile.mkdtemp()
        p = os.path.join(d, "261106+(11.6.+16시+보도)+위원회,+제3차+회의.html")
        open(p, "w").close()
        shell32 = ctypes.windll.shell32
        shell32.ILCreateFromPathW.restype = ctypes.c_void_p
        shell32.ILCreateFromPathW.argtypes = [wintypes.LPCWSTR]
        shell32.ILFree.argtypes = [ctypes.c_void_p]
        pidl = shell32.ILCreateFromPathW(os.path.abspath(p))
        self.assertTrue(pidl)                      # 셸이 쉼표 든 경로를 한 파일로 인식
        shell32.ILFree(pidl)

    def test_inline_ui_has_no_external_refs(self):
        html = app.build_inline_ui()
        self.assertNotRegex(html, r"<script[^>]*\ssrc=")
        self.assertNotRegex(html, r"<link[^>]*rel=.stylesheet")
        self.assertIn('id="boot"', html)
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui")
        for n in os.listdir(root):                                # 화면 파일을 더하고 index.html 에 적지 않으면 여기서 드러난다
            if n.endswith((".js", ".css")):
                with open(os.path.join(root, n), encoding="utf-8") as fh:
                    self.assertIn(fh.read().strip(), html, n)


class ScriptEncodingTest(unittest.TestCase):
    """빌드 스크립트 머리의 BOM 이 두 번 붙으면 PowerShell·cmd 가 첫 줄을 못 읽어 빌드가 멈춘다 (0.5.5 빌드 실패 원인)."""

    def test_no_double_bom(self):
        import glob
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for pat in ("*.bat", "tools/*.bat", "tools/*.ps1", "installer/*.iss", "*.py", "pii/**/*.py", "ui/*"):
            for p in glob.glob(os.path.join(root, pat), recursive=True):
                with open(p, "rb") as fh:
                    head = fh.read(6)
                self.assertFalse(head.startswith(b"\xef\xbb\xbf\xef\xbb\xbf"), p)


if __name__ == "__main__":
    unittest.main()
