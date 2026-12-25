"""D-177: 암호화 보관은 기본으로 켜짐(보조 점검 도구로 바로 보관 조치), 기관이 PISCAN_DISABLE_ENCRYPT=1 로 끌 수 있음.
화면 안내에 암호 구성요소가 KCMVP 검증필이 아님을 밝힘. (D-176 에서 껐던 것을 되돌림)"""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii import actions as A  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class EncryptSwitch(unittest.TestCase):
    def test_on_by_default(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PISCAN_DISABLE_ENCRYPT", None)
            self.assertTrue(A.encrypt_enabled())
            import app
            self.assertTrue(app.Api("browser").init()["encrypt"])

    def test_org_can_disable(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "명단.txt")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("010-1234-5678")
        with mock.patch.dict(os.environ, {"PISCAN_DISABLE_ENCRYPT": "1"}):
            self.assertFalse(A.encrypt_enabled())
            with self.assertRaises(A.ActionError):
                A.encrypt_files([p], "Secret#2026", False)
            import app
            api = app.Api("browser")
            self.assertFalse(api.init()["encrypt"])
            self.assertIn("error", api.start_encrypt([0], "Secret#2026"))
        self.assertTrue(os.path.exists(p))               # 원본은 그대로
        os.remove(p)
        os.rmdir(d)

    def test_ui_shows_menu_and_kcmvp_notice(self):
        """0.6.0 화면: 기관이 끄면 목록·파일 화면에서 '암호 보관'을 숨기고, 켜 두면 실행 화면에서 KCMVP 검증필이 아님을 알린다."""
        ui = {n: open(os.path.join(ROOT, "ui", n), encoding="utf-8").read() for n in ("app.js", "list.js", "file.js", "index.html")}
        self.assertIn("const canLock = () => !S.info || S.info.encrypt !== false;", ui["app.js"])
        self.assertIn("canLock()", ui["list.js"])
        self.assertIn("canLock()", ui["file.js"])
        run = ui["index.html"].split('<sc-if value="{{is.run}}">')[1].split('<sc-if value="{{is.done}}">')[0]
        self.assertIn("KCMVP 검증필 암호모듈이 아닙니다", run)

    def test_crypto_bundled(self):
        req = open(os.path.join(ROOT, "requirements.txt"), encoding="utf-8").read()
        self.assertIn("pyzipper==", req)
        bat = open(os.path.join(ROOT, "build.bat"), encoding="utf-8").read()
        self.assertNotIn("--exclude-module pyzipper", bat)


if __name__ == "__main__":
    unittest.main()
