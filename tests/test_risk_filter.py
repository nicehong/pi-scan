"""결과 표 위험도 거름 (매우 높음=A, 높음 이상=A·B, 보통 이상=A·B·C). 합성 값만."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("APPDATA", tempfile.mkdtemp())

from pii.scanner import Scanner  # noqa: E402
from pii.settings import defaults  # noqa: E402


class RiskFilterTest(unittest.TestCase):
    def test_levels(self):
        d = tempfile.mkdtemp()
        try:
            with open(os.path.join(d, "a.txt"), "w", encoding="utf-8") as fh:
                fh.write("주민번호 880101-1234568\n계좌 국민은행 123456-78-901234\n연락처 010-2345-6789\nIP 192.168.10.20\n")
            s = defaults()
            s["workers"] = 1
            sc = Scanner()
            sc.start([d], s)
            sc.wait()
            cats = lambda risk: sorted({x["category"] for x in sc.get_findings(None, risk=risk, limit=100)["items"]})  # noqa: E731
            allc = cats("")
            self.assertTrue({"A", "B", "C"} <= set(allc), allc)
            self.assertEqual(cats("A"), ["A"])
            self.assertEqual(cats("AB"), ["A", "B"])
            self.assertEqual(cats("ABC"), ["A", "B", "C"])
            self.assertEqual(cats("이상한값"), allc)            # 모르는 값은 거르지 않음
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
