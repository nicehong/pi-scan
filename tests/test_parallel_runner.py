"""시험을 나눠 돌리는 도구(tests/parallel.py)가 실패를 놓치지 않는지 (T-48)."""
import contextlib
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import parallel  # noqa: E402

GOOD = "import unittest\nclass T(unittest.TestCase):\n    def test_a(self): pass\n    def test_b(self): self.skipTest('x')\n"


class ParallelRunnerTest(unittest.TestCase):
    def _run(self, files):
        old = parallel.HERE, parallel.LIMIT
        with tempfile.TemporaryDirectory() as d:
            for n, body in files.items():
                with open(os.path.join(d, n), "w", encoding="utf-8") as fh:
                    fh.write(body)
            parallel.HERE, parallel.LIMIT = d, 20
            buf = io.StringIO()
            path = list(sys.path)
            try:
                with contextlib.redirect_stdout(buf):
                    code = parallel.main(["--jobs", "2"])
            finally:
                parallel.HERE, parallel.LIMIT = old
                sys.path[:] = path
                for n in files:
                    sys.modules.pop(n[:-3], None)
        return code, buf.getvalue()

    def test_all_pass(self):
        code, out = self._run({"test_zz_p1.py": GOOD, "test_zz_p2.py": GOOD})
        self.assertEqual(code, 0, out)
        self.assertIn("전체 시험 4개(건너뜀 2개)", out)

    def test_one_failure_fails_all(self):
        code, out = self._run({"test_zz_p3.py": GOOD, "test_zz_p4.py": GOOD.replace("pass", "self.fail('일부러')")})
        self.assertEqual(code, 1)
        self.assertIn("일부러", out)
        self.assertIn("실패: test_zz_p4", out)

    def test_import_error_and_empty_file_fail(self):
        for body in ("import 없는모듈\n", "x = 1\n", "raise RuntimeError('가져오기 실패')\n"):
            code, out = self._run({"test_zz_p5.py": GOOD, "test_zz_p6.py": body})
            self.assertEqual(code, 1, out)
            self.assertIn("test_zz_p6", out)

    def test_early_exit_is_not_a_pass(self):
        """도중에 종료 코드 0 으로 꺼져도 통과로 보지 않는다."""
        body = GOOD.replace("pass", "__import__('os')._exit(0)")
        code, out = self._run({"test_zz_p7.py": GOOD, "test_zz_p8.py": body})
        self.assertEqual(code, 1, out)
        self.assertIn("시험 개수가 다름", out)


if __name__ == "__main__":
    unittest.main()
