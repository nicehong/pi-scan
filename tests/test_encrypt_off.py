"""D-176: 암호화 보관은 기본으로 꺼짐(암호 구성요소가 KCMVP 검증필 아님 — 사내 보안성 검토 2026-12-10)."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pii import actions as A  # noqa: E402


class EncryptOff(unittest.TestCase):
    def test_backend_refuses_by_default(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "명단.txt")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("010-1234-5678")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PISCAN_ENABLE_ENCRYPT", None)
            self.assertFalse(A.encrypt_enabled())
            with self.assertRaises(A.ActionError):
                A.encrypt_files([p], "Secret#2026", False)
        self.assertTrue(os.path.exists(p))               # 원본은 그대로
        os.remove(p)
        os.rmdir(d)

    def test_api_and_ui_hide_it(self):
        import app
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PISCAN_ENABLE_ENCRYPT", None)
            api = app.Api("browser")
            self.assertFalse(api.init()["encrypt"])
            r = api.start_encrypt([0], "Secret#2026")
            self.assertIn("KCMVP", r["error"])
        js = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui", "app.js"), encoding="utf-8").read()
        self.assertIn('S.info.encrypt ? ["encrypt"] : []', js)

    def test_crypto_not_bundled(self):
        bat = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "build.bat"), encoding="utf-8").read()
        self.assertIn("--exclude-module pyzipper", bat)
        self.assertIn("--exclude-module Cryptodome", bat)


if __name__ == "__main__":
    unittest.main()
