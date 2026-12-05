"""무작위 글자 견고성 점검의 짧은 판 — 탐지기가 어떤 줄에서도 오류를 내지 않아야 파일 전체를 '열 수 없음'으로 잃지 않는다 (D-162·D-166)"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools", "qa"))
import robust  # noqa: E402


class RobustFuzz(unittest.TestCase):
    def test_no_errors(self):
        self.assertEqual(dict(robust.run(15000, 11)), {})


if __name__ == "__main__":
    unittest.main()
