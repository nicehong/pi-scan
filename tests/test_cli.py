"""명령줄 결과 코드 (D-57): 0 없음 · 1 있음 · 2 오류. 합성 값만."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run(*args, appdata):
    env = dict(os.environ, APPDATA=appdata, PYTHONUTF8="1")
    return subprocess.run([sys.executable, os.path.join(ROOT, "cli.py"), "-q", *args],
                          capture_output=True, text=True, encoding="utf-8", env=env, cwd=ROOT, timeout=300)


class CliExitCodes(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.app = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)
        shutil.rmtree(self.app, ignore_errors=True)

    def w(self, name, text):
        p = os.path.join(self.d, name)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        return p

    def test_codes(self):
        clean = self.w("메모.txt", "회의는 내일 오후에 합니다\n")
        r = run(clean, "--workers", "1", appdata=self.app)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        found = self.w("명단.txt", "연락처 010-1234-5678\n")
        r = run(self.d, "--workers", "1", "-o", os.path.join(self.app, "r.xlsx"), appdata=self.app)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.app, "r.xlsx")))
        r = run(os.path.join(self.d, "없는폴더"), appdata=self.app)
        self.assertEqual(r.returncode, 2)
        r = run(found, "--min-grade", "아무거나", appdata=self.app)
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
